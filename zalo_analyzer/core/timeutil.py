"""Chuyển đổi múi giờ và nhãn múi giờ hiển thị."""
from __future__ import annotations

import re
from datetime import datetime, timedelta, timezone

import numpy as np

from zalo_analyzer.config.constants import COLUMN_LABELS, TIME_FORMAT

UTC = timezone.utc
_TZ_RE = re.compile(r"^\s*UTC\s*(?:([+-])\s*(\d{1,2})(?::(\d{2}))?)?\s*$", re.I)


def format_tz(hours: float) -> str:
    if hours == 0:
        return "UTC"
    sign = "+" if hours > 0 else "-"
    h = abs(hours)
    whole = int(h)
    minutes = round((h - whole) * 60)
    return f"UTC{sign}{whole}" if minutes == 0 else f"UTC{sign}{whole}:{minutes:02d}"


def parse_tz(label: str) -> float:
    """'UTC+7' -> 7.0, 'UTC-3:30' -> -3.5, 'UTC' -> 0.0. Lỗi -> ValueError."""
    m = _TZ_RE.match(label or "")
    if not m:
        raise ValueError(f"Múi giờ không hợp lệ: {label!r}")
    sign, hh, mm = m.groups()
    if sign is None:
        return 0.0
    value = int(hh) + (int(mm) / 60 if mm else 0)
    return -value if sign == "-" else value


def to_tz(dt: datetime, hours: float) -> datetime:
    return dt.astimezone(timezone(timedelta(hours=hours)))


TZ_CHOICES = [format_tz(h) for h in (0, 1, 2, 3, 4, 5, 5.5, 6, 7, 8, 9, 10, 11, 12, -5, -6, -7, -8)]


def format_ms(ts_ms: int | float | None, hours: float, fmt: str = TIME_FORMAT) -> str:
    """Mili-giây UTC -> chuỗi theo múi giờ (dùng cho lượng nhỏ giá trị; số lượng lớn dùng numpy)."""
    if ts_ms is None:
        return ""
    return datetime.fromtimestamp(ts_ms / 1000, tz=timezone(timedelta(hours=hours))).strftime(fmt)


def time_label(tz_hours: float) -> str:
    """Nhãn cột thời gian kèm múi giờ đang xem, ví dụ 'Thời gian (UTC+7)'."""
    return f"{COLUMN_LABELS['time']} ({format_tz(tz_hours)})"


def format_times(ts_ms, tz_hours: float):
    """Mảng mili-giây UTC (NaN = không có) -> mảng chuỗi 'YYYY-MM-DD HH:MM:SS' theo múi giờ.

    Vector hóa bằng numpy (nhanh hơn Series.dt.strftime khoảng 20 lần) để dùng được cho cả trang dữ liệu.
    """
    array = np.asarray(ts_ms, dtype="float64")
    if len(array) == 0:
        return np.array([], dtype=object)
    valid = ~np.isnan(array)
    shifted = np.where(valid, array + tz_hours * 3_600_000, 0).astype("int64")
    text = np.datetime_as_string(shifted.astype("datetime64[ms]"), unit="s")
    text = np.char.replace(text, "T", " ")
    return np.where(valid, text, "").astype(object)


def format_iso(value: object, hours: float,
               fmt: str = "%Y-%m-%d %H:%M:%S") -> str:
    """Chuỗi ISO (UTC hoặc có múi giờ) -> chuỗi hiển thị theo múi giờ đã chọn.

    Giá trị không kèm múi giờ được coi là giờ hiển thị sẵn (dữ liệu cũ do bản
    trước ghi bằng giờ máy) nên giữ nguyên, tránh cộng lệch hai lần.
    """
    text = str(value or "").strip()
    if not text:
        return ""
    try:
        parsed = datetime.fromisoformat(text.replace("Z", "+00:00"))
    except ValueError:
        return text
    if parsed.tzinfo is None:
        return parsed.strftime(fmt)
    return to_tz(parsed, hours).strftime(fmt)


def parse_day_ms(text: str, hours: float = 0.0, end: bool = False) -> int | None:
    """'YYYY-MM-DD' theo múi giờ -> mili-giây UTC; rỗng -> None. end=True lấy hết ngày (23:59:59.999).

    Dùng cho bộ lọc khoảng ngày; chuỗi sai ném ValueError để giao diện báo cho người dùng.
    """
    value = (text or "").strip()
    if not value:
        return None
    try:
        day = datetime.strptime(value, "%Y-%m-%d")
    except ValueError as exc:
        raise ValueError("Ngày phải có dạng YYYY-MM-DD") from exc
    if end:
        day += timedelta(days=1)
    day = day.replace(tzinfo=timezone(timedelta(hours=hours)))
    ms = int(day.timestamp() * 1000)
    return ms - 1 if end else ms
