"""Giải mã binary plist (kể cả NSKeyedArchiver) - hợp nhất BPlist.py và Path_Zalo_iOS.py."""
from __future__ import annotations

import io
import plistlib
from typing import Any


class BPlistError(Exception):
    pass


def parse_bplist(data: bytes) -> Any:
    if not data:
        raise BPlistError("Dữ liệu plist rỗng")
    try:
        if b"NSKeyedArchiver" in data:
            import nska_deserialize as nd  # import muộn: chỉ cần khi gặp dữ liệu iOS
            return nd.deserialize_plist(io.BytesIO(data))
        return plistlib.loads(data)
    except Exception as exc:  # thư viện bên thứ ba ném nhiều loại lỗi khác nhau
        raise BPlistError(f"Không đọc được plist: {exc}") from exc
