"""MessagesPage: nhắn tin giữa quản trị viên và các tài khoản người dùng.

- Quản trị viên chọn một tài khoản trong danh sách rồi gửi tin nhắn.
- Người dùng chỉ nhắn tin với quản trị viên.
- Tin nhắn lưu tại máy và đồng bộ qua Firebase ở luồng nền; lỗi mạng không
  làm treo giao diện.
"""
from __future__ import annotations

import html
from types import SimpleNamespace

from PySide6.QtCore import Qt, QTimer, Signal
from PySide6.QtWidgets import (
    QComboBox,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QListWidget,
    QListWidgetItem,
    QPushButton,
    QTextBrowser,
    QVBoxLayout,
    QWidget,
)

from ...domain.auth_entities import ADMIN_EMAIL
from ...domain.protocols import AccountError
from ..components.cards import InfoBanner, Panel
from ..job_listener import QtJobListener

_SYNC_TEXT = "Tải tin nhắn mới"


def _stamp(stamp: str) -> str:
    text = str(stamp or "").strip()
    return text[:16].replace("T", " ") if text else ""


class MessagesPage(QWidget):
    """Hộp thư giữa quản trị viên và người dùng."""

    notify = Signal(str, str)
    unreadChanged = Signal()

    def __init__(self, ctx, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setObjectName("PageRoot")
        self._ctx = ctx
        self._busy = False
        self._action = ""
        self._target = ""
        self._listener = QtJobListener(self)
        self._listener.event.connect(self._on_job_event)

        layout = QVBoxLayout(self)
        layout.setContentsMargins(24, 20, 24, 20)
        layout.setSpacing(12)

        title = QLabel("Tin nhắn")
        title.setObjectName("PageTitle")
        layout.addWidget(title)
        sub = QLabel("Quản trị viên nhắn tin cho từng tài khoản người dùng và người dùng "
                     "nhắn tin lại quản trị viên. Tin nhắn đồng bộ qua Firebase giữa các máy.")
        sub.setObjectName("PageSubtitle")
        sub.setWordWrap(True)
        layout.addWidget(sub)

        self.banner = InfoBanner()
        self.banner.setVisible(False)
        layout.addWidget(self.banner)

        panel = Panel("Hội thoại")
        picker = QHBoxLayout()
        self.contact_lbl = QLabel("Tài khoản")
        picker.addWidget(self.contact_lbl)
        self.contact_box = QComboBox()
        self.contact_box.setMinimumWidth(280)
        self.contact_box.currentIndexChanged.connect(self._on_contact_changed)
        picker.addWidget(self.contact_box, 1)
        self.btn_sync = QPushButton(_SYNC_TEXT)
        self.btn_sync.setToolTip("Tải tin nhắn mới nhất từ Firebase")
        self.btn_sync.clicked.connect(self._on_sync)
        picker.addWidget(self.btn_sync)
        panel.body_layout.addLayout(picker)

        # Danh sách tất cả tài khoản (quản trị viên): hiện số tin nhắn mới của từng tài khoản,
        # bấm một dòng là mở ngay hội thoại đó.
        self.account_list = QListWidget()
        self.account_list.setMaximumHeight(130)
        self.account_list.currentItemChanged.connect(self._on_account_list_changed)
        self.account_list.setVisible(False)
        panel.body_layout.addWidget(self.account_list)

        self.chat_view = QTextBrowser()
        self.chat_view.setObjectName("ChatView")
        self.chat_view.setOpenExternalLinks(False)
        self.chat_view.setMinimumHeight(320)
        panel.body_layout.addWidget(self.chat_view)

        composer = QHBoxLayout()
        self.input_edit = QLineEdit()
        self.input_edit.setPlaceholderText("Nhập tin nhắn…")
        self.input_edit.returnPressed.connect(self._on_send)
        composer.addWidget(self.input_edit, 1)
        self.btn_send = QPushButton("Gửi")
        self.btn_send.setObjectName("PrimaryButton")
        self.btn_send.clicked.connect(self._on_send)
        composer.addWidget(self.btn_send)
        panel.body_layout.addLayout(composer)
        layout.addWidget(panel, 1)

        self._timer = QTimer(self)
        self._timer.setInterval(15_000)
        self._timer.timeout.connect(self._auto_sync)
        self._timer.start()
        self.refresh()

    # ------------------------------------------------------------ dữ liệu
    def _use_case(self):
        return getattr(self._ctx, "use_accounts", None)

    def _auth(self):
        return getattr(self._ctx, "auth", None)

    def _signed_in(self) -> bool:
        auth = self._auth()
        return bool(auth is not None and getattr(auth, "signed_in", False))

    def _is_admin(self) -> bool:
        auth = self._auth()
        return bool(self._signed_in() and getattr(auth, "is_admin", False))

    def _email(self) -> str:
        auth = self._auth()
        return str(getattr(auth, "email", "") or "").strip().lower()

    def _set_busy(self, busy: bool) -> None:
        self._busy = busy
        self.btn_sync.setEnabled(not busy and self._signed_in())
        self.btn_send.setEnabled(not busy and self._signed_in())
        self.input_edit.setEnabled(not busy and self._signed_in())
        self.contact_box.setEnabled(not busy and self._is_admin())
        self.btn_sync.setText("Đang tải…" if busy and self._action == "sync" else _SYNC_TEXT)

    def _run_background(self, action: str, runner_call, fallback) -> None:
        if self._busy:
            return
        use = self._use_case()
        if use is None:
            return
        self._action = action
        self._set_busy(True)
        job_id = None
        if callable(runner_call):
            try:
                job_id = runner_call()
            except Exception as exc:  # noqa: BLE001 - không để lỗi khởi chạy làm treo trang
                self._set_busy(False)
                self._flash(str(exc), error=True)
                return
        if job_id is None:
            self._set_busy(False)
            fallback()

    def refresh(self) -> None:
        use = self._use_case()
        signed = self._signed_in()
        admin = self._is_admin()
        if not signed or use is None:
            self.contact_box.blockSignals(True)
            self.contact_box.clear()
            self.contact_box.blockSignals(False)
            self.contact_lbl.setVisible(False)
            self.contact_box.setVisible(False)
            self.account_list.setVisible(False)
            self.account_list.clear()
            self.chat_view.setHtml(
                "<p style='color:#64748b'>Đăng nhập để xem và gửi tin nhắn với quản trị viên.</p>")
            self._set_busy(False)
            self.btn_sync.setEnabled(False)
            self.btn_send.setEnabled(False)
            self.input_edit.setEnabled(False)
            return
        self.contact_lbl.setVisible(admin)
        self.contact_box.setVisible(admin)
        self.account_list.setVisible(admin)
        if admin:
            self._fill_contacts(use)
            self._target = str(self.contact_box.currentData() or "")
            if not self._target:
                self.chat_view.setHtml(
                    "<p style='color:#64748b'>Chưa có tài khoản người dùng nào để nhắn tin.</p>")
                self._set_busy(self._busy)
                return
        else:
            self.contact_box.blockSignals(True)
            self.contact_box.clear()
            self.contact_box.blockSignals(False)
            self.account_list.clear()
            self._target = self._email()
        self._render(use)
        self._set_busy(self._busy)

    def _unread_map(self, use) -> dict[str, int]:
        getter = getattr(use, "unread", None)
        if not callable(getter):
            return {}
        try:
            rows = getter() or {}
        except AccountError:
            return {}
        result: dict[str, int] = {}
        for key, value in dict(rows).items():
            try:
                count = int(value)
            except (TypeError, ValueError):
                continue
            if count > 0:
                result[str(key)] = count
        return result

    def _fill_contacts(self, use) -> None:
        current = str(self.contact_box.currentData() or "")
        contacts = []
        getter = getattr(use, "contacts", None)
        if callable(getter):
            try:
                contacts = list(getter() or [])
            except AccountError as exc:
                self._flash(str(exc), error=True)
        unread = self._unread_map(use)
        emails = [record.email for record in contacts]
        # Ưu tiên tài khoản đang có tin nhắn mới; nếu hội thoại đang mở không có tin mới
        # thì mở ngay tài khoản có tin mới đầu tiên để không phải dò từng tài khoản.
        if unread:
            if current not in unread:
                current = sorted(unread, key=lambda e: (-unread.get(e, 0), e))[0]
            if current not in emails:
                contacts.insert(0, SimpleNamespace(email=current, display_name=""))
        elif current not in emails and emails:
            current = emails[0]
        order = {record.email: i for i, record in enumerate(contacts)}
        contacts.sort(key=lambda r: (0 if r.email in unread else 1,
                                     -unread.get(r.email, 0), order.get(r.email, 0)))
        self.contact_box.blockSignals(True)
        self.contact_box.clear()
        self.account_list.blockSignals(True)
        self.account_list.clear()
        for record in contacts:
            label = record.email
            if getattr(record, "display_name", ""):
                label += " — " + record.display_name
            self.contact_box.addItem(label, record.email)
            item = QListWidgetItem(self._list_label(label, unread.get(record.email, 0)))
            item.setData(Qt.UserRole, record.email)
            item.setData(Qt.UserRole + 1, label)
            self.account_list.addItem(item)
        idx = self.contact_box.findData(current)
        if idx >= 0:
            self.contact_box.setCurrentIndex(idx)
        if idx >= 0 and idx < self.account_list.count():
            self.account_list.setCurrentRow(idx)
        self.contact_box.blockSignals(False)
        self.account_list.blockSignals(False)

    @staticmethod
    def _list_label(label: str, count: int) -> str:
        return f"{label}   ● {count} tin nhắn mới" if count > 0 else label

    def _update_list_labels(self, use) -> None:
        unread = self._unread_map(use)
        self.account_list.blockSignals(True)
        for i in range(self.account_list.count()):
            item = self.account_list.item(i)
            email = str(item.data(Qt.UserRole) or "")
            base = str(item.data(Qt.UserRole + 1) or email)
            item.setText(self._list_label(base, unread.get(email, 0)))
        self.account_list.blockSignals(False)

    def _on_account_list_changed(self, current, _previous=None) -> None:
        if not self._is_admin() or current is None:
            return
        email = str(current.data(Qt.UserRole) or "")
        if not email or email == self._target:
            return
        idx = self.contact_box.findData(email)
        if idx >= 0:
            self.contact_box.setCurrentIndex(idx)

    def _render(self, use) -> None:
        rows: list[dict] = []
        getter = getattr(use, "messages", None)
        if callable(getter):
            try:
                rows = list(getter(self._target) or [])
            except AccountError as exc:
                self._flash(str(exc), error=True)
        if not rows:
            self.chat_view.setHtml(
                "<p style='color:#64748b'>Chưa có tin nhắn nào. Hãy gửi tin nhắn đầu tiên.</p>")
            return
        me = self._email()
        admin = self._is_admin()
        parts: list[str] = []
        for row in rows:
            sender = str(row.get("from") or "").strip().lower()
            mine = sender == me
            who = "Bạn" if mine else (ADMIN_EMAIL if admin else "Quản trị viên")
            if not mine:
                who = sender
            text = html.escape(str(row.get("text") or "")).replace("\n", "<br>")
            when = html.escape(_stamp(str(row.get("time") or "")))
            color = "#2563eb" if mine else "#475569"
            align = "right" if mine else "left"
            parts.append(
                f"<div style='margin:6px 0;text-align:{align}'>"
                f"<div style='font-size:11px;color:#64748b'>{html.escape(who)} · {when}</div>"
                f"<div style='display:inline-block;padding:6px 10px;border-radius:8px;"
                f"background:{'#dbeafe' if mine else '#f1f5f9'};color:{color}'>{text}</div></div>")
        self.chat_view.setHtml("".join(parts))
        bar = self.chat_view.verticalScrollBar()
        bar.setValue(bar.maximum())
        if self.isVisible() and self._target:
            marker = getattr(use, "mark_read", None)
            if callable(marker):
                try:
                    marker(self._target)
                except AccountError:
                    pass
                else:
                    self._update_list_labels(use)
                    self.unreadChanged.emit()

    # ------------------------------------------------------------ thao tác
    def _on_contact_changed(self, _index: int) -> None:
        if not self._is_admin():
            return
        self._target = str(self.contact_box.currentData() or "")
        use = self._use_case()
        if use is not None and self._target:
            self._render(use)

    def _on_send(self) -> None:
        use = self._use_case()
        if use is None or self._busy or not self._signed_in():
            return
        text = self.input_edit.text().strip()
        if not text:
            self._flash("Nhập nội dung tin nhắn.", error=True)
            return
        if self._is_admin() and not self._target:
            self._flash("Chọn tài khoản người dùng để nhắn tin.", error=True)
            return

        def fallback() -> None:
            try:
                use.send_message(text, self._target)
            except AccountError as exc:
                self._flash(str(exc), error=True)
                return
            self.input_edit.clear()
            self.banner.setVisible(False)
            self.refresh()

        self._run_background(
            "send",
            lambda: getattr(use, "send_message_async",
                            lambda _t, _e, _l: None)(text, self._target, self._listener),
            fallback,
        )

    def _on_sync(self) -> None:
        use = self._use_case()
        if use is None or self._busy or not self._signed_in():
            return

        def fallback() -> None:
            try:
                synced = use.sync_messages()
            except AccountError as exc:
                self._flash(str(exc), error=True)
                self.refresh()
                return
            if synced:
                self._flash("Đã tải tin nhắn mới từ Firebase.")
            self.refresh()

        self._run_background(
            "sync",
            lambda: getattr(use, "sync_messages_async", lambda _l: None)(self._listener),
            fallback,
        )

    def _auto_sync(self) -> None:
        if not self._signed_in() or self._busy or not self.isVisible():
            return
        use = self._use_case()
        if use is None or not callable(getattr(use, "sync_messages_async", None)):
            return
        if not getattr(getattr(self._ctx, "user_directory", None), "sync_enabled", True):
            return
        self._run_background(
            "sync",
            lambda: use.sync_messages_async(self._listener),
            self._sync_quiet,
        )

    def _sync_quiet(self) -> None:
        try:
            self._use_case().sync_messages()
        except AccountError:
            return
        if self._signed_in():
            self.refresh()

    def _on_job_event(self, event: str, payload: object) -> None:
        if event not in ("done", "error"):
            return
        action = self._action
        self._action = ""
        self._set_busy(False)
        self.btn_sync.setText(_SYNC_TEXT)
        if event == "error":
            if action != "sync":
                self._flash("Không gửi được tin nhắn. Thử lại sau.", error=True)
            self.refresh()
            return
        result = payload if isinstance(payload, dict) else {}
        if not result.get("ok"):
            error = str(result.get("error") or "Thao tác tin nhắn thất bại")
            if action != "sync" or "Không tải" in error:
                self._flash(error, error=True)
            self.refresh()
            return
        if action == "send":
            self.input_edit.clear()
            self.banner.setVisible(False)
            self.notify.emit("Đã gửi tin nhắn", "success")
        elif action == "sync" and result.get("result"):
            self._flash("Đã tải tin nhắn mới từ Firebase.")
        self.refresh()

    def _flash(self, text: str, error: bool = False) -> None:
        self.banner.setText(text)
        self.banner.setVisible(True)
        if error:
            self.notify.emit(text, "danger")
