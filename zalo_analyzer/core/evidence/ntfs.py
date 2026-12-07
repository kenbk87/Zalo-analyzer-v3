"""Đọc tối thiểu hệ thống tệp NTFS (chỉ đọc) để lấy tệp từ ảnh ổ cứng thô.

Mục đích: giám định Zalo Desktop thường bắt đầu từ ảnh ổ cứng (.dd/.img/.raw) chứ
không phải thư mục đã trích xuất. Module này đọc bảng MFT để liệt kê tệp
(đường dẫn, kích thước, các cụm dữ liệu) và đọc nội dung theo khối — không ghi
vào ảnh, không cần thư viện ngoài.

Phạm vi: NTFS tiêu chuẩn; bỏ qua tệp nén NTFS/EFS; không dựng lại tệp đã xóa
(bản ghi MFT chưa cấp phát bị bỏ qua). Ảnh E01 đọc trực tiếp qua `ewf.EwfImage`
(truyền `stream=`), không cần chuyển sang raw.
"""
from __future__ import annotations

import struct
from collections.abc import Callable, Iterator
from dataclasses import dataclass, field
from pathlib import Path

NTFS_SIGNATURE = b"NTFS    "
_RECORD_SIG = b"FILE"
_ATTR_END = 0xFFFFFFFF
_ATTR_FILE_NAME = 0x30
_ATTR_DATA = 0x80
_FLAG_IN_USE = 0x01
# Kiểu tên trong FILE_NAME: 1 = Win32 (tên dài), 3 = Win32+DOS, 0 = POSIX, 2 = DOS (8.3)
_NAME_RANK = {3: 3, 1: 2, 0: 1, 2: 0}
_FLAG_DIRECTORY = 0x02
_READ_CHUNK = 4 * 1024 * 1024
_MAX_RECORDS = 400_000          # chặn trần khi ảnh có MFT khổng lồ


class NtfsError(ValueError):
    """Ảnh không phải NTFS hoặc bản ghi MFT không đọc được."""


@dataclass(frozen=True)
class Geometry:
    cluster_size: int
    record_size: int
    mft_offset: int


def read_geometry(stream) -> Geometry | None:
    """Đọc boot sector NTFS; None nếu ảnh không phải NTFS."""
    stream.seek(0)
    head = stream.read(512)
    if len(head) < 512 or head[3:11] != NTFS_SIGNATURE:
        return None
    bytes_per_sector = struct.unpack_from("<H", head, 11)[0]
    sectors_per_cluster = head[13]
    if bytes_per_sector < 256 or sectors_per_cluster == 0:
        return None
    cluster_size = bytes_per_sector * sectors_per_cluster
    mft_lcn = struct.unpack_from("<Q", head, 48)[0]
    per_record = struct.unpack_from("<b", head, 64)[0]
    record_size = cluster_size * per_record if per_record > 0 else 1 << (-per_record)
    if record_size < 512 or record_size > 4096 or mft_lcn == 0:
        return None
    return Geometry(cluster_size, record_size, mft_lcn * cluster_size)


def _apply_fixup(record: bytes) -> bytes:
    """Khôi phục 2 byte cuối mỗi sector từ bảng USA (update sequence array)."""
    usa_off, usa_count = struct.unpack_from("<HH", record, 4)
    if usa_count < 2 or usa_off + 2 * usa_count > len(record):
        raise NtfsError("Bản ghi MFT thiếu bảng fixup")
    signature = record[usa_off:usa_off + 2]
    data = bytearray(record)
    for i in range(1, usa_count):
        pos = i * 512 - 2
        if pos + 2 > len(data):
            break
        if data[pos:pos + 2] != signature:
            raise NtfsError("Sai fixup trong bản ghi MFT")
        data[pos:pos + 2] = record[usa_off + 2 * i:usa_off + 2 * i + 2]
    return bytes(data)


def _parse_runs(data: bytes) -> list[tuple[int, int]]:
    """Giải runlist: danh sách (cụm logic, số cụm); -1 là khoảng trống (sparse)."""
    runs: list[tuple[int, int]] = []
    pos = 0
    lcn = 0
    while pos < len(data):
        header = data[pos]
        pos += 1
        if header == 0:
            break
        len_size = header & 0x0F
        off_size = header >> 4
        if len_size == 0 or pos + len_size + off_size > len(data):
            break
        length = int.from_bytes(data[pos:pos + len_size], "little")
        pos += len_size
        if off_size == 0:
            runs.append((-1, length))
            continue
        delta = int.from_bytes(data[pos:pos + off_size], "little", signed=True)
        pos += off_size
        lcn += delta
        runs.append((lcn, length))
    return runs


