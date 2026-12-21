"""LoginDialog: đăng nhập / đăng ký bằng tài khoản Firebase.

Mạng có thể chậm nên mọi lời gọi tới Firebase chạy trên QThread; giao diện chỉ
nhận tín hiệu. Dialog không tự biết Firebase là gì — nó nhận AuthService qua
hàm tạo (cổng đăng nhập của tầng domain).
"""
from __future__ import annotations

import math

from PySide6.QtCore import QObject, Qt, QThread, QTimer, Signal
from PySide6.QtGui import QColor, QPainter
from PySide6.QtWidgets import (
    QCheckBox,
    QDialog,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QProgressBar,
    QPushButton,
    QVBoxLayout,
    QWidget,
)

from zalo_analyzer.config.constants import APP_NAME, APP_VERSION

from ...domain.protocols import AuthError
from ..theme.tokens import COLOR, FONT_SIZE

__all__ = ["LoginDialog"]

_REASON_TEXT = {
    "export": "Xuất dữ liệu ra Word / Excel / CSV và đóng gói hồ sơ chỉ dành cho tài khoản được cấp quyền xuất dữ liệu.",
    "report": "Tạo báo cáo (.docx / PDF) chỉ dành cho tài khoản được cấp quyền tạo báo cáo.",
    "analyze": "Phân tích bằng chứng chỉ dành cho tài khoản được cấp quyền phân tích.",
    "edit_cases": "Sửa, đóng hoặc xóa hồ sơ chỉ dành cho tài khoản được cấp quyền.",
    "manage_users": "Quản lý tài khoản chỉ dành cho quản trị viên.",
    "settings": "Quản lý tài khoản đăng nhập của ứng dụng.",
    "startup": "Đăng nhập để mở khóa chức năng theo vai trò được cấp.",
}


class _Worker(QObject):
    """Chạy một lời gọi Firebase trong luồng nền."""

    ok = Signal(object)
    failed = Signal(str)

    def __init__(self, auth, action: str, email: str, password: str) -> None:
        super().__init__()
        self._auth = auth
        self._action = action
        self._email = email
        self._password = password

    def run(self) -> None:
        try:
            if self._action == "register":
                account = self._auth.register(self._email, self._password)
            else:
                account = self._auth.sign_in(self._email, self._password)
        except AuthError as exc:
            self.failed.emit(str(exc))
            return
        except Exception as exc:  # noqa: BLE001 - không để lỗi mạng làm treo dialog
            self.failed.emit(f"Không đăng nhập được: {exc}")
            return
        self.ok.emit(account)


