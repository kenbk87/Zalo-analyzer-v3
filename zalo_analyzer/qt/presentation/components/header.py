"""Header: breadcrumb, tìm kiếm, thông báo, chuyển theme, nút tạo mới."""
from __future__ import annotations

from PySide6.QtCore import QSize, Qt, Signal
from PySide6.QtWidgets import (QFrame, QHBoxLayout, QLabel, QPushButton,
                                QVBoxLayout, QWidget)

from ..theme.icons import make_icon
from ..theme.tokens import COLOR, current_theme
from .inputs import SearchInput


def _c(key: str) -> str:
    return COLOR[current_theme()][key]


class AppHeader(QFrame):
    """Header trên cùng: breadcrumb, tìm kiếm, thông báo, theme, action."""

    searchChanged = Signal(str)
    themeToggleRequested = Signal()
    notificationsRequested = Signal()
    createRequested = Signal()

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
        self.subtitle_lbl = QLabel(subtitle)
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

    def clear_search(self) -> None:
        self.search.clear()
