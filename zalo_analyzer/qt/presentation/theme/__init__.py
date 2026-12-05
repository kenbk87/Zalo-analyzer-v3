"""Theme: design tokens + QSS light/dark.

Mọi widget trong presentation lấy font/màu/khoảng cách từ tokens (không ghi
cứng). QSS định nghĩa style cho Qt widgets; icon.py sinh QIcon từ SVG.

Font chính: Segoe UI (Windows), dự phòng Arial theo yêu cầu.
"""
from __future__ import annotations

from .tokens import (BORDER_RADIUS, COLOR, FONT_FAMILY, FONT_SIZE, ICON_SET,
                     PADDING, SPACING, Theme, current_theme)
from .qss import build_qss


__all__ = [
    "BORDER_RADIUS", "COLOR", "FONT_FAMILY", "FONT_SIZE", "ICON_SET",
    "PADDING", "SPACING", "Theme", "current_theme", "build_qss",
]
