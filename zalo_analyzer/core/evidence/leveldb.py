"""Đọc LevelDB (kho Local Storage/IndexedDB của WebView) từ ảnh bằng chứng — thuần Python.

Zalo trên Android dùng WebView, trên iOS dùng WKWebView; phần lưu trữ web của hai nền tảng đều là
LevelDB của Chromium: thư mục `Local Storage/leveldb`, `Session Storage/leveldb`, `IndexedDB/*.leveldb`.
LevelDB gồm hai loại tệp cần đọc:

  * `*.log`  — write-ahead log, mỗi bản ghi là một WriteBatch (chuỗi thao tác put/delete, không nén);
    đây là nơi chứa các ghi mới nhất, kể cả bản ghi đã bị ghi đè/xoá nhưng chưa compaction;
  * `*.ldb` / `*.sst` — bảng bất biến (SSTable): khối dữ liệu có thể nén Snappy, cuối tệp là footer
    trỏ tới index block; index block trỏ tới các data block.

Thư viện chuẩn không có LevelDB và Snappy, nên module này tự đọc định dạng (giống cách EWF/NTFS đã làm)
để không phụ thuộc gói ngoài và chạy được trên ảnh chỉ đọc. Không sửa tệp, không giữ toàn bộ tệp trong RAM.

Giới hạn có chủ đích: bỏ qua kiểm tra CRC (tệp bằng chứng có thể hỏng một phần nhưng vẫn đọc được phần
còn nguyên), không giải mã IndexedDB `.blob` (giá trị lớn nằm ngoài LevelDB).
"""
from __future__ import annotations

import re
import struct
from collections.abc import Iterator
from dataclasses import dataclass
from pathlib import Path

TABLE_MAGIC = 0xDB4775248B80FB57
FOOTER_SIZE = 48
BLOCK_TRAILER = 5
LOG_BLOCK_SIZE = 32_768
MAX_BLOCK_SIZE = 64 * 1024 * 1024
_DELETE = 0
_PUT = 1


class LevelDbError(ValueError):
    """Tệp không phải LevelDB hoặc cấu trúc hỏng không đọc được."""


# ---------------------------------------------------------------- nguyên thuỷ
def varint(data: bytes, pos: int) -> tuple[int, int]:
    """Đọc số nguyên dạng varint32/64 của LevelDB; trả về (giá trị, vị trí kế tiếp)."""
    result = 0
    shift = 0
    while pos < len(data):
        byte = data[pos]
        pos += 1
        result |= (byte & 0x7F) << shift
        if not byte & 0x80:
            return result, pos
        shift += 7
        if shift > 63:
            break
    raise LevelDbError("varint không hợp lệ")


def snappy_decompress(data: bytes) -> bytes:
    """Giải nén khối Snappy (định dạng thô, không khung) — đủ cho block của LevelDB."""
    if not data:
        return b""
    expected, pos = varint(data, 0)
    out = bytearray()
    size = len(data)
    while pos < size:
        tag = data[pos]
        pos += 1
        kind = tag & 0x03
        if kind == 0:                       # literal
            length = tag >> 2
            if length < 60:
                length += 1
            else:
                extra = length - 59
                if pos + extra > size:
                    raise LevelDbError("literal vượt quá dữ liệu")
                length = int.from_bytes(data[pos:pos + extra], "little") + 1
                pos += extra
            if pos + length > size:
                raise LevelDbError("literal vượt quá dữ liệu")
            out += data[pos:pos + length]
            pos += length
            continue
        if kind == 1:                       # copy 1 byte offset
            length = 4 + ((tag >> 2) & 0x07)
            if pos >= size:
                raise LevelDbError("copy thiếu offset")
            offset = ((tag >> 5) << 8) | data[pos]
            pos += 1
        elif kind == 2:                     # copy 2 byte offset
            length = 1 + (tag >> 2)
            if pos + 2 > size:
                raise LevelDbError("copy thiếu offset")
            offset = int.from_bytes(data[pos:pos + 2], "little")
            pos += 2
        else:                               # copy 4 byte offset
            length = 1 + (tag >> 2)
            if pos + 4 > size:
                raise LevelDbError("copy thiếu offset")
            offset = int.from_bytes(data[pos:pos + 4], "little")
            pos += 4
        if offset <= 0 or offset > len(out):
            raise LevelDbError("copy trỏ ra ngoài dữ liệu")
        start = len(out) - offset
        for index in range(length):
            out.append(out[start + index])
    if expected != len(out):
        raise LevelDbError(f"Snappy giải nén sai kích thước: {len(out)} != {expected}")
    return bytes(out)


