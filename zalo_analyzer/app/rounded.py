"""Tạo ảnh PNG bo góc (có khử răng cưa) bằng Python thuần - không cần Pillow hay file ảnh/.tcl bên ngoài.

ttk không bo tròn được các widget, nên (giống theme Forest/Azure) ta dùng ảnh "nine-patch" cho nút, ô nhập, tab,
thanh cuộn, ô chọn và thẻ; khác ở chỗ ảnh được SINH RA khi chạy theo bảng màu hiện tại.

Phần sinh ảnh ở đây không phụ thuộc Tkinter nên kiểm thử/quan sát được độc lập.
"""
from __future__ import annotations

import base64
import math
import struct
import zlib
from typing import Callable

Color = tuple[int, int, int]


def hex_rgb(value: str) -> Color:
    value = value.lstrip("#")
    return int(value[0:2], 16), int(value[2:4], 16), int(value[4:6], 16)


def _clamp01(x: float) -> float:
    return 0.0 if x < 0 else 1.0 if x > 1 else x


def encode_png(w: int, h: int, pixel: Callable[[int, int], tuple[int, int, int, int]]) -> bytes:
    raw = bytearray()
    for y in range(h):
        raw.append(0)                                   # filter: none
        for x in range(w):
            raw.extend(pixel(x, y))

    def chunk(kind: bytes, data: bytes) -> bytes:
        body = kind + data
        return struct.pack(">I", len(data)) + body + struct.pack(">I", zlib.crc32(body) & 0xFFFFFFFF)

    return (b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", struct.pack(">IIBBBBB", w, h, 8, 6, 0, 0, 0))
            + chunk(b"IDAT", zlib.compress(bytes(raw), 9)) + chunk(b"IEND", b""))


def png_base64(data: bytes) -> str:
    return base64.b64encode(data).decode("ascii")


def _blend(top: tuple[float, float, float, float], bottom: tuple[float, float, float, float]):
    """Hợp thành 'top over bottom' với alpha không nhân trước. Giá trị 0..1."""
    ta, ba = top[3], bottom[3]
    a = ta + ba * (1 - ta)
    if a <= 0:
        return 0.0, 0.0, 0.0, 0.0
    return tuple((top[i] * ta + bottom[i] * ba * (1 - ta)) / a for i in range(3)) + (a,)


def _px(rgba) -> tuple[int, int, int, int]:
    return (round(rgba[0] * 255), round(rgba[1] * 255), round(rgba[2] * 255), round(_clamp01(rgba[3]) * 255))


def _rgbf(c: Color, alpha: float = 1.0) -> tuple[float, float, float, float]:
    return c[0] / 255, c[1] / 255, c[2] / 255, alpha


# ============================================================ hình học (khoảng cách có dấu)
def sd_round_rect(px: float, py: float, x0: float, y0: float, x1: float, y1: float,
                  radii: tuple[float, float, float, float]) -> float:
    """Khoảng cách có dấu tới hình chữ nhật bo góc [x0,x1]x[y0,y1]; radii = (trên-trái, trên-phải, dưới-phải, dưới-trái)."""
    cx, cy = (x0 + x1) / 2, (y0 + y1) / 2
    x, y = px - cx, py - cy
    r = radii[0] if (x < 0 and y < 0) else radii[1] if (x >= 0 and y < 0) else radii[2] if x >= 0 else radii[3]
    qx = abs(x) - ((x1 - x0) / 2 - r)
    qy = abs(y) - ((y1 - y0) / 2 - r)
    return math.hypot(max(qx, 0.0), max(qy, 0.0)) + min(max(qx, qy), 0.0) - r


def sd_segment(px: float, py: float, ax: float, ay: float, bx: float, by: float) -> float:
    dx, dy = bx - ax, by - ay
    t = _clamp01(((px - ax) * dx + (py - ay) * dy) / (dx * dx + dy * dy)) if (dx or dy) else 0.0
    return math.hypot(px - (ax + t * dx), py - (ay + t * dy))


