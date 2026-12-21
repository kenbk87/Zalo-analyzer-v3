"""Header: breadcrumb, tìm kiếm, thông báo, chuyển theme, nút tạo mới."""
from __future__ import annotations

from PySide6.QtCore import QSize, Qt, Signal
from PySide6.QtWidgets import (
    QFrame,
    QHBoxLayout,
    QLabel,
    QPushButton,
    QSizePolicy,
    QVBoxLayout,
    QWidget,
)

from ..theme.icons import make_icon
from .inputs import SearchInput


class _ElidedLabel(QLabel):
    """Nhãn một dòng tự cắt bằng "…" khi thiếu chỗ, để header không bị đẩy rộng."""

    def __init__(self, text: str = "", parent: QWidget | None = None) -> None:
        super().__init__("", parent)
        self._full = text
        self.setMinimumWidth(0)
        self.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Preferred)
        self.setText(text)

    def setText(self, text: str) -> None:  # noqa: N802 - API Qt
        self._full = text
        self.setToolTip(text)
        self._apply_elide()

    def resizeEvent(self, event) -> None:  # noqa: N802 - API Qt
        super().resizeEvent(event)
        self._apply_elide()

    def _apply_elide(self) -> None:
        width = max(0, self.width())
        super().setText(self.fontMetrics().elidedText(self._full, Qt.ElideRight, width))


class AppHeader(QFrame):
    """Header trên cùng: breadcrumb, tìm kiếm, thông báo, theme, action."""

    searchChanged = Signal(str)
    themeToggleRequested = Signal()
    notificationsRequested = Signal()
    createRequested = Signal()
    accountRequested = Signal()

    def __init__(self, title: str = "Dashboard",
                 subtitle: str = "",
                 parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setObjectName("AppHeader")
        self.setFixedHeight(56)
        layout = QHBoxLayout(self)
        layout.setContentsMargins(16, 8, 16, 8)
        layout.setSpacing(12)

        title_box = QVBoxLayout()
        title_box.setSpacing(0)
        self.title_lbl = QLabel(title)
        self.title_lbl.setObjectName("AppTitle")
        self.subtitle_lbl = _ElidedLabel(subtitle)
        self.subtitle_lbl.setObjectName("AppBreadcrumb")
        title_box.addWidget(self.title_lbl)
        title_box.addWidget(self.subtitle_lbl)
        layout.addLayout(title_box)
        layout.addStretch(1)

        self.search = SearchInput(placeholder="Tìm hồ sơ, liên hệ, ID…  (Ctrl+K)")
        self.search.setMaximumWidth(380)
        self.search.textChangedDebounced.connect(self.searchChanged.emit)
        layout.addWidget(self.search)

        self.bell_btn = QPushButton()
        self.bell_btn.setObjectName("HeaderButton")
        self.bell_btn.setIcon(make_icon("bell"))
        self.bell_btn.setIconSize(QSize(16, 16))
        self.bell_btn.setFixedSize(36, 36)
        self.bell_btn.setToolTip("Thông báo")
        self.bell_btn.clicked.connect(self.notificationsRequested.emit)
        layout.addWidget(self.bell_btn)

        self.theme_btn = QPushButton()
        self.theme_btn.setObjectName("HeaderButton")
        self.theme_btn.setIcon(make_icon("moon"))
        self.theme_btn.setIconSize(QSize(16, 16))
        self.theme_btn.setFixedSize(36, 36)
        self.theme_btn.setToolTip("Chuyển sáng / tối")
        self.theme_btn.clicked.connect(self.themeToggleRequested.emit)
        layout.addWidget(self.theme_btn)

        # Tài khoản: hiện email rút gọn khi đã đăng nhập, "Đăng nhập" khi chưa.
        # Bấm vào mở hộp thoại đăng nhập hoặc menu tài khoản.
        self.account_btn = QPushButton("Đăng nhập")
        self.account_btn.setObjectName("GhostButton")
        self.account_btn.setCursor(Qt.PointingHandCursor)
        self.account_btn.setMinimumWidth(104)
        self.account_btn.setToolTip("Đăng nhập để xuất dữ liệu Word / Excel")
        self.account_btn.clicked.connect(self.accountRequested.emit)
        layout.addWidget(self.account_btn)

        self.create_btn = QPushButton("Tạo hồ sơ")
        self.create_btn.setObjectName("PrimaryButton")
        self.create_btn.setIcon(make_icon("plus"))
        self.create_btn.setIconSize(QSize(16, 16))
        self.create_btn.clicked.connect(self.createRequested.emit)
        layout.addWidget(self.create_btn)

    def set_title(self, title: str, subtitle: str = "") -> None:
        self.title_lbl.setText(title)
        self.subtitle_lbl.setText(subtitle)

    def set_theme_icon(self, dark: bool) -> None:
        self.theme_btn.setIcon(make_icon("sun" if dark else "moon"))

    def set_account(self, email: str = "", signed_in: bool = False,
                    role_label: str = "") -> None:
        """Cập nhật nút tài khoản sau khi đăng nhập / đăng xuất."""
        if signed_in and email:
            local = email.split("@", 1)[0]
            text = local if len(local) <= 18 else local[:17] + "…"
            self.account_btn.setText(text)
            role_line = f"\nVai trò: {role_label}" if role_label else ""
            self.account_btn.setToolTip(
                f"Đang đăng nhập: {email}{role_line}\nBấm để đăng xuất hoặc mở Cài đặt")
        else:
            self.account_btn.setText("Đăng nhập")
            self.account_btn.setToolTip(
                "Đăng nhập để xuất dữ liệu Word / Excel")
        self.account_btn.setIcon(make_icon("user"))
        self.account_btn.setIconSize(QSize(16, 16))

    def clear_search(self) -> None:
        self.search.clear()