def block_entries(block: bytes) -> Iterator[tuple[bytes, bytes]]:
    """Các cặp (khoá, giá trị) trong một block đã giải nén (bỏ bảng restart ở cuối)."""
    if len(block) < 4:
        return
    restarts = struct.unpack_from("<I", block, len(block) - 4)[0]
    end = len(block) - 4 - 4 * restarts
    if end < 0:
        raise LevelDbError("bảng restart sai")
    pos = 0
    key = b""
    while pos < end:
        shared, pos = varint(block, pos)
        non_shared, pos = varint(block, pos)
        value_len, pos = varint(block, pos)
        if pos + non_shared + value_len > end:
            raise LevelDbError("bản ghi vượt quá block")
        key = key[:shared] + block[pos:pos + non_shared]
        pos += non_shared
        value = block[pos:pos + value_len]
        pos += value_len
        yield key, value


# ---------------------------------------------------------------- bảng bất biến
def _read_block(path: Path, offset: int, size: int) -> bytes:
    with path.open("rb") as handle:
        handle.seek(offset)
        raw = handle.read(size + BLOCK_TRAILER)
    if len(raw) < size:
        raise LevelDbError("block bị cắt")
    block = raw[:size]
    compression = raw[size] if len(raw) > size else 0
    if compression == 1:
        return snappy_decompress(block)
    if compression == 2:
        raise LevelDbError("block nén zstd chưa hỗ trợ")
    return block


def table_items(path: str | Path) -> Iterator[tuple[bytes, bytes]]:
    """Toàn bộ cặp (khoá, giá trị) trong một tệp .ldb/.sst, theo thứ tự khoá."""
    path = Path(path)
    size = path.stat().st_size
    if size < FOOTER_SIZE:
        raise LevelDbError("tệp quá nhỏ để là SSTable")
    with path.open("rb") as handle:
        handle.seek(size - FOOTER_SIZE)
        footer = handle.read(FOOTER_SIZE)
    if struct.unpack_from("<Q", footer, 40)[0] != TABLE_MAGIC:
        raise LevelDbError("không phải SSTable của LevelDB")
    pos = 0
    _meta_offset, pos = varint(footer, pos)
    _meta_size, pos = varint(footer, pos)
    index_offset, pos = varint(footer, pos)
    index_size, pos = varint(footer, pos)
    index_block = _read_block(path, index_offset, index_size)
    for _key, handle_value in block_entries(index_block):
        offset, hpos = varint(handle_value, 0)
        block_size, hpos = varint(handle_value, hpos)
        if block_size <= 0 or block_size > MAX_BLOCK_SIZE:
            continue
        yield from block_entries(_read_block(path, offset, block_size))


# ---------------------------------------------------------------- nhật ký
def log_records(path: str | Path) -> Iterator[tuple[int, bytes, bytes | None]]:
    """Các thao tác trong write-ahead log: (sequence, khoá, giá trị|None nếu xoá)."""
    path = Path(path)
    data = path.read_bytes()
    pos = 0
    pending = b""
    while pos + 7 <= len(data):
        _crc, length, kind = struct.unpack_from("<IHB", data, pos)
        pos += 7
        if kind == 0x00 and length == 0:          # phần đệm cuối block
            pos += (LOG_BLOCK_SIZE - pos % LOG_BLOCK_SIZE) % LOG_BLOCK_SIZE
            continue
        if pos + length > len(data):
            break
        record = data[pos:pos + length]
        pos += length
        if kind == 0x01:                          # FULL
            pending = b""
            yield from _batch(record)
        elif kind == 0x02:                        # FIRST
            pending = record
        elif kind == 0x03:                        # MIDDLE
            pending += record
        elif kind == 0x04:                        # LAST
            pending += record
            yield from _batch(pending)
            pending = b""
        pos += (LOG_BLOCK_SIZE - pos % LOG_BLOCK_SIZE) % LOG_BLOCK_SIZE if LOG_BLOCK_SIZE - pos % LOG_BLOCK_SIZE <= 6 else 0


