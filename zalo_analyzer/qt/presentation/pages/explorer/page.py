"""ExplorerPage: duyệt tin nhắn / danh bạ / cuộc gọi của một vụ việc.

Đây là màn hình làm việc chính: dữ liệu đọc trực tiếp từ case DB qua
CaseRepository (phân trang phía SQLite), nên mở được vụ việc hàng triệu tin
nhắn mà không nạp cả bảng vào RAM. Xuất dữ liệu dùng đúng export_job của
engine cũ (audit + tệp đính kèm).

Phần cột / ô dữ liệu / bảng nằm ở columns, cells, dataset_tab để trang
này chỉ còn điều phối.
"""
from __future__ import annotations

import contextlib
from pathlib import Path
from typing import TYPE_CHECKING

from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import QComboBox, QFileDialog, QHBoxLayout, QLabel, QPushButton, QTabWidget, QVBoxLayout, QWidget

from .....core.services.export_service import ExportService
from .....core.store.case_store import CaseSchemaError
from ....domain.entities import ExportRequest
from ...components.cards import InfoBanner
from ...dialogs.detail import RecordDetailDialog
from ...dialogs.export import ExportDialog, LogDialog
from ...job_listener import QtJobListener
from ...status_filters import split_filter
from ...theme.icons import make_icon
from .cells import call_cells, contact_cells, fmt_int, message_cells
from .columns import CALL_COLUMNS, CONTACT_COLUMNS, MESSAGE_COLUMNS, PAGE_SIZE
from .dataset_tab import DatasetTab

if TYPE_CHECKING:
    pass