@dataclass
class Attribute:
    type: int
    non_resident: bool
    runs: list[tuple[int, int]] = field(default_factory=list)
    size: int = 0
    value: bytes = b""


def _parse_attributes(record: bytes) -> Iterator[Attribute]:
    offset = struct.unpack_from("<H", record, 20)[0]
    while offset + 8 <= len(record):
        atype, length = struct.unpack_from("<II", record, offset)
        if atype == _ATTR_END or length < 8 or offset + length > len(record):
            return
        if record[offset + 8]:
            run_off = struct.unpack_from("<H", record, offset + 32)[0]
            size = struct.unpack_from("<Q", record, offset + 48)[0]
            runs = _parse_runs(record[offset + run_off:offset + length]) if run_off else []
            yield Attribute(atype, True, runs, size)
        else:
            vlen = struct.unpack_from("<I", record, offset + 16)[0]
            voff = struct.unpack_from("<H", record, offset + 20)[0]
            start = offset + voff
            yield Attribute(atype, False, [], vlen, record[start:start + vlen])
        offset += length


def _file_name_value(value: bytes) -> tuple[str, int, int]:
    """(tên tệp, tham chiếu thư mục cha, kiểu tên) trong thuộc tính FILE_NAME."""
    if len(value) < 66:
        return "", 0, 2
    parent = struct.unpack_from("<Q", value, 0)[0] & 0x0000FFFFFFFFFFFF
    name_len = value[64]
    namespace = value[65]
    raw = value[66:66 + 2 * name_len]
    return raw.decode("utf-16-le", "replace"), parent, namespace


@dataclass
class Entry:
    """Một tệp trong ảnh: đường dẫn, kích thước và vị trí dữ liệu."""

    index: int
    name: str
    parent: int
    is_dir: bool
    size: int = 0
    runs: list[tuple[int, int]] = field(default_factory=list)
    resident: bytes = b""
    path: str = ""


