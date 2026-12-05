"""Biểu đồ vẽ tay (không cần QtCharts): DonutChart, BarChart, ActivityChart."""
from __future__ import annotations

from dataclasses import dataclass
from typing import Iterable, Sequence

from PySide6.QtCore import QRectF, Qt
from PySide6.QtGui import QColor, QFont, QPainter, QPen
from PySide6.QtWidgets import (QFrame, QLabel, QSizePolicy, QVBoxLayout,
                               QWidget)

from ..theme.tokens import FONT_FAMILY, FONT_SIZE, color



# --------------------------------------------------------------------------- #
# Charts: DonutChart, BarChart, ActivityChart
# --------------------------------------------------------------------------- #
@dataclass(frozen=True)
class _Slice:
    label: str
    value: float
    color_key: str  # key trong COLOR


class DonutChart(QWidget):
    """Donut chart đơn giản — vẽ cung tròn, có chú thích ở giữa."""

    def __init__(self, slices: Iterable[_Slice] | None = None,
                 center_label: str = "", parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._slices: list[_Slice] = list(slices or [])
        self._center = center_label
        self.setMinimumHeight(180)
        self.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Expanding)

    def set_slices(self, slices: Iterable[_Slice]) -> None:
        self._slices = list(slices)
        self.update()

    def set_center(self, text: str) -> None:
        self._center = text
        self.update()

    def paintEvent(self, _event) -> None:
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        w, h = self.width(), self.height()
        side = min(w, h)
        rect = QRectF((w - side) / 2 + 8, (h - side) / 2 + 8,
                      side - 16, side - 16)
        total = sum(s.value for s in self._slices) or 1.0
        if not self._slices:
            p.setPen(QPen(QColor(color("border")), 1))
            p.setBrush(QColor(color("bg_input")))
            p.drawEllipse(rect)
            self._draw_center(p, rect, "—")
            p.end()
            return
        start = -90 * 16
        for s in self._slices:
            span = int(360 * 16 * s.value / total)
            p.setPen(Qt.NoPen)
            p.setBrush(QColor(color(s.color_key)))
            p.drawPie(rect, start, span)
            start += span
        # vòng trong trắng (donut)
        inner = QRectF(rect.x() + rect.width() * 0.22,
                       rect.y() + rect.height() * 0.22,
                       rect.width() * 0.56, rect.height() * 0.56)
        p.setBrush(QColor(color("bg_elevated")))
        p.drawEllipse(inner)
        self._draw_center(p, rect, self._center)
        p.end()

    def _draw_center(self, p: QPainter, rect: QRectF, text: str) -> None:
        if not text:
            return
        p.setPen(QColor(color("text")))
        font = QFont(FONT_FAMILY, FONT_SIZE["xl"], QFont.Bold)
        p.setFont(font)
        p.drawText(rect, Qt.AlignCenter, text)


class BarChart(QWidget):
    """Bar chart đơn giản theo tháng/ngày."""

    def __init__(self, labels: Sequence[str] | None = None,
                 values: Sequence[int] | None = None,
                 parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._labels = list(labels or [])
        self._values = list(values or [])
        self._show_values = True
        self.setMinimumHeight(180)
        self.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Expanding)

    def set_data(self, labels: Sequence[str], values: Sequence[int]) -> None:
        self._labels = list(labels)
        self._values = list(values)
        self.update()

    def paintEvent(self, _event) -> None:
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        w, h = self.width(), self.height()
        pad_l, pad_r, pad_t, pad_b = 40, 12, 16, 28
        plot = QRectF(pad_l, pad_t, w - pad_l - pad_r, h - pad_t - pad_b)
        p.fillRect(self.rect(), QColor(color("bg_elevated")))
        # baseline
        p.setPen(QPen(QColor(color("border")), 1))
        p.drawLine(int(plot.left()), int(plot.bottom()),
                   int(plot.right()), int(plot.bottom()))
        if not self._values or not any(self._values):
            p.setPen(QColor(color("text_muted")))
            p.setFont(QFont(FONT_FAMILY, FONT_SIZE["sm"]))
            p.drawText(plot, Qt.AlignCenter, "Chưa có dữ liệu trong 7 ngày gần nhất")
            p.end()
            return
        vmax = max(self._values) or 1
        n = len(self._values)
        bar_w = plot.width() / max(1, n) * 0.7
        gap = plot.width() / max(1, n) * 0.3
        p.setPen(Qt.NoPen)
        p.setBrush(QColor(color("accent")))
        font = QFont(FONT_FAMILY, FONT_SIZE["xs"])
        p.setFont(font)
        p.setPen(QColor(color("text_muted")))
        p.drawLine(int(plot.left()), int(plot.top()),
                   int(plot.left()), int(plot.bottom()))
        for i, v in enumerate(self._values):
            x = plot.left() + i * (bar_w + gap) + gap / 2
            bh = (v / vmax) * plot.height() if vmax else 0
            y = plot.bottom() - bh
            p.fillRect(QRectF(x, y, bar_w, bh), QColor(color("accent")))
            label = self._labels[i] if i < len(self._labels) else ""
            if label:
                p.drawText(QRectF(x - 4, plot.bottom() + 4, bar_w + 8, 20),
                           Qt.AlignCenter, str(label))
            if self._show_values and v:
                p.drawText(QRectF(x - 8, y - 18, bar_w + 16, 16),
                           Qt.AlignCenter, str(v))
        p.end()


class ActivityChart(QWidget):
    """Biểu đồ cột đơn giản cho dashboard (dùng BarChart)."""

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._chart = BarChart(parent=self)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.addWidget(self._chart)

    def set_data(self, labels: Sequence[str], values: Sequence[int]) -> None:
        self._chart.set_data(labels, values)