class ExplorerPage(QWidget):
    """Trang duyệt dữ liệu vụ việc (tin nhắn / danh bạ / cuộc gọi)."""

    notify = Signal(str, str)          # (thông điệp, loại: info/success/danger)
    case_opened = Signal(str)          # đường dẫn case đang mở
    job_line = Signal(str)             # một dòng nhật ký mới của tác vụ đang chạy

    # MainWindow gán hàm này: trả True nếu đã đăng nhập (hoặc vừa đăng nhập).
    require_auth = None
    # MainWindow gán hàm này: chỉ cho xuất hồ sơ thuộc tài khoản đang đăng nhập.
    case_allowed = None

    def __init__(self, ctx, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setObjectName("PageRoot")
        self._ctx = ctx
        self._case: Path | None = None
        self._meta: dict = {}
        self._busy = False
        self._listener = QtJobListener(self)
        self._listener.event.connect(self._on_job_event)
        # Nhật ký của lần xuất gần nhất: thông báo lỗi phải mở được đúng nội dung này.
        self._job_log: list[str] = []
        self._last_job_title = ""
        self._export_job_id = None
        self._last_export_dir: Path | None = None

        layout = QVBoxLayout(self)
        layout.setContentsMargins(24, 20, 24, 20)
        layout.setSpacing(14)

        title = QLabel("Dữ liệu vụ việc")
        title.setObjectName("PageTitle")
        layout.addWidget(title)
        sub = QLabel("Đọc trực tiếp từ case DB: tin nhắn, danh bạ và lịch sử cuộc gọi, "
                     "kể cả bản ghi phục hồi từ WAL / journal.")
        sub.setObjectName("PageSubtitle")
        sub.setWordWrap(True)
        layout.addWidget(sub)

        pick = QHBoxLayout()
        pick.setSpacing(8)
        lbl = QLabel("Hồ sơ")
        self.case_box = QComboBox()
        self.case_box.setMinimumWidth(360)
        self.case_box.currentIndexChanged.connect(self._on_case_changed)
        self.btn_refresh = QPushButton("Làm mới")
        self.btn_refresh.setIcon(make_icon("refresh"))
        self.btn_refresh.clicked.connect(self.refresh_cases)
        self.btn_open = QPushButton("Mở case…")
        self.btn_open.clicked.connect(self._browse_case)
        pick.addWidget(lbl)
        pick.addWidget(self.case_box, 1)
        pick.addWidget(self.btn_refresh)
        pick.addWidget(self.btn_open)
        self.btn_cancel_export = QPushButton("Hủy xuất")
        self.btn_cancel_export.setVisible(False)
        self.btn_cancel_export.clicked.connect(self._cancel_export)
        pick.addWidget(self.btn_cancel_export)
        self.btn_open_export = QPushButton("Mở thư mục xuất")
        self.btn_open_export.setEnabled(False)
        self.btn_open_export.clicked.connect(self._open_export_folder)
        pick.addWidget(self.btn_open_export)
        self.btn_export_history = QPushButton("Lịch sử xuất")
        self.btn_export_history.clicked.connect(self._show_export_history)
        pick.addWidget(self.btn_export_history)
        layout.addLayout(pick)

        self.summary = QLabel("Chưa mở hồ sơ nào.")
        self.summary.setObjectName("AppBreadcrumb")
        self.summary.setWordWrap(True)
        layout.addWidget(self.summary)

        self.banner = InfoBanner()
        self.banner.setVisible(False)
        self.banner.setCursor(Qt.PointingHandCursor)
        self.banner.setToolTip("Bấm để xem nhật ký của tác vụ")
        self.banner.mousePressEvent = self._show_job_log   # type: ignore[method-assign]
        layout.addWidget(self.banner)

        self.tabs = QTabWidget()
        self.tab_messages = DatasetTab(MESSAGE_COLUMNS, with_status=True)
        self.tab_contacts = DatasetTab(CONTACT_COLUMNS)
        self.tab_calls = DatasetTab(CALL_COLUMNS)
        self.tabs.addTab(self.tab_messages, "Tin nhắn")
        self.tabs.addTab(self.tab_contacts, "Danh bạ")
        self.tabs.addTab(self.tab_calls, "Cuộc gọi")
        layout.addWidget(self.tabs, 1)

        for tab in (self.tab_messages, self.tab_contacts, self.tab_calls):
            tab.loadMoreRequested.connect(lambda: self._load(append=True))
            tab.exportRequested.connect(self._export_current)
        self.tab_messages.rowActivated.connect(self._show_message)
        self.tab_contacts.rowActivated.connect(self._show_contact)
        self.tab_calls.rowActivated.connect(self._show_call)
        self.tab_messages.search.textChangedDebounced.connect(lambda _t: self._reload())
        self.tab_contacts.search.textChangedDebounced.connect(lambda _t: self._reload())
        self.tab_calls.search.textChangedDebounced.connect(lambda _t: self._reload())
        self.tab_messages.status.currentIndexChanged.connect(lambda _i: self._reload())
        self.tabs.currentChanged.connect(lambda _i: self._load(append=False))

        self.refresh_cases()

    # ------------------------------------------------------------------ API
    def current_case(self) -> Path | None:
        return self._case

    def open_case(self, path: str | Path) -> None:
        """Mở một case từ trang khác (dashboard, danh sách hồ sơ)."""
        p = Path(path)
        idx = self.case_box.findData(str(p))
        if idx < 0:
            self.case_box.blockSignals(True)
            self.case_box.addItem(p.stem, str(p))
            idx = self.case_box.count() - 1
            self.case_box.blockSignals(False)
        self.case_box.setCurrentIndex(idx)
        self._activate(p)

    def refresh_cases(self) -> None:
        current = str(self._case) if self._case else ""
        cases = self._ctx.case_repo.list_cases(self._ctx.tz_hours)
        self.case_box.blockSignals(True)
        self.case_box.clear()
        for c in cases:
            platform = c.platform or "?"
            self.case_box.addItem(f"{c.name} · {platform} · {fmt_int(c.messages)} tin",
                                  str(c.case_path))
        self.case_box.blockSignals(False)
        if not cases:
            self._case = None
            self._meta = {}
            self.summary.setText("Chưa có hồ sơ nào. Hãy phân tích một ảnh bằng chứng trước.")
            self.banner.setVisible(False)
            for tab in (self.tab_messages, self.tab_contacts, self.tab_calls):
                tab.reset()
            return
        idx = self.case_box.findData(current)
        self.case_box.setCurrentIndex(idx if idx >= 0 else 0)
        self._activate(Path(self.case_box.currentData()))

    def apply_search(self, text: str) -> None:
        """Áp dụng tìm kiếm từ ô tìm kiếm toàn cục (Ctrl+K) ngay lập tức."""
        tab = self._current_tab()
        tab.search.blockSignals(True)
        tab.search.setText(text)
        tab.search.blockSignals(False)
        self._reload()

    # -------------------------------------------------------------- internal
    def _current_tab(self) -> DatasetTab:
        return (self.tab_messages, self.tab_contacts, self.tab_calls)[
            max(0, self.tabs.currentIndex())]

    def _on_case_changed(self, _index: int) -> None:
        data = self.case_box.currentData()
        if data:
            self._activate(Path(data))

    def _activate(self, path: Path) -> None:
        self._case = path
        self.case_opened.emit(str(path))
        try:
            self._meta = self._ctx.case_repo.meta(path)
        except CaseSchemaError as exc:
            # Bản mới hơn: hiện đúng lời khuyên, không phải lỗi SQL thô.
            self._meta = {}
            self.banner.setText(str(exc))
            self.banner.setVisible(True)
            for tab in (self.tab_messages, self.tab_contacts, self.tab_calls):
                tab.reset()
            return
        except Exception as exc:  # noqa: BLE001
            self._meta = {}
            self.banner.setText(f"Không đọc được case: {exc}")
            self.banner.setVisible(True)
            return
        self._update_summary()
        for tab in (self.tab_messages, self.tab_contacts, self.tab_calls):
            tab.reset()
        self._load(append=False)

    def _update_summary(self) -> None:
        meta = self._meta
        sha = (meta.get("sha256") or "")[:24]
        platform = meta.get("platform") or "?"
        recovered = fmt_int(meta.get("recovered_total", 0))
        deleted = fmt_int(meta.get("recovered_deleted", 0))
        edited = fmt_int(meta.get("recovered_edited", 0))
        parts = [
            "Nền tảng: " + platform,
            "Tin nhắn: " + fmt_int(meta.get("message_count", 0)),
            "Phục hồi: " + recovered,
            "Liên hệ: " + fmt_int(meta.get("contacts_total", 0)),
            "Cuộc gọi: " + fmt_int(meta.get("call_total", 0)),
            "SHA-256: " + (sha + "…" if sha else "(không có)"),
        ]
        self.summary.setText("   ·   ".join(parts))
        source = meta.get("source_dir") or "—"
        self.banner.setText(
            f"Nguồn: {source}. Bản ghi phục hồi gồm {deleted} đã xóa, "
            f"{edited} đã sửa — lọc theo Trạng thái hoặc chiều Gửi/Nhận.")
        self.banner.setVisible(True)

    def _reload(self) -> None:
        self._load(append=False)

    def _load(self, *, append: bool) -> None:
        if self._case is None or self._busy:
            return
        tab = self._current_tab()
        kind = ("messages", "contacts", "calls")[max(0, self.tabs.currentIndex())]
        offset = len(tab.rows) if append else 0
        text = tab.search.text().strip()
        selected = tab.status.currentData() if kind == "messages" else None
        status, direction = split_filter(selected)
        tz = self._ctx.tz_hours
        self._busy = True
        tab.set_busy(True)
        try:
            repo = self._ctx.case_repo
            if kind == "messages":
                result = repo.messages_page(self._case, offset, PAGE_SIZE, text, status, tz,
                                            direction=direction)
            elif kind == "contacts":
                result = repo.contacts_page(self._case, offset, PAGE_SIZE, text, tz)
            else:
                result = repo.calls_page(self._case, offset, PAGE_SIZE, text, tz)
        except Exception as exc:  # noqa: BLE001
            self.notify.emit(f"Lỗi đọc dữ liệu: {exc}", "danger")
            self._busy = False
            tab.set_busy(False)
            return
        finally:
            tab.set_busy(False)
            self._busy = False

        if not append:
            tab.reset()
        tab.total = result.total
        if kind == "messages":
            tab.append_rows(result.rows, message_cells)
        elif kind == "contacts":
            tab.append_rows(result.rows, contact_cells)
        else:
            tab.append_rows(result.rows, call_cells)
        tab.update_count()
        if not result.rows and not append:
            self.notify.emit("Không có bản ghi phù hợp bộ lọc.", "info")

    # -------------------------------------------------------------- details
    def _show_message(self, row: int) -> None:
        rows = self.tab_messages.rows
        if not (0 <= row < len(rows)):
            return
        (_rid, time, direction, status, sender, receiver, content,
         attachment, note, conv, sender_id, origin) = rows[row]
        fields = [
            ("Thời gian", time), ("Hướng", direction), ("Trạng thái", status or "Còn trong DB"),
            ("Người gửi", f"{sender} ({sender_id})" if sender_id else sender),
            ("Người nhận", receiver), ("Hội thoại", conv),
            ("Đính kèm", attachment), ("Vị trí phục hồi", origin), ("Ghi chú", note),
        ]
        on_open = None
        if attachment and self._case is not None:
            case_path = Path(self._case)
            rid = int(_rid)
            on_open = lambda: self._ctx.case_repo.extract_attachment(  # noqa: E731
                case_path, rid, self._ctx.paths.cache_dir / "attachments" / case_path.stem)
        RecordDetailDialog("Chi tiết tin nhắn", fields, content, self,
                           on_open_attachment=on_open).exec()

    def _show_contact(self, row: int) -> None:
        rows = self.tab_contacts.rows
        if not (0 <= row < len(rows)):
            return
        uid, name, phone, messages, sent, last, source = rows[row]
        fields = [("Zalo ID", uid), ("Tên", name), ("Điện thoại", phone),
                  ("Tin nhắn 1-1", fmt_int(int(messages))),
                  ("Đã gửi", fmt_int(int(sent))), ("Lần cuối", last),
                  ("Nguồn", source)]
        dlg = RecordDetailDialog(f"Liên hệ: {name or uid}", fields, "", self)
        if dlg.exec():
            name = (name or "").strip()
            if name:
                self.tabs.setCurrentIndex(0)
                self.tab_messages.search.setText(name)

    def _show_call(self, row: int) -> None:
        rows = self.tab_calls.rows
        if not (0 <= row < len(rows)):
            return
        ts, direction, peer_name, peer_id, call_type, duration, outcome, source = rows[row]
        fields = [("Thời gian", ts), ("Hướng", direction), ("Tên", peer_name),
                  ("Zalo ID", peer_id), ("Loại", call_type), ("Thời lượng", duration),
                  ("Kết quả", outcome), ("Nguồn", source)]
        RecordDetailDialog("Chi tiết cuộc gọi", fields, "", self).exec()

    # --------------------------------------------------------------- export
    def set_signed_in(self, signed_in: bool) -> None:
        """Hiện/ẩn nhắc đăng nhập cạnh nút Xuất trên cả ba tab."""
        for tab in (self.tab_messages, self.tab_contacts, self.tab_calls):
            tab.lock_hint.setVisible(not signed_in)

    def _export_current(self) -> None:
        if self._case is None:
            self.notify.emit("Chưa mở hồ sơ nào.", "warning")
            return
        if self.require_auth is not None and not self.require_auth():
            return
        check = getattr(self, "case_allowed", None)
        if callable(check) and not check(self._case):
            return
        kind = ("messages", "contacts", "calls")[max(0, self.tabs.currentIndex())]
        dest = self._ctx.paths.data_dir / "exports" / self._case.stem
        dlg = ExportDialog(kind, dest, self)
        if not dlg.exec():
            return
        dest = dlg.dest()
        # Nếu thư mục đích không cho ghi: hỏi chạy với quyền quản trị hay lưu vào thư mục tài khoản.
        if not ExportService._folder_writable(dest):
            from PySide6.QtWidgets import QMessageBox
            box = QMessageBox(self)
            box.setWindowTitle("Không ghi được vào thư mục đích")
            box.setText(f"Không ghi được vào:\n{dest}\n\nChọn cách xử lý.")
            btn_admin = box.addButton("Chạy với quyền quản trị", QMessageBox.AcceptRole)
            btn_fallback = box.addButton("Lưu vào thư mục tài khoản", QMessageBox.ActionRole)
            box.addButton("Hủy", QMessageBox.RejectRole)
            box.exec()
            clicked = box.clickedButton()
            if clicked is btn_admin:
                self._restart_as_admin()
                return
            if clicked is btn_fallback:
                dest = self._ctx.paths.data_dir / "exports" / self._case.stem
            else:
                self.notify.emit("Đã hủy xuất dữ liệu", "info")
                return
        audit = list(self._meta.get("audit") or [])
        req = ExportRequest(
            case_path=self._case,
            dest=dest,
            fmt=dlg.fmt(),
            dataset=dlg.dataset(),
            tz_hours=self._ctx.tz_hours,
            with_attachments=dlg.with_attachments(),
            log_text="",
            user=self._ctx.auth.email,
            owner_dir=self._ctx.paths.case_dir,
        )
        self._job_log = []
        self._last_job_title = "Nhật ký xuất dữ liệu"
        self.banner.setText(f"Đang xuất {dlg.dataset()} ({dlg.fmt()})…")
        self.banner.setVisible(True)
        self.btn_cancel_export.setVisible(True)
        try:
            self._export_job_id = self._ctx.use_export.execute(req, audit, self._listener)
        except Exception as exc:  # noqa: BLE001 - báo lỗi ngay, không để nút Xuất "im lặng"
            self.btn_cancel_export.setVisible(False)
            self._export_job_id = None
            self.banner.setText(f"Không bắt đầu được lần xuất: {exc}")
            self.notify.emit(f"Không bắt đầu được lần xuất: {exc}", "danger")

    def _show_job_log(self, _event=None) -> None:
        """Mở nhật ký của tác vụ vừa chạy (bấm vào dải thông báo hoặc nút "Nhật ký")."""
        dlg = LogDialog(self._last_job_title or "Nhật ký tác vụ", self._job_log, parent=self)
        # Tác vụ còn chạy: nhật ký tự cập nhật từng dòng, không đứng ở dòng cũ.
        self.job_line.connect(dlg.append_line)
        try:
            dlg.exec()
        finally:
            with contextlib.suppress(RuntimeError, TypeError):
                self.job_line.disconnect(dlg.append_line)

    def _on_job_event(self, event: str, payload) -> None:
        if event in ("log", "status"):
            line = str(payload)
            if line:
                self._job_log.append(line)
                self.job_line.emit(line)
                if event == "status":
                    self.banner.setText(line)
            return
        if event == "progress":
            with contextlib.suppress(TypeError, ValueError):
                self.banner.setText(f"Đang xuất dữ liệu… {int(float(payload))}%")
        elif event == "done":
            self.btn_cancel_export.setVisible(False)
            self._export_job_id = None
            data = payload if isinstance(payload, dict) else {}
            path = str(data.get("file") or data.get("path") or "")
            if path:
                self._last_export_dir = Path(path).parent
                self.btn_open_export.setEnabled(True)
            created = list(data.get("audit_new") or [])
            if created:
                self._meta.setdefault("audit", [])
                self._meta["audit"].extend(created)
                if self._case is not None:
                    # audit phải nằm trong case DB, không chỉ trong RAM
                    with contextlib.suppress(Exception):
                        self._ctx.case_repo.append_audit(self._case, created)
            done_line = "Đã xuất xong: " + (path or "xong")
            self._job_log.append(done_line)
            self.job_line.emit(done_line)
            self.banner.setText("Đã xuất: " + (path or "xong") + " (bấm để xem nhật ký)")
            name = Path(path).name if path else "xong"
            self.notify.emit("Đã xuất dữ liệu: " + name, "success")
        elif event == "cancelled":
            self.btn_cancel_export.setVisible(False)
            self._export_job_id = None
            self.banner.setText("Đã hủy xuất dữ liệu")
            self.notify.emit("Đã hủy xuất dữ liệu", "info")
            return
        elif event == "error":
            self.btn_cancel_export.setVisible(False)
            self._export_job_id = None
            # Giữ nguyên văn lỗi (kèm traceback) để người dùng đọc và gửi lại, không nuốt mất.
            detail = str(payload or "").strip()
            self._job_log.append(detail)
            self.job_line.emit(detail)
            first = detail.splitlines()[0] if detail else "không rõ nguyên nhân"
            self.banner.setText(f"Xuất dữ liệu thất bại: {first} — bấm để xem nhật ký.")
            self.notify.emit("Xuất dữ liệu thất bại: " + first, "danger")
            LogDialog("Nhật ký xuất dữ liệu (lỗi)", self._job_log, failed=True, parent=self).exec()

    def _cancel_export(self) -> None:
        jid = getattr(self, "_export_job_id", None)
        if jid is None:
            return
        runner = getattr(self._ctx, "job_runner", None)
        if runner is not None:
            runner.cancel(jid)
        self.banner.setText("Đang hủy xuất dữ liệu…")

    def _restart_as_admin(self) -> None:
        import ctypes
        import subprocess
        import sys

        if sys.platform != "win32":
            self.notify.emit("Chỉ hỗ trợ chạy với quyền quản trị trên Windows", "warning")
            return
        try:
            params = subprocess.list2cmdline(sys.argv)
            ctypes.windll.shell32.ShellExecuteW(None, "runas", sys.executable, params, None, 1)
        except Exception as exc:  # noqa: BLE001
            self.notify.emit(f"Không khởi động được với quyền quản trị: {exc}", "danger")
            return
        from PySide6.QtWidgets import QApplication
        app = QApplication.instance()
        if app is not None:
            app.quit()

    def _open_export_folder(self) -> None:
        if self._last_export_dir is None:
            return
        try:
            import os
            os.startfile(str(self._last_export_dir))
        except OSError as exc:
            self.notify.emit(f"Không mở được thư mục xuất: {exc}", "danger")

    def _show_export_history(self) -> None:
        import json
        lines: list[str] = []
        root = self._ctx.paths.data_dir / "exports"
        if root.is_dir():
            for hist in sorted(root.rglob("export_history.json")):
                try:
                    entries = json.loads(hist.read_text(encoding="utf-8"))
                except (OSError, ValueError):
                    continue
                if not isinstance(entries, list):
                    continue
                for e in entries:
                    lines.append(
                        f"{e.get('time', '')} | {e.get('dataset', '')} | "
                        f"{e.get('file', '')} | đính kèm: {e.get('attachments', 0)}")
        if not lines:
            lines = ["(chưa có lịch sử xuất nào)"]
        from ...dialogs.export import LogDialog
        LogDialog("Lịch sử xuất dữ liệu", lines, parent=self).exec()

    def _browse_case(self) -> None:
        path, _ = QFileDialog.getOpenFileName(
            self, "Mở case DB", str(self._ctx.paths.case_dir),
            "Case (*.zalocase.sqlite);;SQLite (*.sqlite *.db)")
        if path:
            self.open_case(path)
