"""Dựng ảnh E01 (EWF1) tổng hợp cho kiểm thử — không cần libewf.

Ghi tệp theo đặc tả EWF1: header 13 byte, các section `header`/`volume`/`sectors`/`table`/`done`.
Chunk được nén zlib hoặc để nguyên kèm 4 byte checksum; bảng chunk hỗ trợ offset tương đối
(so với vùng dữ liệu `sectors`), tuyệt đối, và kiểu `base_offset` trỏ vào vùng dữ liệu.
"""
from __future__ import annotations

import struct
import zlib
from pathlib import Path

SIGNATURE = b"EVF\x09\x0d\x0a\xff\x00"
DESCRIPTOR = 76


def _section(kind: str, payload: bytes, offset: int) -> bytes:
    size = DESCRIPTOR + len(payload)
    return (kind.encode("ascii").ljust(16, b"\x00")
            + struct.pack("<QQ", offset + size, size)
            + b"\x00" * 40
            + b"\x00" * 4
            + payload)


def _pack_chunk(chunk: bytes, compress: bool) -> bytes:
    if compress:
        return zlib.compress(chunk, 6)
    return chunk + struct.pack("<I", zlib.crc32(chunk) & 0xFFFFFFFF)


def build_ewf_image(path: str | Path, data: bytes, *, chunk_size: int = 32768,
                    chunks_per_segment: int = 4, compress: bool = True,
                    offsets: str = "relative", segments: int | None = None,
                    tail_entry: bool = True) -> list[Path]:
    """Ghi ảnh E01 từ `data`; trả về danh sách tệp phân đoạn theo thứ tự.

    offsets: "relative" (mục bảng tính từ đầu vùng chunk), "absolute" (offset tuyệt đối trong tệp)
    hoặc "based" (mục tương đối, base_offset trỏ vào vùng chunk).
    tail_entry: True (libewf) ghi thêm mục kết thúc của chunk cuối; False (FTK/EnCase) chỉ ghi vị
    trí đầu các chunk, chunk cuối chạy tới hết vùng `sectors`.
    """
    if offsets not in ("relative", "absolute", "based"):
        raise ValueError(f"Cách ghi offset không hỗ trợ: {offsets}")
    target = Path(path)
    chunks = [data[i:i + chunk_size] for i in range(0, len(data), chunk_size)]
    chunks = [chunk + bytes(chunk_size - len(chunk)) for chunk in chunks]
    if segments:
        per_segment = max(1, -(-len(chunks) // segments))
    else:
        per_segment = max(1, chunks_per_segment)
    groups = [chunks[i:i + per_segment] for i in range(0, len(chunks), per_segment)]
    base = target.with_suffix("")
    written: list[Path] = []
    for number, group in enumerate(groups, start=1):
        segment = base.with_suffix(f".E{number:02d}")
        payloads = [_pack_chunk(chunk, compress) for chunk in group]
        blob = b"".join(payloads)
        volume = bytearray(1052)
        struct.pack_into("<III", volume, 4, len(chunks), chunk_size // 512, 512)
        body = [("header", b"Zalo Analyzer synthetic E01"),
                ("volume", bytes(volume)),
                ("sectors", blob)]
        offset = 13
        for _kind, payload in body:
            offset += DESCRIPTOR + len(payload)
        sectors_data = 13 + DESCRIPTOR + len(body[0][1]) + DESCRIPTOR + len(body[1][1]) + DESCRIPTOR
        starts: list[int] = []
        cursor = 0
        for payload in payloads:
            starts.append(cursor)
            cursor += len(payload)
        if offsets == "absolute":
            values = [sectors_data + value for value in starts]
            base_offset = 0
        elif offsets == "based":
            values = starts
            base_offset = sectors_data
        else:
            values = starts
            base_offset = 0
        if tail_entry:
            values.append(sectors_data + cursor if offsets == "absolute" else cursor)
        flags = [value | 0x80000000 if compress else value for value in values]
        table = struct.pack("<IIQ", len(values), 0, base_offset) + b"\x00" * 8
        table += b"".join(struct.pack("<I", value & 0xFFFFFFFF) for value in flags)
        body.append(("table", table))
        body.append(("done", b"\x00" * 16))
        out = bytearray(SIGNATURE)
        out += struct.pack("<BHH", 1, number, 0)
        for kind, payload in body:
            out += _section(kind, payload, len(out))
        segment.write_bytes(bytes(out))
        written.append(segment)
    return written

