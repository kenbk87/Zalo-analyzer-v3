"""PasswordDialog: nhập và kiểm tra mật khẩu giải mã ảnh sao lưu.

Việc kiểm tra chạy trên luồng nền để giao diện không bị đóng băng trước khi
hộp thoại hiện ra. Mật khẩu chỉ nằm trong bộ nhớ của tiến trình: không ghi
log, audit, case DB hay thông điệp lỗi.
"""
from __future__ import annotations

from threading import Thread
from typing import Callable

from PySide6.QtCore import QObject, Qt, QTimer, Signal
from PySide6.QtWidgets import (QDialog, QHBoxLayout, QLabel, QLineEdit,
                               QPushButton, QVBoxLayout,
                               QWidget)

from ..theme.tokens import COLOR, FONT_SIZE
from .password_recovery import PasswordRecoveryDialog

__all__ = ["PasswordDialog"]


class _CheckSignals(QObject):
    """Tín hiệu từ luồng kiểm tra mật khẩu về giao diện."""

    finished = Signal(bool, bool)  # (đúng, có lỗi khi kiểm tra)


class PasswordDialog(QDialog):
    """Nhập mật khẩu, kiểm tra ngay và chỉ đóng khi mật khẩu đúng."""

    def __init__(self, source: str, kind: str, checker: Callable[[str], bool],
                 parent: QWidget | None = None, finder: Callable | None = None) -> None:
        super().__init__(parent)
        self._checker = checker
        self._finder = finder
        self._kind = kind or "sao lưu"
        self._thread: Thread | None = None
        self._pending = ""
        self.password = ""

        self.setWindowTitle("Mật khẩu giải mã")
        self.setMinimumWidth(460)
        self.setObjectName("PageRoot")

        layout = QVBoxLayout(self)
        layout.setContentsMargins(24, 20, 24, 20)
        layout.setSpacing(10)

        title = QLabel("Giải mã ảnh sao lưu")
        title.setObjectName("PageTitle")
        layout.addWidget(title)

        self.note_lbl = QLabel(
            f"Ảnh {self._kind} đã được mã hóa. Nhập mật khẩu đã đặt khi tạo bản sao lưu.")
        self.note_lbl.setObjectName("PageSubtitle")
        self.note_lbl.setWordWrap(True)
        layout.addWidget(self.note_lbl)

        src_lbl = QLabel(str(source))
        src_lbl.setObjectName("CardCaption")
        src_lbl.setWordWrap(True)
        src_lbl.setTextInteractionFlags(Qt.TextSelectableByMouse)
        layout.addWidget(src_lbl)

        self.edit = QLineEdit()
        self.edit.setEchoMode(QLineEdit.Password)
        self.edit.setPlaceholderText("Mật khẩu giải mã…")
        self.edit.returnPressed.connect(self._submit)
        self.edit.textEdited.connect(self._on_text_edited)
        layout.addWidget(self.edit)

        self.status_lbl = QLabel("Nhập mật khẩu để tiếp tục.")
        self.status_lbl.setObjectName("DialogStatus")
        self.status_lbl.setWordWrap(True)
        layout.addWidget(self.status_lbl)

        buttons = QHBoxLayout()
        buttons.addStretch(1)
        self.btn_search = QPushButton("Dò mật khẩu…")
        self.btn_search.setToolTip("Thử mật khẩu phổ biến, từ điển, PIN hoặc mẫu ứng viên")
        self.btn_search.clicked.connect(self._open_search)
        self.btn_search.setVisible(finder is not None)
        buttons.addWidget(self.btn_search)
        self.btn_cancel = QPushButton("Hủy")
        self.btn_cancel.clicked.connect(self.reject)
        buttons.addWidget(self.btn_cancel)
        self.btn_submit = QPushButton("Kiểm tra và tiếp tục")
        self.btn_submit.setObjectName("PrimaryButton")
        self.btn_submit.clicked.connect(self._submit)
        buttons.addWidget(self.btn_submit)
        layout.addLayout(buttons)

        self._signals = _CheckSignals(self)
        self._signals.finished.connect(self._on_checked)
        self._note("Nhập mật khẩu để tiếp tục.")

    # ------------------------------------------------------------- public
    @property
    def busy(self) -> bool:
        return self._thread is not None

    # ---------------------------------------------------------- internals
    def _open_search(self) -> None:
        if self.busy or self._finder is None:
            return
        dialog = PasswordRecoveryDialog(self._finder, self)
        if dialog.exec() == QDialog.Accepted and dialog.password:
            self.edit.setText(dialog.password)
            self.edit.setFocus()
            self._note("Đã nạp mật khẩu tìm được. Bấm Kiểm tra và tiếp tục.")

    def _submit(self) -> None:
        if self.busy:
            return
        password = self.edit.text()
        if not password:
            self._note("Vui lòng nhập mật khẩu giải mã.", error=True)
            self.edit.setFocus()
            return
        self._pending = password
        self._set_busy(True)
        self._note("Đang kiểm tra mật khẩu…")
        thread = Thread(target=self._run_check, args=(password,),
                        daemon=True, name="backup-password-check")
        self._thread = thread
        thread.start()

    def _run_check(self, password: str) -> None:
        try:
            ok = bool(self._checker(password))
        except Exception:  # noqa: BLE001 - mật khẩu sai/không đọc được ảnh
            self._signals.finished.emit(False, True)
            return
        self._signals.finished.emit(ok, False)

    def _on_checked(self, ok: bool, failed: bool) -> None:
        self._thread = None
        self._set_busy(False)
        if failed:
            self._pending = ""
            self._note("Không kiểm tra được mật khẩu hoặc ảnh sao lưu bị hỏng. "
                       "Hãy thử lại với mật khẩu khác.", error=True)
            self.edit.selectAll()
            self.edit.setFocus()
            return
        if not ok:
            self._pending = ""
            self._note("Mật khẩu không đúng. Vui lòng nhập lại.", error=True)
            self.edit.selectAll()
            self.edit.setFocus()
            return
        self.password = self._pending
        self._pending = ""
        self._note(f"Mật khẩu đúng. Đang mở ảnh {self._kind}…")
        self.btn_submit.setEnabled(False)
        self.btn_cancel.setEnabled(False)
        QTimer.singleShot(350, self.accept)

    def _set_busy(self, busy: bool) -> None:
        self.edit.setEnabled(not busy)
        self.btn_submit.setEnabled(not busy)
        self.btn_cancel.setEnabled(not busy)

    def _on_text_edited(self, _text: str) -> None:
        if not self.busy:
            self._note("Nhập mật khẩu để tiếp tục.")

    def _note(self, message: str, error: bool = False) -> None:
        self.status_lbl.setText(message)
        color = COLOR[self._theme()]["danger" if error else "text_secondary"]
        self.status_lbl.setStyleSheet(
            f"color: {color}; font-size: {FONT_SIZE['sm']}px; background: transparent;")

    def _theme(self) -> str:
        parent = self.parent()
        theme = getattr(parent, "theme", "")
        return theme if theme in COLOR else "light"

    # --------------------------------------------------------------- close
    def reject(self) -> None:
        if self.busy:
            self._note("Đang kiểm tra mật khẩu… vui lòng chờ trong giây lát.")
            return
        super().reject()

    def closeEvent(self, event) -> None:
        if self.busy:
            event.ignore()
            self._note("Đang kiểm tra mật khẩu… vui lòng chờ trong giây lát.")
            return
        super().closeEvent(event)
