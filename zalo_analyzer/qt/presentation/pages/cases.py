"""CasesPage: danh sách hồ sơ, bộ lọc trạng thái, panel chi tiết.

Trang chỉ lo danh sách/lọc và điều phối hành động; phần hiển thị chi tiết nằm
trong CaseDetailPanel để dễ bảo trì và mở rộng độc lập.
"""
from __future__ import annotations

import contextlib
from pathlib import Path
from typing import TYPE_CHECKING

from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import (
    QApplication,
    QDialog,
    QFileDialog,
    QHBoxLayout,
    QLabel,
    QMessageBox,
    QPushButton,
    QVBoxLayout,
    QWidget,
)

from ..components.cards import InfoBanner
from ..components.case_detail import CaseDetailPanel, fmt_int
from ..components.table import SimpleTable
from ..dialogs.case_close import CloseCaseDialog
from ..dialogs.case_history import CaseHistoryDialog
from ..dialogs.case_info import CaseInfoDialog
from ..job_listener import QtJobListener
from ..theme.icons import make_icon

if TYPE_CHECKING:
    pass


class CasesPage(QWidget):
    """Danh sách hồ sơ + panel chi tiết."""

    case_selected = Signal(str)  # path
    case_open_requested = Signal(str)
    case_deleted = Signal(str)  # path đã xóa
    case_state_changed = Signal(str, str)  # (path, trạng thái mới)
    case_updated = Signal(str)  # path có tên/thông tin/ghi chú thay đổi
    notify = Signal(str, str)  # (thông điệp, loại)

    # MainWindow gán hàm kiểm tra quyền theo vai trò; None = không chặn (test).
    require_permission = None
    case_allowed = None

    def __init__(self, ctx, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setObjectName("PageRoot")
        self._ctx = ctx
        self._cases = []
        self._current: Path | None = None
        # Mỗi tác vụ nền có listener riêng để sự kiện không lẫn giữa các tác vụ.
        self._history_listener = QtJobListener(self)
        self._history_listener.event.connect(self._on_history_event)
        self._package_listener = QtJobListener(self)
        self._package_listener.event.connect(self._on_package_event)
        self._list_listener = QtJobListener(self)
        self._list_listener.event.connect(self._on_list_event)
        self._history_name = ""

        layout = QHBoxLayout(self)
        layout.setContentsMargins(24, 20, 24, 20)
        layout.setSpacing(16)

        # Cột trái: bảng hồ sơ
        left = QVBoxLayout()
        title = QLabel("Hồ sơ vụ việc")
        title.setObjectName("PageTitle")
        sub = QLabel(
            "Mỗi hồ sơ là một bằng chứng đã phân tích — có thể mở lại "
            "để tra cứu mà không cần phân tích lại.")
        sub.setObjectName("PageSubtitle")
        sub.setWordWrap(True)
        left.addWidget(title)
        left.addWidget(sub)

        # filter bar
        filter_bar = QHBoxLayout()
        filter_bar.setSpacing(8)
        self.btn_all = QPushButton("Tất cả")
        self.btn_all.setCheckable(True)
        self.btn_all.setChecked(True)
        self.btn_active = QPushButton("Đang mở")
        self.btn_active.setCheckable(True)
        self.btn_closed = QPushButton("Đã đóng")
        self.btn_closed.setCheckable(True)
        for b in (self.btn_all, self.btn_active, self.btn_closed):
            b.setObjectName("SidebarItem")
            filter_bar.addWidget(b)
        filter_bar.addStretch(1)
        self.btn_export_list = QPushButton("Xuất danh sách…")
        self.btn_export_list.setToolTip(
            "Xuất các hồ sơ đang hiển thị (theo bộ lọc và từ khóa) ra CSV.")
        self.btn_export_list.clicked.connect(self._export_list)
        self.btn_package = QPushButton("Xuất gói hồ sơ…")
        self.btn_package.setToolTip(
            "Đóng gói case DB, sidecar SQLite, manifest và audit thành một ZIP.")
        self.btn_package.clicked.connect(self._package_case)
        self.btn_refresh = QPushButton("Làm mới")
        self.btn_refresh.setIcon(make_icon("refresh"))
        filter_bar.addWidget(self.btn_export_list)
        filter_bar.addWidget(self.btn_package)
        filter_bar.addWidget(self.btn_refresh)
        left.addLayout(filter_bar)

        self.banner = InfoBanner()
        left.addWidget(self.banner)

        headers = ["Ảnh mẫu", "Tên", "Nền tảng", "Tin nhắn", "Phục hồi",
                   "Cập nhật", "Trạng thái"]
        self.table = SimpleTable(headers)
        self.table.set_stretch_column(1)
        self.table.set_column_widths({0: 58, 2: 110, 3: 96, 4: 96, 5: 150,
                                      6: 110})
        self.table.table.verticalHeader().setDefaultSectionSize(44)
        self.table.rowSelected.connect(self._on_row_selected)
        self.table.rowActivated.connect(self._on_row_activated)
        left.addWidget(self.table, 1)
        layout.addLayout(left, 2)

        # Cột phải: panel chi tiết tự cuộn, hành động cố định ở đáy.
        self.detail_panel = CaseDetailPanel()
        self.detail_panel.open_requested.connect(self.case_open_requested.emit)
        self.detail_panel.close_requested.connect(self._close_case)
        self.detail_panel.reopen_requested.connect(self._reopen_case)
        self.detail_panel.edit_requested.connect(self._edit_case)
        self.detail_panel.history_requested.connect(self._show_history)
        self.detail_panel.delete_requested.connect(self._delete_case)
        layout.addWidget(self.detail_panel, 1)

        # signals
        self.btn_all.clicked.connect(lambda: self._set_filter("all"))
        self.btn_active.clicked.connect(lambda: self._set_filter("active"))
        self.btn_closed.clicked.connect(lambda: self._set_filter("closed"))
        self.btn_refresh.clicked.connect(self.refresh)

        settings = getattr(self._ctx, "settings", None)
        saved = (settings.get("case_filter", "all") if settings is not None
                 else "all")
        self._filter = saved if saved in ("all", "active", "closed") else "all"
        self._sync_filter_buttons()
        self.refresh()

    # -------------------------------------------------------- public
    def refresh(self) -> None:
        try:
            tz = float(getattr(self._ctx, "tz_hours", 7.0))
            try:
                self._cases = self._ctx.case_repo.list_cases(tz)
            except TypeError:  # repo cũ chưa nhận tham số múi giờ
                self._cases = self._ctx.case_repo.list_cases()
        except Exception as exc:  # noqa: BLE001
            self.banner.setText(f"Không đọc được danh sách hồ sơ: {exc}")
            self.banner.setVisible(True)
            self._cases = []
            self._current = None
            self.table.set_rows([])
            self.detail_panel.show_placeholder()
            return
        if not self._cases:
            self.banner.setText(
                "Chưa có hồ sơ nào. Hãy phân tích một bằng chứng ở trang "
                "Phân tích ảnh để tạo hồ sơ đầu tiên.")
            self.banner.setVisible(True)
            self._current = None
            self.table.set_rows([])
            self.detail_panel.show_placeholder()
        else:
            self.banner.setVisible(False)
            self._apply_filter()

    def apply_search(self, text: str) -> None:
        self.table.search_input.setText(text)

    def set_current_case(self, path: str | Path) -> None:
        """Đánh dấu hồ sơ đang mở trong bảng và hiện chi tiết."""
        self._current = Path(path)
        self._apply_filter()

    def open_case(self, path: str) -> None:
        self.set_current_case(path)

    # -------------------------------------------------------- internal
    def _set_filter(self, name: str) -> None:
        self._filter = name
        self._sync_filter_buttons()
        settings = getattr(self._ctx, "settings", None)
        if settings is not None:
            settings.set("case_filter", name)
        self._apply_filter()

    def _sync_filter_buttons(self) -> None:
        for button, name in ((self.btn_all, "all"), (self.btn_active, "active"),
                             (self.btn_closed, "closed")):
            button.setChecked(name == self._filter)

    def _visible_cases(self) -> list:
        out = []
        for c in self._cases:
            if self._filter == "active" and c.is_closed:
                continue
            if self._filter == "closed" and not c.is_closed:
                continue
            out.append(c)
        return sorted(out, key=self._sort_key)

    @staticmethod
    def _sort_key(case):
        # Hồ sơ đã đóng luôn xuống dưới; trong mỗi nhóm giữ thứ tự đã có.
        return (1 if case.is_closed else 0,)

    def _visible_rows(self) -> list[tuple]:
        return [(c.thumbnail, c.display_name, c.platform, fmt_int(c.messages),
                 fmt_int(c.recovered), c.updated_at, c.state_label)
                for c in self._visible_cases()]

    def _apply_filter(self) -> None:
        visible = self._visible_cases()
        self.table.set_rows(self._visible_rows())
        if not self._current:
            return
        for i, c in enumerate(visible):
            if str(c.case_path) == str(self._current):
                self.table.table.selectRow(i)
                self.detail_panel.show_case(c, self._case_preview(c))
                return
        # Hồ sơ đang chọn bị lọc khỏi danh sách hoặc vừa bị xóa.
        self._current = None
        self.table.table.clearSelection()
        self.detail_panel.show_placeholder()

    def _on_row_selected(self, row: int) -> None:
        """Cập nhật panel chi tiết ngay khi người dùng chọn một dòng."""
        visible = self._visible_cases()
        if not 0 <= row < len(visible):
            self._current = None
            self.detail_panel.show_placeholder()
            return
        c = visible[row]
        self._current = Path(c.case_path)
        self.detail_panel.show_case(c, self._case_preview(c))
        self.case_selected.emit(str(c.case_path))

    def _case_preview(self, case) -> bytes:
        """Ảnh xem lớn của hồ sơ đang chọn; repo cũ/không có ảnh đều trả rỗng."""
        try:
            return self._ctx.case_repo.sample_preview(case) or b""
        except Exception:  # noqa: BLE001 - lỗi ảnh không được chặn xem chi tiết
            return b""

    def _on_row_activated(self, row: int) -> None:
        visible = self._visible_cases()
        if 0 <= row < len(visible):
            self._on_row_selected(row)
            self.case_open_requested.emit(str(visible[row].case_path))

    def _actor(self) -> str:
        """Email người đang đăng nhập, dùng cho nhật ký; rỗng nếu chưa đăng nhập."""
        auth = getattr(self._ctx, "auth", None)
        if auth is None or not getattr(auth, "signed_in", False):
            return ""
        return str(getattr(auth, "email", "") or "")

    def _close_case(self, path: str) -> None:
        """Hỏi lý do rồi đánh dấu hồ sơ đã hoàn tất; dữ liệu giữ nguyên."""
        if not self._allowed("edit_cases"):
            return
        current = Path(path)
        case = next((c for c in self._cases
                     if str(c.case_path) == str(current)), None)
        name = case.display_name if case is not None else current.stem
        dialog = CloseCaseDialog(name, self)
        if dialog.exec() != QDialog.Accepted:
            return
        values = dialog.values()
        self._set_state(path, "closed", reason=values["reason"],
                        lock_edit=values["lock_edit"])

    def _reopen_case(self, path: str) -> None:
        if not self._allowed("edit_cases"):
            return
        self._set_state(path, "active")

    def _set_state(self, path: str, state: str, reason: str = "",
                   lock_edit: bool = False) -> None:
        current = Path(path)
        case = next((c for c in self._cases
                     if str(c.case_path) == str(current)), None)
        name = case.display_name if case is not None else current.stem
        try:
            if state == "closed":
                self._ctx.case_repo.close_case(
                    current, reason=reason, actor=self._actor(),
                    lock_edit=lock_edit)
            else:
                self._ctx.case_repo.reopen_case(
                    current, reason="Mở lại để tiếp tục xử lý",
                    actor=self._actor())
        except Exception as exc:  # noqa: BLE001 - báo lỗi cho người dùng
            self.notify.emit("Không đổi được trạng thái hồ sơ: %s" % exc,
                             "danger")
            return
        self._current = current
        # Giữ hồ sơ vừa đổi trạng thái trong tầm nhìn của bộ lọc hiện tại.
        if state == "closed" and self._filter == "active":
            self._set_filter("closed")
        elif state == "active" and self._filter == "closed":
            self._set_filter("active")
        else:
            self.refresh()
        if state == "closed":
            self.notify.emit("Đã đóng hồ sơ: " + name, "success")
        else:
            self.notify.emit("Đã mở lại hồ sơ: " + name, "success")
        self.case_state_changed.emit(str(current), state)

    def _edit_case(self, path: str) -> None:
        """Mở hộp thoại sửa tên, thông tin vụ việc và ghi chú của hồ sơ."""
        if not self._allowed("edit_cases"):
            return
        current = Path(path)
        case = next((c for c in self._cases
                     if str(c.case_path) == str(current)), None)
        if case is None:
            return
        if case.edit_locked:
            self.notify.emit(
                "Hồ sơ đã đóng và được khoá sửa. Mở lại hồ sơ trước khi sửa thông tin.",
                "danger")
            return
        dialog = CaseInfoDialog(case, self)
        if dialog.exec() != QDialog.Accepted:
            return
        new_images, removed_images = dialog.image_changes()
        extra = {}
        if new_images or removed_images:
            extra = {"add_sample_images": new_images,
                     "remove_sample_image_ids": removed_images,
                     "tz_hours": self._ctx.tz_hours}
        try:
            updated = self._ctx.case_repo.update_case_info(
                current, dialog.values(), actor=self._actor(), **extra)
        except Exception as exc:  # noqa: BLE001 - báo lỗi cho người dùng
            self.notify.emit("Không lưu được thông tin hồ sơ: %s" % exc,
                             "danger")
            return
        self._current = current
        self.refresh()
        self.notify.emit("Đã cập nhật hồ sơ: " + updated.display_name,
                         "success")
        self.case_updated.emit(str(current))

    def _allowed(self, permission: str) -> bool:
        check = self.require_permission
        return not callable(check) or bool(check(permission))

    def _export_list(self) -> None:
        """Xuất danh sách hồ sơ đang hiển thị ra CSV để lập bảng kê/báo cáo."""
        if not self._allowed("export"):
            return
        visible = self._visible_cases()
        ownership = getattr(self._ctx, "case_belongs_to_account", None)
        if callable(ownership):
            with contextlib.suppress(Exception):
                visible = [c for c in visible if bool(ownership(c.case_path))]
        if not visible:
            self.notify.emit("Không có hồ sơ nào đang hiển thị để xuất.",
                             "warning")
            return
        default = self._ctx.paths.data_dir / "danh_sach_ho_so.csv"
        path, _ = QFileDialog.getSaveFileName(
            self, "Xuất danh sách hồ sơ", str(default),
            "CSV (*.csv);;Tất cả tệp (*)")
        if not path:
            return
        if not path.lower().endswith(".csv"):
            path += ".csv"
        use = getattr(self._ctx, "use_export_list", None)
        if use is None:
            try:
                from ...application.export_case_list import ExportCaseListUseCase
                self._finish_list_export(ExportCaseListUseCase.write(visible, path))
            except OSError as exc:  # noqa: BLE001 - báo lỗi cho người dùng
                self.notify.emit("Không xuất được danh sách: %s" % exc, "danger")
            return
        self.btn_export_list.setEnabled(False)
        try:
            use.execute_async(visible, path, self._list_listener)
        except Exception as exc:  # noqa: BLE001 - báo lỗi cho người dùng
            self.btn_export_list.setEnabled(True)
            self.notify.emit("Không xuất được danh sách: %s" % exc, "danger")

    def _finish_list_export(self, result: dict) -> None:
        self.btn_export_list.setEnabled(True)
        name = Path(str((result or {}).get("path") or "")).name
        self.notify.emit("Đã xuất danh sách hồ sơ: " + name, "success")

    def _on_list_event(self, event: str, payload) -> None:
        if event == "done":
            self._finish_list_export(payload if isinstance(payload, dict) else {})
        elif event == "error":
            self.btn_export_list.setEnabled(True)
            detail = str(payload or "").strip()
            first = detail.splitlines()[0] if detail else "không rõ nguyên nhân"
            self.notify.emit("Không xuất được danh sách: " + first, "danger")
        elif event == "cancelled":
            self.btn_export_list.setEnabled(True)

    def _package_case(self) -> None:
        if not self._allowed("export"):
            return
        path = self.detail_panel.case_path
        if not path:
            self.notify.emit("Chọn một hồ sơ trước khi xuất gói.", "warning")
            return
        check = getattr(self, "case_allowed", None)
        if callable(check) and not check(path):
            return
        default = (self._ctx.paths.data_dir / "packages" /
                   (Path(path).stem + ".zalocase.zip"))
        out, _ = QFileDialog.getSaveFileName(
            self, "Xuất gói hồ sơ", str(default),
            "Gói hồ sơ (*.zip);;Tất cả tệp (*)")
        if not out:
            return
        use = getattr(self._ctx, "use_package", None)
        if use is None:
            self._package_sync(path, out)
            return
        self.btn_package.setEnabled(False)
        self.btn_package.setText("Đang đóng gói…")
        try:
            use.execute_async(path, out, self._package_listener)
        except Exception as exc:  # noqa: BLE001 - báo lỗi cho người dùng
            self._reset_package_button()
            self.notify.emit("Không xuất được gói hồ sơ: %s" % exc, "danger")

    def _reset_package_button(self) -> None:
        self.btn_package.setEnabled(True)
        self.btn_package.setText("Xuất gói hồ sơ…")

    def _package_sync(self, path: str, out: str) -> None:
        QApplication.setOverrideCursor(Qt.WaitCursor)
        try:
            from ...application.package_case import PackageCaseUseCase
            result = PackageCaseUseCase(self._ctx.case_repo).execute(path, out)
        except Exception as exc:  # noqa: BLE001 - báo lỗi cho người dùng
            self.notify.emit("Không xuất được gói hồ sơ: %s" % exc, "danger")
            return
        finally:
            QApplication.restoreOverrideCursor()
        self._finish_package(result)

    def _finish_package(self, result: dict) -> None:
        self._reset_package_button()
        self.notify.emit(
            "Đã xuất gói hồ sơ: %s (SHA-256 %s…)" % (
                Path(str((result or {}).get("path") or "")).name,
                str((result or {}).get("sha256") or "")[:16]),
            "success")

    def _on_package_event(self, event: str, payload) -> None:
        if event == "done":
            self._finish_package(payload if isinstance(payload, dict) else {})
        elif event == "error":
            self._reset_package_button()
            detail = str(payload or "").strip()
            first = detail.splitlines()[0] if detail else "không rõ nguyên nhân"
            self.notify.emit("Không xuất được gói hồ sơ: " + first, "danger")
        elif event == "cancelled":
            self._reset_package_button()
            self.notify.emit("Đã hủy đóng gói hồ sơ.", "warning")

    def _show_history(self, path: str) -> None:
        """Mở lịch sử audit; kiểm tra manifest/chuỗi hash chạy ở luồng nền."""
        current = Path(path)
        case = next((c for c in self._cases
                     if str(c.case_path) == str(current)), None)
        self._history_name = (case.display_name if case is not None
                              else current.stem)
        use = getattr(self._ctx, "use_history", None)
        if use is None:
            self._history_sync(current)
            return
        self.notify.emit("Đang kiểm tra toàn vẹn ảnh gốc và đọc lịch sử hồ sơ…", "info")
        try:
            use.execute_async(current, self._history_listener)
        except Exception as exc:  # noqa: BLE001 - báo lỗi cho người dùng
            self.notify.emit("Không đọc được lịch sử hồ sơ: %s" % exc, "danger")

    def _history_sync(self, current: Path) -> None:
        QApplication.setOverrideCursor(Qt.WaitCursor)
        try:
            entries = self._ctx.case_repo.audit_entries(current)
            integrity = self._ctx.case_repo.verify_integrity(current)
        except Exception as exc:  # noqa: BLE001 - báo lỗi cho người dùng
            self.notify.emit("Không đọc được lịch sử hồ sơ: %s" % exc,
                             "danger")
            return
        finally:
            QApplication.restoreOverrideCursor()
        self._open_history(entries, integrity)

    def _open_history(self, entries, integrity) -> None:
        CaseHistoryDialog(self._history_name or "hồ sơ", list(entries),
                          dict(integrity), self,
                          tz_hours=self._ctx.tz_hours).exec()

    def _on_history_event(self, event: str, payload) -> None:
        if event == "done":
            data = payload if isinstance(payload, dict) else {}
            self._open_history(list(data.get("entries") or []),
                               dict(data.get("integrity") or {}))
        elif event == "error":
            detail = str(payload or "").strip()
            first = detail.splitlines()[0] if detail else "không rõ nguyên nhân"
            self.notify.emit("Không đọc được lịch sử hồ sơ: " + first, "danger")
        elif event == "cancelled":
            self.notify.emit("Đã hủy kiểm tra toàn vẹn hồ sơ.", "warning")

    def _delete_case(self, path: str) -> None:
        """Xác nhận rồi xóa hồ sơ đang chọn (DB + dữ liệu giải nén do app tạo)."""
        if not self._allowed("edit_cases"):
            return
        current = Path(path)
        case = next((c for c in self._cases
                     if str(c.case_path) == str(current)), None)
        name = case.name if case is not None else current.stem

        box = QMessageBox(self)
        box.setIcon(QMessageBox.Warning)
        box.setWindowTitle("Xóa hồ sơ")
        box.setText(f"Xóa hồ sơ \"{name}\"?")
        box.setInformativeText(
            "Toàn bộ dữ liệu của hồ sơ sẽ bị xóa và không thể khôi phục. "
            "Ảnh bằng chứng gốc không bị xóa.")
        btn_delete = box.addButton("Xóa hồ sơ", QMessageBox.DestructiveRole)
        btn_cancel = box.addButton("Hủy", QMessageBox.RejectRole)
        box.setDefaultButton(btn_cancel)
        box.exec()
        if box.clickedButton() is not btn_delete:
            return
        try:
            result = self._ctx.case_repo.delete_case(current)
        except Exception as exc:  # noqa: BLE001 - báo lỗi cho người dùng
            self.notify.emit(f"Không xóa được hồ sơ: {exc}", "danger")
            return
        self._current = None
        self.refresh()
        self.detail_panel.show_placeholder()
        errors = list(result.get("errors") or [])
        if errors:
            self.notify.emit(
                "Đã xóa hồ sơ nhưng còn lỗi: " + "; ".join(errors), "warning")
        else:
            self.notify.emit("Đã xóa hồ sơ: " + name, "success")
        self.case_deleted.emit(str(current))