def _batch(record: bytes) -> Iterator[tuple[int, bytes, bytes | None]]:
    """Tách một WriteBatch thành các thao tác kèm sequence number của từng mục."""
    if len(record) < 12:
        return
    sequence = struct.unpack_from("<Q", record, 0)[0]
    count = struct.unpack_from("<I", record, 8)[0]
    pos = 12
    for index in range(count):
        if pos >= len(record):
            return
        kind = record[pos]
        pos += 1
        key_len, pos = varint(record, pos)
        if pos + key_len > len(record):
            return
        key = record[pos:pos + key_len]
        pos += key_len
        value = None
        if kind == _PUT:
            value_len, pos = varint(record, pos)
            if pos + value_len > len(record):
                return
            value = record[pos:pos + value_len]
            pos += value_len
        elif kind != _DELETE:
            return
        yield sequence + index, key, value


# ---------------------------------------------------------------- duyệt chung
@dataclass(frozen=True)
class Record:
    """Một mục trong LevelDB, kèm nguồn và số thứ tự để biết bản nào mới hơn."""

    key: bytes
    value: bytes | None
    seq: int | None
    deleted: bool
    source: str
    kind: str                       # "log" | "table"


def iter_records(path: str | Path, *, kind: str | None = None) -> Iterator[Record]:
    """Duyệt mọi mục của một tệp .log/.ldb/.sst; tự nhận loại nếu `kind` bỏ trống."""
    path = Path(path)
    name = path.name.lower()
    source = str(path)
    if kind is None:
        kind = "log" if name.endswith(".log") else "table"
    if kind == "log":
        for seq, key, value in log_records(path):
            yield Record(key, value, seq, value is None, source, "log")
        return
    for key, value in table_items(path):
        yield Record(key, value, None, False, source, "table")


# ---------------------------------------------------------------- Local Storage
_ORIGIN_RE = re.compile(r"^(?P<scheme>[a-z][a-z0-9+.-]*)://(?P<host>[^\x00]+)$", re.IGNORECASE)


def split_local_storage_key(raw: bytes) -> tuple[str, str]:
    """Tách khoá Local Storage của Chromium thành (origin, tên khoá).

    Khoá có dạng `_<origin>\x00<tên>` (một số bản dùng thêm `\x01` trước tên); không nhận dạng được
    thì trả về ("", chuỗi latin-1) để vẫn giữ nguyên dữ liệu cho người đọc.
    """
    text = raw.decode("latin-1")
    if text.startswith("_"):
        text = text[1:]
    origin, sep, name = text.partition("\x00")
    if sep and name.startswith("\x01"):
        name = name[1:]
    if sep and name:
        return origin, name
    return "", text


def decode_value(raw: bytes | None) -> str:
    """Giải giá trị Local Storage: UTF-16LE có tiền tố 0, UTF-8 có tiền tố 1, hoặc UTF-8 thường."""
    if not raw:
        return ""
    if raw[:1] == b"\x00" and len(raw) % 2 == 1:
        try:
            return raw[1:].decode("utf-16-le")
        except UnicodeDecodeError:
            pass
    if raw[:1] == b"\x01":
        try:
            return raw[1:].decode("utf-8")
        except UnicodeDecodeError:
            pass
    try:
        return raw.decode("utf-8")
    except UnicodeDecodeError:
        try:
            return raw.decode("utf-16-le")
        except UnicodeDecodeError:
            return raw.decode("latin-1")


TOKEN_RE = re.compile(r"token|cookie|auth|session|secret|passw|otp|api_?key", re.IGNORECASE)


def _credential_like(value: str) -> bool:
    text = value.strip()
    if not 8 <= len(text) <= 4096 or " " in text:
        return False
    good = sum(1 for char in text if char.isalnum() or char in "-_.~+/=")
    return good / len(text) > 0.9


def classify(key_name: str, value: str) -> str:
    """Xếp loại nhanh để giao diện lọc: token, json, url, text, empty.

    Tên khoá chỉ là gợi ý. Giá trị phải trông như chuỗi xác thực thì mới xếp vào token, nhờ vậy khoá
    kiểu CleanSession...cleanTs (mốc thời gian plist) không bị báo nhầm.
    """
    if not value:
        return "empty"
    if TOKEN_RE.search(key_name or "") and _credential_like(value):
        return "token"
    stripped = value.lstrip()
    if stripped[:1] in "{[" and stripped[-1:] in "}]":
        return "json"
    if stripped.startswith(("http://", "https://")):
        return "url"
    return "text"


__all__ = [
    "LevelDbError", "Record", "block_entries", "classify", "decode_value", "iter_records",
    "log_records", "snappy_decompress", "split_local_storage_key", "table_items", "varint",
]