def coverage(sd: float) -> float:
    """Độ phủ (0..1) của một điểm ảnh có khoảng cách có dấu `sd` tới đường biên (khử răng cưa 1 px)."""
    return _clamp01(0.5 - sd)


# ============================================================ các loại ảnh
def rounded_rect(w: int, h: int, radius: float | tuple, fill: Color | None, border: Color | None,
                 border_w: float = 1.0, margin: float = 0.0) -> bytes:
    """Hình chữ nhật bo góc, viền `border`, nền `fill`; `margin` = lề trong suốt quanh hình (tạo khe giữa các nút sát nhau)."""
    radii = (radius,) * 4 if isinstance(radius, (int, float)) else tuple(radius)
    x0, y0, x1, y1 = margin, margin, w - margin, h - margin

    def pixel(x: int, y: int):
        sd = sd_round_rect(x + 0.5, y + 0.5, x0, y0, x1, y1, radii)
        outer, inner = coverage(sd), coverage(sd + border_w)
        if outer <= 0:
            return 0, 0, 0, 0
        layers = []
        if border is not None:
            layers.append(_rgbf(border, outer - inner if fill is not None else outer))
        if fill is not None:
            layers.append(_rgbf(fill, inner if border is not None else outer))
        out = (0.0, 0.0, 0.0, 0.0)
        for layer in layers:
            out = _blend(layer, out)
        return _px(out)

    return encode_png(w, h, pixel)


def solid(w: int, h: int, color: Color) -> bytes:
    return encode_png(w, h, lambda x, y: (*color, 255))


def checkbox(size: int, fill: Color, border: Color, check: Color | None, radius: float = 4.5) -> bytes:
    """Ô chọn bo góc; `check` != None vẽ dấu tích (khi đã chọn)."""
    pts = [(0.27, 0.52), (0.44, 0.69), (0.74, 0.32)]

    def pixel(x: int, y: int):
        px, py = x + 0.5, y + 0.5
        sd = sd_round_rect(px, py, 1, 1, size - 1, size - 1, (radius,) * 4)
        outer, inner = coverage(sd), coverage(sd + 1.2)
        out = _blend(_rgbf(fill, inner), _rgbf(border, outer - inner)) if outer > 0 else (0.0, 0.0, 0.0, 0.0)
        if outer > 0:
            out = _blend(_rgbf(fill, inner), _rgbf(border, max(outer - inner, 0.0)))
        if check is not None and outer > 0:
            d = min(sd_segment(px, py, pts[0][0] * size, pts[0][1] * size, pts[1][0] * size, pts[1][1] * size),
                    sd_segment(px, py, pts[1][0] * size, pts[1][1] * size, pts[2][0] * size, pts[2][1] * size))
            out = _blend(_rgbf(check, coverage(d - 1.0)), out)
        return _px(out)

    return encode_png(size, size, pixel)


def radio(size: int, fill: Color, border: Color, dot: Color | None) -> bytes:
    c = size / 2

    def pixel(x: int, y: int):
        px, py = x + 0.5, y + 0.5
        d = math.hypot(px - c, py - c)
        outer, inner = coverage(d - (c - 1)), coverage(d - (c - 1) + 1.2)
        if outer <= 0:
            return 0, 0, 0, 0
        out = _blend(_rgbf(fill, inner), _rgbf(border, max(outer - inner, 0.0)))
        if dot is not None:
            out = _blend(_rgbf(dot, coverage(d - size * 0.22)), out)
        return _px(out)

    return encode_png(size, size, pixel)


def chevron_down(w: int, h: int, color: Color, alpha: float = 1.0) -> bytes:
    a, b, c = (w * 0.30, h * 0.40), (w * 0.50, h * 0.60), (w * 0.70, h * 0.40)

    def pixel(x: int, y: int):
        px, py = x + 0.5, y + 0.5
        d = min(sd_segment(px, py, *a, *b), sd_segment(px, py, *b, *c))
        cov = coverage(d - 0.9) * alpha
        return _px(_rgbf(color, cov)) if cov > 0 else (0, 0, 0, 0)

    return encode_png(w, h, pixel)


