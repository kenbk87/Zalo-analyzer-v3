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

from PySide6.QtCore import Signal
from PySide6.QtWidgets import QComboBox, QFileDialog, QHBoxLayout, QLabel, QPushButton, QTabWidget, QVBoxLayout, QWidget

from .....core.store.case_store import CaseSchemaError
from ....domain.entities import ExportRequest
from ...components.cards import InfoBanner
from ...dialogs.detail import RecordDetailDialog
from ...dialogs.export import ExportDialog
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

    # MainWindow gán hàm này: trả True nếu đã đăng nhập (hoặc vừa đăng nhập).
    require_auth = None

    def __init__(self, ctx, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setObjectName("PageRoot")
        self._ctx = ctx
        self._case: Path | None = None
        self._meta: dict = {}
        self._busy = False
        self._listener = QtJobListener(self)
        self._listener.event.connect(self._on_job_event)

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
        layout.addLayout(pick)

        self.summary = QLabel("Chưa mở hồ sơ nào.")
        self.summary.setObjectName("AppBreadcrumb")
        self.summary.setWordWrap(True)
        layout.addWidget(self.summary)

        self.banner = InfoBanner()
        self.banner.setVisible(False)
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
        kind = ("messages", "contacts", "calls")[max(0, self.tabs.currentIndex())]
        dest = self._ctx.paths.data_dir / "exports" / self._case.stem
        dlg = ExportDialog(kind, dest, self)
        if not dlg.exec():
            return
        audit = list(self._meta.get("audit") or [])
        req = ExportRequest(
            case_path=self._case,
            dest=dlg.dest(),
            fmt=dlg.fmt(),
            dataset=dlg.dataset(),
            tz_hours=self._ctx.tz_hours,
            with_attachments=dlg.with_attachments(),
            log_text="",
            user=self._ctx.auth.email,
        )
        self.banner.setText(f"Đang xuất {dlg.dataset()} ({dlg.fmt()})…")
        self.banner.setVisible(True)
        self._ctx.use_export.execute(req, audit, self._listener)

    def _on_job_event(self, event: str, payload) -> None:
        if event == "log":
            return
        if event == "progress":
            with contextlib.suppress(TypeError, ValueError):
                self.banner.setText(f"Đang xuất dữ liệu… {int(float(payload))}%")
        elif event == "done":
            data = payload if isinstance(payload, dict) else {}
            path = str(data.get("file") or data.get("path") or "")
            created = list(data.get("audit_new") or [])
            if created:
                self._meta.setdefault("audit", [])
                self._meta["audit"].extend(created)
                if self._case is not None:
                    # audit phải nằm trong case DB, không chỉ trong RAM
                    with contextlib.suppress(Exception):
                        self._ctx.case_repo.append_audit(self._case, created)
            self.banner.setText("Đã xuất: " + (path or "xong"))
            name = Path(path).name if path else "xong"
            self.notify.emit("Đã xuất dữ liệu: " + name, "success")
        elif event == "error":
            self.banner.setText("Xuất dữ liệu thất bại — xem chi tiết trong nhật ký.")
            self.notify.emit("Xuất dữ liệu thất bại.", "danger")

    def _browse_case(self) -> None:
        path, _ = QFileDialog.getOpenFileName(
            self, "Mở case DB", str(self._ctx.paths.case_dir),
            "Case (*.zalocase.sqlite);;SQLite (*.sqlite *.db)")
        if path:
            self.open_case(path)
