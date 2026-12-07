"""Sinh tệp LevelDB tối thiểu (log và SSTable) để kiểm thử bộ đọc."""
from __future__ import annotations

import struct
from pathlib import Path

TABLE_MAGIC = 0xDB4775248B80FB57


def varint(value: int) -> bytes:
    out = bytearray()
    while True:
        byte = value & 0x7F
        value >>= 7
        if value:
            out.append(byte | 0x80)
        else:
            out.append(byte)
            return bytes(out)


def snappy_literal(data: bytes) -> bytes:
    """Nén kiểu Snappy chỉ bằng literal (hợp lệ, dễ đọc trong test)."""
    out = bytearray(varint(len(data)))
    pos = 0
    while pos < len(data):
        chunk = data[pos:pos + 60]
        pos += len(chunk)
        out.append((len(chunk) - 1) << 2)
        out += chunk
    return bytes(out)


def block(entries: list[tuple[bytes, bytes]], *, compress: bool = False) -> bytes:
    """Block LevelDB: các entry (shared=0) + bảng restart trỏ đầu mỗi entry."""
    body = bytearray()
    restarts = []
    for key, value in entries:
        restarts.append(len(body))
        body += varint(0) + varint(len(key)) + varint(len(value)) + key + value
    payload = bytes(body) + b"".join(struct.pack("<I", offset) for offset in restarts)
    payload += struct.pack("<I", len(restarts))
    if compress:
        return snappy_literal(payload) + b"\x01\x00\x00\x00\x00"
    return payload + b"\x00\x00\x00\x00\x00"


def build_table(path: str | Path, items: list[tuple[bytes, bytes]]) -> Path:
    """Ghi một SSTable chuẩn: data block, metaindex rỗng, index block, footer."""
    path = Path(path)
    data_block = block(items, compress=True)
    meta_block = block([], compress=False)
    meta_offset = len(data_block)
    index_offset = meta_offset + len(meta_block)
    handle = varint(0) + varint(len(data_block) - 5)
    index_block = block([(items[-1][0], handle)], compress=False)
    footer = varint(meta_offset) + varint(len(meta_block) - 5)
    footer += varint(index_offset) + varint(len(index_block) - 5)
    footer += b"\x00" * (40 - len(footer)) + struct.pack("<Q", TABLE_MAGIC)
    path.write_bytes(data_block + meta_block + index_block + footer)
    return path


def build_log(path: str | Path, batches: list[tuple[int, list[tuple[bytes, bytes | None]]]]) -> Path:
    """Ghi write-ahead log: mỗi phần tử là (sequence, [(khoá, giá trị|None)]) — None là xoá."""
    path = Path(path)
    out = bytearray()
    for sequence, entries in batches:
        record = struct.pack("<QI", sequence, len(entries))
        for key, value in entries:
            if value is None:
                record += bytes([0]) + varint(len(key)) + key
            else:
                record += bytes([1]) + varint(len(key)) + key + varint(len(value)) + value
        out += struct.pack("<IHB", 0, len(record), 1) + record
    path.write_bytes(bytes(out))
    return path


def local_storage_key(origin: str, name: str) -> bytes:
    return ("_" + origin + "\x00" + name).encode("latin-1")


def local_storage_value(text: str) -> bytes:
    return b"\x00" + text.encode("utf-16-le")