# ============================================================ bộ ảnh cho một theme
def build_image_set(c: dict) -> dict[str, bytes]:
    """c: bảng màu (hex). Trả về {tên: PNG}. Tên và kích thước khớp với rounded_theme.apply_elements."""
    rgb = {k: hex_rgb(v) for k, v in c.items() if isinstance(v, str) and v.startswith("#")}
    bg, surface, border, accent = rgb["bg"], rgb["surface"], rgb["border"], rgb["accent"]
    img: dict[str, bytes] = {}
    R, SZ, M = 8, 22, 2                                    # nút: bán kính, kích thước ảnh, lề trong suốt

    def btn(name: str, fill: Color, edge: Color) -> None:
        img[name] = rounded_rect(SZ, SZ, R, fill, edge, 1.0, M)

    btn("btn", rgb["btn"], border)
    btn("btn_hover", rgb["btn_hover"], rgb["btn_hover"])
    btn("btn_press", rgb["btn_press"], rgb["btn_press"])
    btn("btn_dis", bg, border)
    btn("acc", accent, accent)
    btn("acc_hover", rgb["accent_hover"], rgb["accent_hover"])
    btn("acc_press", rgb["accent_press"], rgb["accent_press"])
    btn("acc_dis", rgb["btn"], rgb["btn"])

    def field(name: str, edge: Color, fill: Color = surface) -> None:
        img[name] = rounded_rect(SZ, SZ, 7, fill, edge, 1.0, 1)

    field("field", border)
    field("field_hover", rgb["muted"])
    field("field_focus", accent)
    field("field_dis", border, bg)

    TS = 26                                                # tab: bo hai góc trên
    img["tab"] = rounded_rect(TS, TS, (9, 9, 0, 0), rgb["btn"], border, 1.0, 0)
    img["tab_hover"] = rounded_rect(TS, TS, (9, 9, 0, 0), rgb["btn_hover"], border, 1.0, 0)
    img["tab_sel"] = rounded_rect(TS, TS, (9, 9, 0, 0), bg, border, 1.0, 0)

    img["card"] = rounded_rect(30, 30, 11, bg, border, 1.0, 1)   # thẻ: nền = nền trang, chỉ có viền bo

    CS = 18                                                # ô chọn / nút radio
    img["chk"] = checkbox(CS, surface, border, None)
    img["chk_hover"] = checkbox(CS, surface, accent, None)
    img["chk_on"] = checkbox(CS, accent, accent, (255, 255, 255))
    img["chk_on_hover"] = checkbox(CS, rgb["accent_hover"], rgb["accent_hover"], (255, 255, 255))
    img["chk_dis"] = checkbox(CS, bg, border, None)
    img["chk_on_dis"] = checkbox(CS, rgb["muted"], rgb["muted"], (255, 255, 255))
    img["rad"] = radio(CS, surface, border, None)
    img["rad_hover"] = radio(CS, surface, accent, None)
    img["rad_on"] = radio(CS, surface, accent, accent)
    img["rad_dis"] = radio(CS, bg, border, None)
    img["rad_on_dis"] = radio(CS, bg, rgb["muted"], rgb["muted"])

    img["chev"] = chevron_down(20, 20, rgb["fg"])
    img["chev_dis"] = chevron_down(20, 20, rgb["muted"], 0.6)

    # thanh cuộn: rãnh phẳng + con trượt hình viên thuốc
    img["v_trough"] = solid(14, 14, bg)
    img["h_trough"] = solid(14, 14, bg)
    img["v_thumb"] = rounded_rect(14, 28, 5, rgb["scroll"], None, 0, 2)
    img["v_thumb_hover"] = rounded_rect(14, 28, 5, rgb["scroll_hover"], None, 0, 2)
    img["h_thumb"] = rounded_rect(28, 14, 5, rgb["scroll"], None, 0, 2)
    img["h_thumb_hover"] = rounded_rect(28, 14, 5, rgb["scroll_hover"], None, 0, 2)
    return img
