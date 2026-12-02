"""Toast: thông báo nổi phía trên cửa sổ chính, tự ẩn sau vài giây."""
from __future__ import annotations

from PySide6.QtCore import (QEasingCurve, QPropertyAnimation, QTimer, Qt,
                            Signal)
from PySide6.QtGui import QFont
from PySide6.QtWidgets import QFrame, QHBoxLayout, QLabel, QWidget

from ..theme.tokens import COLOR, FONT_FAMILY, FONT_SIZE, current_theme


def _c(key: str) -> str:
    return COLOR[current_theme()][key]


class Toast(QFrame):
    """Một toast thông báo nhỏ, xếp chồng trên cửa sổ chính."""

    closed = Signal()

    def __init__(self, text: str, kind: str = "info",
                 duration_ms: int = 3500, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setObjectName({"info": "Toast",
                            "success": "ToastSuccess",
                            "warning": "ToastWarning",
                            "danger": "ToastDanger"}.get(kind, "Toast"))
        layout = QHBoxLayout(self)
        layout.setContentsMargins(14, 10, 14, 10)
        label = QLabel(text)
        label.setWordWrap(True)
        font = QFont(FONT_FAMILY, FONT_SIZE["sm"])
        label.setFont(font)
        layout.addWidget(label)
        self.setMaximumWidth(420)
        self.setWindowFlags(Qt.ToolTip)
        self._timer = QTimer(self)
        self._timer.setSingleShot(True)
        self._timer.timeout.connect(self.fade_out)
        self._anim = None

    def show_at(self, pos) -> None:
        self.move(pos)
        self.show()
        self._timer.start(3500)

    def fade_out(self) -> None:
        self._anim = QPropertyAnimation(self, b"windowOpacity")
        self._anim.setDuration(220)
        self._anim.setStartValue(1.0)
        self._anim.setEndValue(0.0)
        self._anim.setEasingCurve(QEasingCurve.OutCubic)
        self._anim.finished.connect(self._on_finished)
        self._anim.start()

    def _on_finished(self) -> None:
        self.hide()
        self.closed.emit()


class ToastHost(QWidget):
    """Widget chứa và xếp chồng các toast — đặt vào MainWindow."""

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setAttribute(Qt.WA_TransparentForMouseEvents, False)
        self.setWindowFlags(Qt.SubWindow)
        self._toasts: list[Toast] = []

    def notify(self, text: str, kind: str = "info") -> None:
        t = Toast(text, kind=kind, parent=self)
        t.closed.connect(lambda t=t: self._remove(t))
        self._toasts.append(t)
        self._layout_toasts()
        t.show_at(self._next_pos(t))

    def _remove(self, t: Toast) -> None:
        if t in self._toasts:
            self._toasts.remove(t)
            t.deleteLater()
            self._layout_toasts()

    def _layout_toasts(self) -> None:
        if self.parent() is None:
            return
        pr = self.parent().rect()
        self.setGeometry(pr)
        y = 16
        for t in self._toasts:
            t.adjustSize()
            t.move(16, y)
            y += t.height() + 8

    def _next_pos(self, t: Toast) -> "QPoint":
        from PySide6.QtCore import QPoint
        y = 16
        for existing in self._toasts:
            if existing is t:
                break
            y += existing.height() + 8
        return QPoint(16, y)
