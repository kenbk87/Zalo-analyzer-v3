"""Dựng ảnh RAM tổng hợp chứa _EPROCESS giả (pool header + tag "Proc") để kiểm thử bộ dò tiến trình."""
from __future__ import annotations

import struct
from pathlib import Path

WINDOW = 0xA00
ARCH_DELTA = {"x64": 8, "x86": 4, "x64-real": 12}


def _fill(seed: int, size: int) -> bytearray:
    """Rác giả ngẫu nhiên nhưng tất định theo seed (để test lặp lại được)."""
    out = bytearray(size)
    state = seed * 2654435761 % (2**32)
    for i in range(size):
        state = (1103515245 * state + 12345) % (2**32)
        out[i] = (state >> 16) & 0xFF
    return out


def _object(pid: int, ppid: int, name: str, created: int | None, offsets: dict[str, int]) -> bytes:
    buf = _fill(pid + 7, WINDOW)
    start = offsets["ImageFileName"]
    buf[start:start + 15] = name.encode("ascii")[:15].ljust(15, b"\x00")
    buf[offsets["UniqueProcessId"]:offsets["UniqueProcessId"] + 4] = struct.pack("<I", pid)
    buf[offsets["InheritedFromUniqueProcessId"]:offsets["InheritedFromUniqueProcessId"] + 4] = \
        struct.pack("<I", ppid)
    if created is not None:
        start = offsets["CreateTime"]
        buf[start:start + 8] = struct.pack("<Q", created)
    return bytes(buf)


def _header(delta: int) -> bytes:
    """Pool header giả: tag `Proc` cách đầu đối tượng đúng `delta` byte."""
    if delta == 12:
        header = struct.pack("<I", 0x00040040) + b"Proc" + struct.pack("<II", 0, 0)
    elif delta == 8:
        header = struct.pack("<II", 0x00040040, 0x01040014) + b"Proc" + struct.pack("<I", 0)
    else:
        header = struct.pack("<I", 0x00040040) + b"Proc"
    assert len(header) - header.rfind(b"Proc") == delta, (delta, header)
    return header


def build_ram_image(path: str | Path, processes, *, arch: str = "x64",
                    offsets: dict[str, int] | None = None, gap: int = 0x1400,
                    extra: bytes = b"", delta: int | None = None,
                    decoys: int = 0) -> Path:
    """Ghi ảnh RAM: mỗi tiến trình là pool header + tag `Proc` + _EPROCESS, xen kẽ rác.

    `decoys` thêm các chuỗi "Proc" nằm trong rác (giống chữ "Process" trong mã/dữ liệu thật) để
    kiểm tra bộ dò không học nhầm từ dương tính giả.
    """
    offsets = offsets or {"ImageFileName": 0x450, "UniqueProcessId": 0x2e0,
                          "InheritedFromUniqueProcessId": 0x3e8, "CreateTime": 0x4a0}
    delta = ARCH_DELTA[arch] if delta is None else delta
    header = _header(delta)
    out = bytearray(_fill(1, 0x1000))
    for pid, ppid, name, created in processes:
        out += header + _object(pid, ppid, name, created, offsets)
        out += _fill(pid + 11, gap)
    for index in range(decoys):
        out += _fill(index + 900, 5 + index % 11) + b"Proc" + _fill(index + 5, 0x180)
    out += extra
    Path(path).write_bytes(bytes(out))
    return Path(path)
