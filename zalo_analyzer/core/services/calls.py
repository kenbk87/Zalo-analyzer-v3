"""Đọc thông tin cuộc gọi từ BinNet (Zalo ghi cuộc gọi dưới dạng tin nhắn loại 12).

Các khóa nằm trong section 0x6, tag 0x2e (JSON): calltype, duration, reason.
  * recommened.calltime  - cuộc gọi đã kết nối
  * recommened.misscall  - cuộc gọi nhỡ/không kết nối
  * recommened.groupcall - cuộc gọi nhóm

calltype 0 = thoại, 1 = video (Zalo dùng cùng quy ước cho cuộc gọi 1-1 và nhóm).
"""
from __future__ import annotations

import contextlib
import re
from dataclasses import dataclass

from zalo_analyzer.core.parsers.binnet import describe_binnet

_MARKERS = (("recommened.misscall", "missed"), ("recommened.groupcall", "group"),
            ("recommened.calltime", "call"))
_FIELD_RE = re.compile(r"\b(calltype|duration|reason)=(-?\d+)")


@dataclass(frozen=True)
class CallInfo:
    kind: str                 # call | missed | group
    call_type: int | None = None
    duration: int = 0        # giây
    reason: int | None = None


def parse_call(detail: str | None, raw: bytes | None = None) -> CallInfo | None:
    """-> CallInfo nếu BinNet là bản ghi cuộc gọi, ngược lại None.

    `detail` là cột BinNet - tham số đã được parser tạo sẵn. Chỉ khi thiếu mới đọc lại JSON trong `raw`,
    tránh giải mã blob cho mọi tin nhắn.
    """
    text = detail or ""
    kind = next((name for marker, name in _MARKERS if marker in text), None)
    values = {key: int(value) for key, value in _FIELD_RE.findall(text)}
    if raw and (kind is None or not values):
        try:
            info = describe_binnet(bytes(raw))
            kind = kind or next((name for marker, name in _MARKERS if info.type == marker), None)
            if info.params:
                for key in ("calltype", "duration", "reason"):
                    if key not in values:
                        with contextlib.suppress(KeyError, ValueError):
                            values[key] = int(str(info.params[key]).split(".")[0])
        except (TypeError, ValueError):
            pass
    if kind is None:
        return None
    return CallInfo(kind, values.get("calltype"), max(0, values.get("duration", 0)), values.get("reason"))


def call_type_label(info: CallInfo) -> str:
    name = {0: "Thoại", 1: "Video"}.get(info.call_type if info.call_type is not None else -1,
                                         "Không rõ")
    return f"{name} nhóm" if info.kind == "group" else name


def outcome_label(info: CallInfo) -> str:
    return "Nhỡ" if info.kind == "missed" else "Đã kết nối"


def format_duration(seconds: int) -> str:
    """210 -> 3:30; 0/không rõ -> dấu gạch ngang."""
    if not seconds or seconds < 0:
        return "—"
    hours, rest = divmod(int(seconds), 3600)
    minutes, secs = divmod(rest, 60)
    return f"{hours}:{minutes:02d}:{secs:02d}" if hours else f"{minutes}:{secs:02d}"
