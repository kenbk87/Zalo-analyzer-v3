"""Toast: thông báo nổi phía trên cửa sổ chính, tự ẩn sau vài giây."""
from __future__ import annotations

from PySide6.QtCore import (QEasingCurve, QPoint, QPropertyAnimation, QTimer,
                            Qt, Signal)
from PySide6.QtGui import QFont, QGuiApplication
from PySide6.QtWidgets import QFrame, QHBoxLayout, QLabel, QWidget

from ..theme.tokens import FONT_FAMILY, FONT_SIZE


class Toast(QFrame):
    """Một toast thông báo nhỏ, nổi trên cửa sổ chính nhưng KHÔNG chặn chuột."""

    closed = Signal()

    WIDTH = 360

    def __init__(self, text: str, kind: str = "info",
                 duration_ms: int = 3500, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setObjectName({"info": "Toast",
                            "success": "ToastSuccess",
                            "warning": "ToastWarning",
                            "danger": "ToastDanger"}.get(kind, "Toast"))
        label = QLabel(text)
        label.setWordWrap(True)
        label.setFont(QFont(FONT_FAMILY, FONT_SIZE["sm"]))
        label.setAttribute(Qt.WA_TransparentForMouseEvents, True)
        self.label = label
        layout = QHBoxLayout(self)
        layout.setContentsMargins(14, 10, 14, 10)
        layout.addWidget(label)
        self.setFixedWidth(self.WIDTH)
        self.setMaximumHeight(160)
        # cửa sổ con nổi, không nhận chuột: click xuyên thẳng xuống giao diện
        self.setWindowFlags(Qt.ToolTip | Qt.WindowTransparentForInput
                            | Qt.NoDropShadowWindowHint | Qt.FramelessWindowHint)
        self.setAttribute(Qt.WA_ShowWithoutActivating, True)
        self.setAttribute(Qt.WA_TransparentForMouseEvents, True)
        self._timer = QTimer(self)
        self._timer.setSingleShot(True)
        self._timer.timeout.connect(self.fade_out)
        self._duration_ms = max(1200, int(duration_ms))
        self._anim: QPropertyAnimation | None = None

    # ------------------------------------------------------------------ api
    def show_at(self, pos: QPoint) -> None:
        self.adjustSize()
        self.move(pos)
        self.show()
        self.raise_()
        self._timer.start(self._duration_ms)

    def fade_out(self) -> None:
        self._timer.stop()
        self._anim = QPropertyAnimation(self, b"windowOpacity", self)
        self._anim.setDuration(220)
        self._anim.setStartValue(float(self.windowOpacity()))
        self._anim.setEndValue(0.0)
        self._anim.setEasingCurve(QEasingCurve.OutCubic)
        self._anim.finished.connect(self._on_finished)
        self._anim.start()

    def _on_finished(self) -> None:
        self.hide()
        self.closed.emit()


class ToastHost(QWidget):
    """Bảng điều phối toast: chỉ giữ danh sách, không phủ lên cửa sổ.

    Toast là cửa sổ con độc lập (không nhận chuột), nên chủ thể này được tắt
    chuột hoàn toàn để không bao giờ chặn thao tác của người dùng.
    """

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setAttribute(Qt.WA_TransparentForMouseEvents, True)
        self.setFocusPolicy(Qt.NoFocus)
        self.hide()
        self._toasts: list[Toast] = []

    # ------------------------------------------------------------------ api
    def notify(self, text: str, kind: str = "info") -> None:
        owner = self.parentWidget() or self
        t = Toast(str(text), kind=kind, parent=owner)
        t.closed.connect(lambda t=t: self._remove(t))
        self._toasts.append(t)
        t.show_at(self._next_pos(t))

    def clear(self) -> None:
        for t in list(self._toasts):
            self._remove(t)

    def reflow(self) -> None:
        """Xếp lại các toast đang hiện (gọi khi cửa sổ đổi kích thước)."""
        for t in list(self._toasts):
            if t.isVisible():
                t.show_at(self._next_pos(t))

    # ------------------------------------------------------------- internal
    def _remove(self, t: Toast) -> None:
        if t in self._toasts:
            self._toasts.remove(t)
        t.hide()
        t.deleteLater()

    def _anchor(self) -> QPoint:
        owner = self.parentWidget()
        if owner is None:
            return QPoint(0, 0)
        return owner.mapToGlobal(QPoint(0, 0))

    def _next_pos(self, t: Toast) -> QPoint:
        """Mé phải, ngay dưới header — xếp chồng từ trên xuống."""
        owner = self.parentWidget()
        screen = QGuiApplication.primaryScreen()
        if owner is not None:
            screen = owner.screen() or screen
        margin = 20
        y = self._anchor().y() + 72
        for existing in self._toasts:
            if existing is t:
                break
            if existing.isVisible():
                y += existing.height() + 8
        base_x = self._anchor().x()
        width = owner.width() if owner is not None else 1000
        x = base_x + max(0, width - Toast.WIDTH - margin)
        if screen is not None:
            geo = screen.availableGeometry()
            x = min(max(geo.left() + margin, x),
                    geo.right() - Toast.WIDTH - margin)
            y = min(y, geo.bottom() - 120)
        return QPoint(int(x), int(y))
