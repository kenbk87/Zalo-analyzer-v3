"""Inputs: SearchInput, Switch, TagChip."""
from __future__ import annotations

from PySide6.QtCore import QSize, Qt, Signal
from PySide6.QtGui import QFont
from PySide6.QtWidgets import QCheckBox, QHBoxLayout, QLabel, QLineEdit, QPushButton, QWidget

from ..theme.tokens import COLOR, FONT_FAMILY, FONT_SIZE, current_theme


def _c(key: str) -> str:
    return COLOR[current_theme()][key]


class SearchInput(QLineEdit):
    """Ô tìm kiếm có placeholder và icon kính lúp."""

    textChangedDebounced = Signal(str)

    def __init__(self, placeholder: str = "Tìm kiếm...",
                 debounce_ms: int = 250,
                 parent: QWidget | None = None) -> None:
        super().__init__(parent)
        from ..theme.icons import make_pixmap
        self._timer = None
        self._debounce = debounce_ms
        self.setPlaceholderText(placeholder)
        self.setClearButtonEnabled(True)
        # prefix icon
        from PySide6.QtGui import QIcon
        pm = make_pixmap("\u2315", size=14)
        self.addAction(QIcon(pm), QLineEdit.LeadingPosition)
        self.setMinimumHeight(32)
        self.textChanged.connect(self._on_text_changed)

    def _on_text_changed(self, text: str) -> None:
        # Phát tín hiệu sau `debounce_ms` để UI không bị spam truy vấn.
        from PySide6.QtCore import QTimer
        if self._timer is not None:
            self._timer.stop()
        else:
            self._timer = QTimer(self)
            self._timer.setSingleShot(True)
            self._timer.timeout.connect(
                lambda: self.textChangedDebounced.emit(self.text()))
        self._timer.start(self._debounce)


class Switch(QCheckBox):
    """Ô bật/tắt giống switch — chỉ là QCheckBox có style riêng.

    (QSS không hỗ trợ custom widget đầy đủ, dùng QCheckBox với indicator đã
    qua style. Khi cần slider, đổi sang QSlider + paint riêng — chưa cần.)
    """

    def __init__(self, text: str = "", parent: QWidget | None = None) -> None:
        super().__init__(text, parent)
        self.setCursor(Qt.PointingHandCursor)


class TagChip(QLabel):
    """Nhãn trạng thái nhỏ (badge): thành công, cảnh báo, nguy hiểm, mặc định."""

    def __init__(self, text: str = "", kind: str = "default",
                 parent: QWidget | None = None) -> None:
        super().__init__(text, parent)
        self.setAlignment(Qt.AlignCenter)
        font = QFont(FONT_FAMILY, FONT_SIZE["xs"])
        font.setBold(True)
        self.setFont(font)
        kind_map = {
            "default": "StatusBadge",
            "success": "StatusSuccess",
            "warning": "StatusWarning",
            "danger":  "StatusDanger",
            "muted":   "StatusMuted",
        }
        self.setObjectName(kind_map.get(kind, "StatusBadge"))
        self.setMinimumHeight(18)
        self.setMaximumHeight(22)
        padding = 8
        margin = 2
        self.setContentsMargins(margin + padding, 0, margin + padding, 0)