class NtfsImage:
    """Ảnh NTFS: liệt kê tệp trong MFT và đọc nội dung theo cụm dữ liệu."""

    def __init__(self, path: str | Path, stream=None) -> None:
        """Mở ảnh NTFS. `stream` cho phép đọc qua lớp khác (ảnh EWF); NtfsImage sẽ đóng nó."""
        self.path = Path(path)
        self._file = stream if stream is not None else self.path.open("rb")
        geometry = read_geometry(self._file)
        if geometry is None:
            self.close()
            raise NtfsError("Ảnh không có hệ thống tệp NTFS hợp lệ")
        self.geometry = geometry
        self.entries: dict[int, Entry] = {}
        self._mft_runs, self._mft_size = self._read_mft_attr()
        self._scan()

    def __enter__(self) -> NtfsImage:
        return self

    def __exit__(self, *exc: object) -> None:
        self.close()

    def close(self) -> None:
        if not getattr(self._file, "closed", False):
            self._file.close()

    def _read_record(self, offset: int) -> bytes:
        size = self.geometry.record_size
        self._file.seek(offset)
        raw = self._file.read(size)
        if len(raw) != size or raw[:4] != _RECORD_SIG:
            raise NtfsError("Bản ghi MFT không hợp lệ")
        return _apply_fixup(raw)

    def _read_mft_attr(self) -> tuple[list[tuple[int, int]], int]:
        record = self._read_record(self.geometry.mft_offset)
        for attr in _parse_attributes(record):
            if attr.type == _ATTR_DATA and attr.non_resident:
                return attr.runs, attr.size
        raise NtfsError("Không đọc được bảng MFT của ảnh")

    def _scan(self) -> None:
        record_size = self.geometry.record_size
        clusters = self.geometry.cluster_size
        remaining = min(self._mft_size // record_size, _MAX_RECORDS)
        index = 0
        for lcn, count in self._mft_runs:
            if remaining <= 0:
                break
            span = count * clusters
            if lcn < 0:
                skip = span // record_size
                index += skip
                remaining -= skip
                continue
            self._file.seek(lcn * clusters)
            left = span
            while left >= record_size and remaining > 0:
                block = self._file.read(record_size)
                left -= record_size
                remaining -= 1
                current = index
                index += 1
                if len(block) != record_size or block[:4] != _RECORD_SIG:
                    continue
                try:
                    record = _apply_fixup(block)
                except NtfsError:
                    continue
                entry = self._entry(current, record)
                if entry is not None:
                    self.entries[current] = entry
        self._resolve_paths()

    def _entry(self, index: int, record: bytes) -> Entry | None:
        flags = struct.unpack_from("<H", record, 22)[0]
        if not flags & _FLAG_IN_USE:
            return None
        name, parent = "", 0
        best = -1
        data: Attribute | None = None
        for attr in _parse_attributes(record):
            if attr.type == _ATTR_FILE_NAME:            # tên dài (Win32) đứng trước tên 8.3 (DOS)
                candidate, candidate_parent, namespace = _file_name_value(attr.value)
                rank = _NAME_RANK.get(namespace, 0)
                if candidate and rank > best:
                    name, parent, best = candidate, candidate_parent, rank
            elif attr.type == _ATTR_DATA and data is None:
                data = attr
        if not name:
            return None
        entry = Entry(index, name, parent, bool(flags & _FLAG_DIRECTORY))
        if data is not None and not entry.is_dir:
            entry.size = data.size or len(data.value)
            if data.non_resident:
                entry.runs = data.runs
            else:
                entry.resident = data.value
        return entry

    def _resolve_paths(self) -> None:
        cache: dict[int, str] = {}

        def path_of(index: int, depth: int = 0) -> str:
            if index in cache:
                return cache[index]
            entry = self.entries.get(index)
            if entry is None or depth > 32:
                return ""
            parent = path_of(entry.parent, depth + 1) if entry.parent != index else ""
            full = parent + "\\" + entry.name if parent else entry.name
            cache[index] = full
            return full

        for index, entry in self.entries.items():
            entry.path = path_of(index)

    def _range_offsets(self, entry: Entry) -> Iterator[tuple[int, int]]:
        """(vị trí trong ảnh, số byte) cho từng cụm dữ liệu của tệp."""
        clusters = self.geometry.cluster_size
        left = entry.size
        for lcn, count in entry.runs:
            if left <= 0:
                break
            chunk = min(left, count * clusters)
            if lcn >= 0:
                yield lcn * clusters, chunk
            left -= chunk

    def iter_bytes(self, entry: Entry, limit: int | None = None) -> Iterator[bytes]:
        """Đọc nội dung tệp theo khối (không nạp cả tệp vào RAM)."""
        if entry.resident:
            data = entry.resident if limit is None else entry.resident[:limit]
            if data:
                yield data
            return
        left = entry.size if limit is None else min(entry.size, limit)
        for offset, length in self._range_offsets(entry):
            if left <= 0:
                break
            length = min(length, left)
            self._file.seek(offset)
            while length > 0:
                data = self._file.read(min(_READ_CHUNK, length))
                if not data:
                    return
                length -= len(data)
                left -= len(data)
                yield data

    def read_head(self, entry: Entry, size: int = 4096) -> bytes:
        return b"".join(self.iter_bytes(entry, limit=size))

    def copy_to(
        self, entry: Entry, dst: str | Path, stop: Callable[[], bool] | None = None
    ) -> int:
        """Ghi nội dung tệp ra `dst`; trả về số byte đã ghi (0 nếu bị dừng)."""
        target = Path(dst)
        if stop is not None and stop():
            return 0
        target.parent.mkdir(parents=True, exist_ok=True)
        written = 0
        with target.open("wb") as out:
            for block in self.iter_bytes(entry):
                if stop is not None and stop():
                    break
                out.write(block)
                written += len(block)
        if written < entry.size:                 # bị dừng giữa đường: không giữ tệp dở
            target.unlink(missing_ok=True)
            return 0
        return written

    def files(self) -> Iterator[Entry]:
        for entry in self.entries.values():
            if not entry.is_dir and entry.size > 0:
                yield entry

    def find(self, predicate: Callable[[Entry], bool]) -> list[Entry]:
        return [entry for entry in self.files() if predicate(entry)]