class _Spinner(QWidget):
    """Vòng xoay nhỏ báo đang kết nối máy chủ."""

    def __init__(self, size: int = 44, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._angle = 0
        self.setFixedSize(size, size)
        self._timer = QTimer(self)
        self._timer.timeout.connect(self._tick)
        self.hide()

    def start(self) -> None:
        self.show()
        self._timer.start(70)

    def stop(self) -> None:
        self._timer.stop()
        self.hide()

    def _tick(self) -> None:
        self._angle = (self._angle + 45) % 360
        self.update()

    def paintEvent(self, _event) -> None:  # noqa: N802
        painter = QPainter(self)
        painter.setRenderHint(QPainter.Antialiasing)
        center = self.rect().center()
        radius = min(self.width(), self.height()) // 2 - 6
        from zalo_analyzer.qt.presentation.theme.tokens import color as _color
        base = QColor(_color("accent"))
        for i in range(8):
            angle = math.radians(self._angle + i * 45)
            x = center.x() + radius * math.cos(angle)
            y = center.y() - radius * math.sin(angle)
            dot = QColor(base)
            dot.setAlpha(255 - i * 28)
            painter.setBrush(dot)
            painter.setPen(Qt.NoPen)
            size = 5 if i == 0 else 4
            painter.drawEllipse(int(x) - size, int(y) - size, size * 2, size * 2)


class LoginDialog(QDialog):
    """Hộp thoại đăng nhập; sau khi đăng nhập thành công trả về tài khoản."""

    def __init__(self, auth, reason: str = "export",
                 parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._auth = auth
        self._thread: QThread | None = None
        self._worker: _Worker | None = None
        self.account = None
        self.register_mode = False

        self.setWindowTitle("Đăng nhập Zalo Analyzer")
        self.setMinimumWidth(440)
        self.setObjectName("PageRoot")

        layout = QVBoxLayout(self)
        layout.setContentsMargins(24, 20, 24, 20)
        layout.setSpacing(10)

        brand = QLabel(APP_NAME)
        brand.setObjectName("PageTitle")
        layout.addWidget(brand)
        version = QLabel(f"Phiên bản {APP_VERSION} · Phân tích dữ liệu Zalo")
        version.setObjectName("PageSubtitle")
        layout.addWidget(version)

        self.reason_lbl = QLabel(_REASON_TEXT.get(reason, _REASON_TEXT["export"]))
        self.reason_lbl.setObjectName("InfoBanner")
        self.reason_lbl.setWordWrap(True)
        layout.addWidget(self.reason_lbl)

        self.title_lbl = QLabel("Đăng nhập để tiếp tục")
        self.title_lbl.setObjectName("SectionTitle")
        layout.addWidget(self.title_lbl)

        self.email_lbl = QLabel("Email")
        self.email_lbl.setObjectName("FieldLabel")
        layout.addWidget(self.email_lbl)
        self.email_edit = QLineEdit()
        self.email_edit.setPlaceholderText("ten@vidu.com")
        self.email_edit.setClearButtonEnabled(True)
        layout.addWidget(self.email_edit)

        row = QHBoxLayout()
        self.pass_lbl = QLabel("Mật khẩu")
        self.pass_lbl.setObjectName("FieldLabel")
        row.addWidget(self.pass_lbl)
        row.addStretch(1)
        self.show_chk = QCheckBox("Hiện mật khẩu")
        self.show_chk.toggled.connect(self._toggle_password)
        row.addWidget(self.show_chk)
        layout.addLayout(row)
        self.pass_edit = QLineEdit()
        self.pass_edit.setEchoMode(QLineEdit.EchoMode.Password)
        layout.addWidget(self.pass_edit)

        self.confirm_lbl = QLabel("Nhập lại mật khẩu")
        self.confirm_lbl.setObjectName("FieldLabel")
        self.confirm_edit = QLineEdit()
        self.confirm_edit.setEchoMode(QLineEdit.EchoMode.Password)
        self.confirm_lbl.hide()
        self.confirm_edit.hide()
        layout.addWidget(self.confirm_lbl)
        layout.addWidget(self.confirm_edit)

        self.status_lbl = QLabel("")
        self.status_lbl.setObjectName("DialogStatus")
        self.status_lbl.setWordWrap(True)
        layout.addWidget(self.status_lbl)

        spinner_row = QHBoxLayout()
        spinner_row.addStretch(1)
        self.spinner = _Spinner(48)
        spinner_row.addWidget(self.spinner)
        spinner_row.addStretch(1)
        layout.addLayout(spinner_row)

        self.progress = QProgressBar()
        self.progress.setRange(0, 0)
        self.progress.setTextVisible(False)
        self.progress.setFixedHeight(6)
        self.progress.hide()
        layout.addWidget(self.progress)

        buttons = QHBoxLayout()
        self.btn_switch = QPushButton("Chưa có tài khoản? Đăng ký")
        self.btn_switch.setObjectName("GhostButton")
        self.btn_switch.setFlat(True)
        self.btn_switch.clicked.connect(self._toggle_mode)
        buttons.addWidget(self.btn_switch)
        buttons.addStretch(1)
        self.btn_cancel = QPushButton("Để sau")
        self.btn_cancel.clicked.connect(self.reject)
        self.btn_submit = QPushButton("Đăng nhập")
        self.btn_submit.setObjectName("PrimaryButton")
        self.btn_submit.setDefault(True)
        self.btn_submit.clicked.connect(self._submit)
        buttons.addWidget(self.btn_cancel)
        buttons.addWidget(self.btn_submit)
        layout.addLayout(buttons)

        for widget in (self.email_edit, self.pass_edit, self.confirm_edit):
            widget.returnPressed.connect(self._submit)
        self._update_config_state()
        self.email_edit.setFocus()

    # ------------------------------------------------------------ state
    def _update_config_state(self) -> None:
        configured = True
        try:
            configured = bool(self._auth.is_configured())
        except Exception:  # noqa: BLE001
            configured = False
        if configured:
            return
        self._note(
            "Chưa cấu hình Firebase: " + (self._auth.config_hint()
                                          or "thiếu apiKey")
            + "\nXem file config/firebase_config.example.json để biết cách điền.")
        self.btn_submit.setEnabled(False)

    def _toggle_password(self, shown: bool) -> None:
        mode = QLineEdit.EchoMode.Normal if shown else QLineEdit.EchoMode.Password
        self.pass_edit.setEchoMode(mode)
        self.confirm_edit.setEchoMode(mode)

    def _toggle_mode(self) -> None:
        self.register_mode = not self.register_mode
        if self.register_mode:
            self.title_lbl.setText("Tạo tài khoản mới")
            self.btn_submit.setText("Đăng ký")
            self.btn_switch.setText("Đã có tài khoản? Đăng nhập")
        else:
            self.title_lbl.setText("Đăng nhập để tiếp tục")
            self.btn_submit.setText("Đăng nhập")
            self.btn_switch.setText("Chưa có tài khoản? Đăng ký")
        self.confirm_lbl.setVisible(self.register_mode)
        self.confirm_edit.setVisible(self.register_mode)
        self.status_lbl.setText("")

    # ------------------------------------------------------------ submit
    def _submit(self) -> None:
        if self._busy():
            return
        email = self.email_edit.text().strip()
        password = self.pass_edit.text()
        if not email or "@" not in email:
            self._warn("Nhập email hợp lệ")
            return
        if not password:
            self._warn("Nhập mật khẩu")
            return
        if self.register_mode:
            if len(password) < 6:
                self._warn("Mật khẩu phải có ít nhất 6 ký tự")
                return
            if password != self.confirm_edit.text():
                self._warn("Hai lần nhập mật khẩu không khớp")
                return
        self._set_busy(True)
        self._note("Đang kết nối máy chủ đăng nhập…")

        self._thread = QThread(self)
        self._worker = _Worker(self._auth,
                               "register" if self.register_mode else "sign_in",
                               email, password)
        self._worker.moveToThread(self._thread)
        self._thread.started.connect(self._worker.run)
        self._worker.ok.connect(self._on_ok)
        self._worker.failed.connect(self._on_failed)
        self._thread.start()

    def _set_busy(self, busy: bool) -> None:
        for w in (self.email_edit, self.pass_edit, self.confirm_edit,
                  self.btn_switch, self.show_chk):
            w.setEnabled(not busy)
        self.btn_submit.setEnabled(not busy)
        self.btn_submit.setText("Đang đăng nhập…" if busy else
                                ("Đăng ký" if self.register_mode else "Đăng nhập"))
        self.progress.setVisible(busy)
        if busy:
            self.spinner.start()
        else:
            self.spinner.stop()

    def _stop_thread(self) -> None:
        thread, worker = self._thread, self._worker
        self._thread = None
        self._worker = None
        if thread is None:
            return
        if worker is not None:
            try:
                worker.ok.disconnect()
                worker.failed.disconnect()
            except (RuntimeError, TypeError):
                pass
        thread.quit()
        # Gateway tự hết hạn sau ~20 giây; chờ đủ để không huỷ luồng giữa chừng.
        if not thread.wait(25_000):
            thread.terminate()
            thread.wait(2_000)
        thread.deleteLater()

    def _busy(self) -> bool:
        return self._thread is not None

    def _on_ok(self, account) -> None:
        self.account = account
        self._stop_thread()
        self.accept()

    def _on_failed(self, message: str) -> None:
        self._stop_thread()
        self._set_busy(False)
        self._warn(message)

    def _note(self, message: str, error: bool = False) -> None:
        self.status_lbl.setText(message)
        color = COLOR[self._theme()]["danger" if error else "text_secondary"]
        self.status_lbl.setStyleSheet(
            f"color: {color}; font-size: {FONT_SIZE['sm']}px; background: transparent;")

    def _warn(self, message: str) -> None:
        self._note(message, error=True)

    def _theme(self) -> str:
        parent = self.parent()
        theme = getattr(parent, "theme", "")
        return theme if theme in COLOR else "light"

    # ------------------------------------------------------------ misc
    def reject(self) -> None:
        # Đang kết nối thì không đóng: huỷ luồng giữa chừng sẽ làm treo ứng dụng.
        if self._busy():
            self.status_lbl.setText("Đang kết nối máy chủ… vui lòng chờ trong giây lát.")
            return
        self._stop_thread()
        super().reject()

    def closeEvent(self, event) -> None:
        if self._busy():
            event.ignore()
            self.status_lbl.setText("Đang kết nối máy chủ… vui lòng chờ trong giây lát.")
            return
        self._stop_thread()
        super().closeEvent(event)
