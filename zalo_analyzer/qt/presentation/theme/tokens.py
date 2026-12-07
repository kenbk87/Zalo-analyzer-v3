"""Design tokens: màu sắc, font, khoảng cách, bo góc.

Mọi widget trong presentation đọc từ đây để giữ giao diện đồng nhất.
Đổi theme chỉ cần đổi dict COLOR và build_qss().
"""
from __future__ import annotations

from enum import Enum

# --------------------------------------------------------------------------- #
# Font
# --------------------------------------------------------------------------- #
FONT_FAMILY = "'Segoe UI', 'Arial', sans-serif"
MONO_FAMILY = "'Consolas', 'Cascadia Mono', 'Courier New', monospace"
FONT_SIZE = {
    "xs": 11,
    "sm": 12,
    "base": 13,
    "md": 14,
    "lg": 16,
    "xl": 20,
    "xxl": 26,
    "display": 32,
}


# --------------------------------------------------------------------------- #
# Khoảng cách, padding, bo góc
# --------------------------------------------------------------------------- #
SPACING = {
    "xxs": 2,
    "xs": 4,
    "sm": 6,
    "md": 10,
    "lg": 16,
    "xl": 24,
    "xxl": 32,
}
PADDING = SPACING  # dùng chung cho đơn giản
BORDER_RADIUS = {
    "sm": 4,
    "md": 8,
    "lg": 12,
    "xl": 16,
    "pill": 9999,
}


# --------------------------------------------------------------------------- #
# Màu sắc: 2 theme
# --------------------------------------------------------------------------- #
LIGHT = {
    "bg":          "#F4F6F8",
    "bg_elevated": "#FFFFFF",
    "bg_sidebar":  "#FFFFFF",
    "bg_hover":    "#EAF1F8",
    "bg_selected": "#DCE7F1",
    "bg_input":    "#FFFFFF",
    "bg_disabled": "#EEF1F4",

    "text":         "#1F2933",
    "text_secondary":"#4B5563",
    "text_muted":   "#7B8794",
    "text_on_accent":"#FFFFFF",

    "border":       "#E1E6EB",
    "border_strong": "#C7CFD7",

    "accent":        "#2563EB",   # blue 600
    "accent_hover":  "#1D4ED8",
    "accent_pressed":"#1E40AF",
    "accent_soft":   "#DBE7FE",

    "success": "#16A34A",
    "warning": "#D97706",
    "danger":  "#DC2626",
    "info":    "#0284C7",

    "chart1": "#2563EB",
    "chart2": "#16A34A",
    "chart3": "#D97706",
    "chart4": "#9333EA",
    "chart5": "#0891B2",

    "shadow": "rgba(15, 23, 42, 0.06)",
}

DARK = {
    "bg":          "#0F172A",   # slate 900
    "bg_elevated": "#1E293B",   # slate 800
    "bg_sidebar":  "#111827",
    "bg_hover":    "#1F2A44",
    "bg_selected": "#1E3A8A",
    "bg_input":    "#0B1326",
    "bg_disabled": "#1A2236",

    "text":         "#F1F5F9",
    "text_secondary":"#CBD5E1",
    "text_muted":   "#94A3B8",
    "text_on_accent":"#FFFFFF",

    "border":       "#243047",
    "border_strong":"#334155",

    "accent":        "#3B82F6",   # blue 500
    "accent_hover":  "#60A5FA",
    "accent_pressed":"#1D4ED8",
    "accent_soft":   "#172554",

    "success": "#22C55E",
    "warning": "#F59E0B",
    "danger":  "#EF4444",
    "info":    "#38BDF8",

    "chart1": "#60A5FA",
    "chart2": "#34D399",
    "chart3": "#FBBF24",
    "chart4": "#C084FC",
    "chart5": "#22D3EE",

    "shadow": "rgba(0, 0, 0, 0.30)",
}

COLOR = {"light": LIGHT, "dark": DARK}


class Theme(str, Enum):
    LIGHT = "light"
    DARK = "dark"


_STATE = {"current": Theme.LIGHT.value}


def current_theme() -> str:
    return _STATE["current"]


def color(key: str) -> str:
    """Mã màu của token trong theme hiện hành (dùng chung cho mọi widget)."""
    return COLOR[current_theme()][key]


def set_theme(name: str) -> str:
    name = (name or Theme.LIGHT.value).lower()
    if name not in (Theme.LIGHT.value, Theme.DARK.value):
        name = Theme.LIGHT.value
    _STATE["current"] = name
    return name


# --------------------------------------------------------------------------- #
# Icon set mặc định (tên icon -> unicode / glyph đơn giản)
# Dùng kèm với IconPainter trong icons.py để vẽ thành QIcon vector.
# --------------------------------------------------------------------------- #
ICON_SET = {
    "dashboard":  "\u2302",     # ⌂
    "cases":      "\u25A4",     # ▤
    "analyze":    "\u2699",     # ⚙
    "desktop":    "\u25A3",     # ▣
    "extract":    "\u2913",     # ⌓
    "recovery":   "\u267B",     # ♻
    "storage":    "\u2263",     # ≣ (kho LevelDB)
    "evidence":   "\u2698",     # ⚘
    "reports":    "\u270E",     # ✎
    "settings":   "\u2699",     # ⚙
    "search":     "\u2315",     # ⌕
    "bell":       "\u2407",     # ␇
    "moon":       "\u263E",     # ☾
    "sun":        "\u2600",     # ☀
    "menu":       "\u2630",     # ☰
    "plus":       "+",
    "check":      "\u2713",     # ✓
    "x":          "\u2715",     # ✕
    "arrow_right":"\u279C",     # ➜
    "arrow_left": "\u2B05",     # ⬅
    "chevron_down":"\u25BE",   # ▾
    "info":       "i",
    "warning":    "!",
    "upload":     "\u2B06",     # ⬆
    "download":   "\u2B07",     # ⬇
    "refresh":    "\u21BB",     # ↻
    "save":       "\u2912",     # ⤒
    "trash":      "\u2716",     # ✖
    "folder":     "\u25B8",     # ▸
    "file":       "\u2913",     # ⌓
    "user":       "\u24D2",     # ⓒ
    "phone":      "\u260E",     # ☎
    "image":      "\u25A2",     # ▢
    "lock":       "\u24CB",     # Ⓥ
    "logout":     "\u2912",     # ⤒
}
