"""Cards: StatCard (kèm Sparkline), Panel và InfoBanner.

Tất cả dựng trên QFrame / QLabel với QSS từ theme, không phụ thuộc QtCharts.
Biểu đồ nằm riêng ở charts.py để file này chỉ còn các khối nội dung.
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Iterable, Sequence

from PySide6.QtCore import QPointF, QRectF, Qt
from PySide6.QtGui import QBrush, QColor, QFont, QPainter, QPen, QPolygonF
from PySide6.QtWidgets import (QFrame, QHBoxLayout, QLabel, QSizePolicy,
                                QStackedLayout, QVBoxLayout, QWidget)

from ..theme.tokens import FONT_FAMILY, FONT_SIZE, color



# --------------------------------------------------------------------------- #
# StatCard: thẻ số liệu trên dashboard, có sparkline.
# --------------------------------------------------------------------------- #
class StatCard(QFrame):
    """Thẻ hiển thị một chỉ số: tiêu đề, giá trị, chú thích, sparkline."""

    def __init__(self, title: str, value: str = "—",
                 caption: str = "", sparkline: Sequence[int] | None = None,
                 parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setObjectName("CardHover")
        self.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)
        self.setMinimumHeight(108)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(16, 14, 16, 14)
        layout.setSpacing(4)
        self.title_lbl = QLabel(title)
        self.title_lbl.setObjectName("CardTitle")
        self.value_lbl = QLabel(value)
        self.value_lbl.setObjectName("CardValue")
        self.caption_lbl = QLabel(caption)
        self.caption_lbl.setObjectName("CardCaption")
        layout.addWidget(self.title_lbl)
        layout.addWidget(self.value_lbl)
        layout.addWidget(self.caption_lbl)
        if sparkline:
            self.spark = Sparkline(list(sparkline))
            layout.addWidget(self.spark)
        else:
            self.spark = None

    def set_value(self, value: str, caption: str = "") -> None:
        self.value_lbl.setText(value)
        if caption:
            self.caption_lbl.setText(caption)

    def set_sparkline(self, values: Sequence[int]) -> None:
        if not self.spark:
            self.spark = Sparkline(list(values))
            self.layout().addWidget(self.spark)
        else:
            self.spark.set_values(list(values))


class Sparkline(QWidget):
    """Vẽ sparkline đơn giản bằng QPainter."""

    def __init__(self, values: Sequence[int] | None = None,
                 parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._values = list(values or [])
        self.setMinimumHeight(36)
        self.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)

    def set_values(self, values: Sequence[int]) -> None:
        self._values = list(values)
        self.update()

    def sizeHint(self):
        from PySide6.QtCore import QSize
        return QSize(120, 36)

    def paintEvent(self, _event) -> None:
        if not self._values:
            return
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        w, h = self.width(), self.height()
        pad = 4
        vmax = max(self._values) or 1
        vmin = min(self._values)
        rng = max(1, vmax - vmin)
        n = len(self._values)
        step = (w - 2 * pad) / max(1, n - 1)
        points = []
        for i, v in enumerate(self._values):
            x = pad + i * step
            y = pad + (h - 2 * pad) * (1 - (v - vmin) / rng)
            points.append(QPointF(x, y))
        # area
        area = QPolygonF(points + [QPointF(w - pad, h - pad), QPointF(pad, h - pad)])
        p.setPen(Qt.NoPen)
        p.setBrush(QColor(color("accent")).darker(130))
        p.drawPolygon(area)
        # line
        pen = QPen(QColor(color("accent")))
        pen.setWidth(2)
        p.setPen(pen)
        for a, b in zip(points, points[1:]):
            p.drawLine(a, b)
        p.end()


# --------------------------------------------------------------------------- #
# Panel: khung chứa nội dung có tiêu đề
# --------------------------------------------------------------------------- #
class Panel(QFrame):
    """Panel có tiêu đề phía trên, dùng cho dashboard và trang."""

    def __init__(self, title: str = "", parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setObjectName("Panel")
        layout = QVBoxLayout(self)
        layout.setContentsMargins(16, 14, 16, 14)
        layout.setSpacing(10)
        self.title_lbl = QLabel(title)
        self.title_lbl.setObjectName("PanelTitle")
        if title:
            layout.addWidget(self.title_lbl)
        self.body_layout = QVBoxLayout()
        self.body_layout.setSpacing(8)
        layout.addLayout(self.body_layout)

    def add(self, widget: QWidget) -> None:
        self.body_layout.addWidget(widget)

    def addLayout(self, layout) -> None:
        self.body_layout.addLayout(layout)

    def set_title(self, title: str) -> None:
        self.title_lbl.setText(title)


# --------------------------------------------------------------------------- #
# InfoBanner: thông báo nhẹ phía trên trang
# --------------------------------------------------------------------------- #
class InfoBanner(QLabel):
    def __init__(self, text: str = "", parent: QWidget | None = None) -> None:
        super().__init__(text, parent)
        self.setObjectName("InfoBanner")
        self.setWordWrap(True)
        self.setVisible(bool(text))
