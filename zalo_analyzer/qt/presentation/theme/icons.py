"""IconPainter: tạo QIcon từ glyph/unicode + màu.

Vì sao tự vẽ: tránh phụ thuộc gói icon bên ngoài (qtawesome, qtsvg...).
Glyph đơn giản vẽ bằng QPainter lên QPixmap; đủ cho menu, sidebar, nút.
Khi cần icon phức tạp (logo Zalo), dùng QPixmap.load() từ file PNG.
"""
from __future__ import annotations

from pathlib import Path
from typing import Optional

from PySide6.QtCore import QRectF, QSize, Qt
from PySide6.QtGui import QColor, QFont, QIcon, QPainter, QPen, QPixmap

from .tokens import COLOR, FONT_FAMILY, FONT_SIZE


def app_icon() -> QIcon:
    """Icon giám định số: khiên + vân tay + kính lúp, dùng cho mọi cửa sổ."""
    icon = QIcon()
    assets = Path(__file__).resolve().parent / "assets"
    for name in ("app_icon.ico", "app_icon_256.png", "app_icon.png"):
        path = assets / name
        if path.is_file():
            icon.addFile(str(path))
    return icon


def _glyph_pixmap(glyph: str, color: str, size: int = 18,
                  bold: bool = False) -> QPixmap:
    pm = QPixmap(size, size)
    pm.fill(Qt.transparent)
    painter = QPainter(pm)
    painter.setRenderHint(QPainter.Antialiasing)
    font = QFont(FONT_FAMILY, size - 6)
    font.setBold(bold)
    painter.setFont(font)
    painter.setPen(QColor(color))
    rect = QRectF(0, 0, size, size)
    painter.drawText(rect, Qt.AlignCenter, glyph)
    painter.end()
    return pm


def make_icon(name: str, *, theme: str = "light",
              size: int = 18, bold: bool = False) -> QIcon:
    """Trả về QIcon vẽ từ glyph trong ICON_SET.

    Theme quyết định màu: light -> text_secondary; dark -> text.
    """
    from .tokens import ICON_SET
    glyph = ICON_SET.get(name) or "?"
    palette = COLOR[theme]
    color = palette["text_secondary"]
    pm = _glyph_pixmap(glyph, color, size=size, bold=bold)
    return QIcon(pm)


def make_pixmap(glyph: str, *, theme: str = "light",
                size: int = 18, color: Optional[str] = None,
                bold: bool = False) -> QPixmap:
    palette = COLOR[theme]
    return _glyph_pixmap(glyph, color or palette["text"], size=size, bold=bold)


def draw_circle(pixmap: QPixmap, color: str, diameter: int = 8) -> None:
    """Vẽ thêm một chấm tròn (badge) lên pixmap — dùng cho thông báo."""
    painter = QPainter(pixmap)
    painter.setRenderHint(QPainter.Antialiasing)
    painter.setPen(Qt.NoPen)
    painter.setBrush(QColor(color))
    s = pixmap.size()
    painter.drawEllipse(int(s.width() - diameter - 1),
                        1, diameter, diameter)
    painter.end()


def standard_icon_size() -> QSize:
    return QSize(18, 18)
