"""Đọc ảnh E01/Ex01 (Expert Witness Format, EWF1) trực tiếp — không cần thư viện ngoài.

Ảnh EnCase là dãy tệp phân đoạn (E01, E02, …) chứa dữ liệu ổ cứng chia thành "chunk"
(thường 64 sector = 32 KiB) và nén zlib. Mỗi tệp gồm 13 byte header rồi các "section":
section `sectors` chứa chunk, section `table` chứa bảng vị trí các chunk, section `volume`
cho biết số chunk và kích thước chunk. Module này chỉ đọc những section cần cho việc đọc
dữ liệu và giải nén từng chunk theo yêu cầu (có bộ nhớ đệm vài chunk), nên mở được ảnh vài
trăm GB mà chỉ tốn vài chục MB bộ nhớ.

Định dạng theo đặc tả của libyal (libewf):
  * file header 13 byte: chữ ký 8 | fields_start 1 | số phân đoạn (u16) 2 | fields_end 2
  * section descriptor 76 byte: loại 16 | offset section kế (u64) 8 | kích thước (u64) 8 |
    phần đệm 40 | checksum 4
  * section `volume`: số chunk (u32, byte 4), sector mỗi chunk (u32, 8), byte mỗi sector (u32, 12)
  * section `table`: số mục (u32, 0 — gồm cả mục kết thúc), base offset (u64, 8), rồi các mục u32

Bit cao nhất của mục bảng báo chunk được nén; chunk không nén có thêm 4 byte checksum ở cuối.
Vị trí chunk = base offset + mục bảng. Một số công cụ ghi offset tuyệt đối thay vì tương đối,
nên reader thử lần lượt các cách hiểu và chọn cách đọc được chunk đầu tiên.
"""
from __future__ import annotations

import contextlib
import re
import struct
import zlib
from collections import OrderedDict
from dataclasses import dataclass
from pathlib import Path

EWF_SIGNATURE = b"EVF\x09\x0d\x0a\xff\x00"
FILE_HEADER_SIZE = 13
SECTION_DESCRIPTOR_SIZE = 76
TABLE_HEADER_SIZE = 24
_COMPRESSED_FLAG = 0x80000000
_DEFAULT_CHUNK_SIZE = 64 * 512
_CACHE_CHUNKS = 8
_READ_BUFFER = 256 * 1024                # đệm đọc mỗi phân đoạn: quét tuần tự bớt hẳn syscall
_MAX_TABLE_ENTRIES = 1 << 22
# EnCase: .E01 … .E99 (số), rồi .EAA … .EZZ, .FAA … (chữ cái base-26) cho ảnh lớn
_SEGMENT_RE = re.compile(
    r"^(?P<base>.+)\.(?P<kind>[E-Z][Xx]?)(?P<number>\d{2,4}|[A-Za-z]{2})$")


class EwfError(ValueError):
    """Tệp không phải EWF hoặc ảnh EWF hỏng, thiếu phân đoạn."""


def is_ewf_image(path: str | Path) -> bool:
    """True nếu tệp mở đầu bằng chữ ký ảnh EWF1 (E01/Ex01)."""
    try:
        with open(path, "rb") as handle:
            head = handle.read(len(EWF_SIGNATURE))
    except OSError:
        return False
    return head == EWF_SIGNATURE


def segment_number(raw: str, series: str = "E") -> int | None:
    """Số thứ tự phân đoạn từ đuôi E01/E99/AA/CG… (`series` là chữ cái dãy: E, F, …)."""
    if raw.isdigit():
        number = int(raw)
        return number or None
    if len(raw) != 2:
        return None
    letters = raw.upper()
    step = ord(series.upper()) - ord("E")
    low, high = ord(letters[0]) - ord("A"), ord(letters[1]) - ord("A")
    if step < 0 or not (0 <= low < 26 and 0 <= high < 26):
        return None
    return 100 + step * 676 + low * 26 + high


def _segment_style(kind: str) -> str:
    """Kiểu đặt tên phân đoạn: "e" (E01…), "ex" (Ex01…) hay "l" (L01…)."""
    lower = kind.lower()
    if lower.endswith("x"):
        return "ex"
    return "l" if lower.startswith("l") else "e"


def segment_paths(path: str | Path) -> list[Path]:
    """Các tệp phân đoạn của cùng một ảnh (disk.E01, disk.E02, … disk.EAA) theo thứ tự."""
    target = Path(path)
    match = _SEGMENT_RE.match(target.name)
    if match is None:
        return [target]
    # cùng ảnh khi chung tên gốc và chung kiểu (E01 / Ex01), khác nhau ở dãy chữ cái E, F…
    style = _segment_style(match.group("kind"))
    found: list[tuple[int, Path]] = []
    try:
        siblings = list(target.parent.iterdir())
    except OSError:
        return [target]
    for sibling in siblings:
        other = _SEGMENT_RE.match(sibling.name)
        if other is None or not sibling.is_file():
            continue
        if other.group("base") != match.group("base"):
            continue
        if _segment_style(other.group("kind")) != style:
            continue
        number = segment_number(other.group("number"), other.group("kind")[0])
        if number is None:
            continue
        found.append((number, sibling))
    found.sort()
    return [item for _number, item in found] or [target]


@dataclass(frozen=True)
class Section:
    """Một section trong tệp phân đoạn."""

    type: str
    offset: int          # vị trí descriptor
    data_offset: int     # vị trí dữ liệu (ngay sau descriptor)
    data_size: int


@dataclass(frozen=True)
class Chunk:
    """Vị trí một chunk dữ liệu trong một tệp phân đoạn."""

    segment: int
    offset: int
    size: int
    compressed: bool


def _section_type(raw: bytes) -> str:
    return raw.split(b"\x00", 1)[0].decode("ascii", "ignore").strip().lower()


def iter_sections(handle, file_size: int):
    """Duyệt các section của một tệp phân đoạn (theo offset section kế, kiểm tra chặt chẽ)."""
    offset = FILE_HEADER_SIZE
    seen = 0
    while offset + SECTION_DESCRIPTOR_SIZE <= file_size and seen < 4096:
        seen += 1
        handle.seek(offset)
        raw = handle.read(SECTION_DESCRIPTOR_SIZE)
        if len(raw) < SECTION_DESCRIPTOR_SIZE:
            return
        next_offset = struct.unpack_from("<Q", raw, 16)[0]
        size = struct.unpack_from("<Q", raw, 24)[0]
        if size < SECTION_DESCRIPTOR_SIZE:
            return
        data_size = min(size, file_size - offset) - SECTION_DESCRIPTOR_SIZE
        yield Section(_section_type(raw[:16]), offset, offset + SECTION_DESCRIPTOR_SIZE, data_size)
        follow = next_offset if offset < next_offset <= file_size else offset + size
        if follow <= offset:
            return
        offset = follow


class EwfImage:
    """Ảnh E01/Ex01 mở như một luồng đọc ngẫu nhiên (`seek`/`read`)."""

    def __init__(self, path: str | Path) -> None:
        self.path = Path(path)
        self.segments = segment_paths(self.path)
        self.warnings: list[str] = []
        self.chunk_size = _DEFAULT_CHUNK_SIZE
        self.number_of_chunks = 0
        self.bad_chunks = 0
        self._chunks: list[Chunk] = []
        self._cache: OrderedDict[int, bytes] = OrderedDict()
        self._handles = []
        self._pos = 0
        try:
            self._handles = [segment.open("rb", buffering=_READ_BUFFER) for segment in self.segments]
            self._parse()
        except Exception:
            self.close()
            raise

    # ------------------------------------------------------------ khởi tạo
    def _parse(self) -> None:
        # (phân đoạn, các mục bảng, base offset, đầu vùng sectors, cuối vùng sectors)
        tables: list[tuple[int, list[int], int, int, int]] = []
        volume: tuple[int, int, int] | None = None
        for index, handle in enumerate(self._handles):
            file_size = self.segments[index].stat().st_size
            handle.seek(0)
            head = handle.read(FILE_HEADER_SIZE)
            if len(head) < FILE_HEADER_SIZE or head[:8] != EWF_SIGNATURE:
                raise EwfError(f"{self.segments[index].name}: không phải tệp EWF1 (sai chữ ký)")
            number = struct.unpack_from("<H", head, 9)[0]
            if number and number != index + 1:
                self.warnings.append(f"Phân đoạn {self.segments[index].name} ghi số {number}")
            sectors: Section | None = None
            for section in iter_sections(handle, file_size):
                if section.type == "volume" and volume is None:
                    handle.seek(section.data_offset)
                    data = handle.read(20)
                    if len(data) >= 20:
                        volume = struct.unpack_from("<III", data, 4)
                elif section.type == "sectors":
                    sectors = section
                elif section.type == "table":
                    table = self._read_table(handle, section)
                    if table is None:
                        continue
                    if sectors is not None:      # bảng mô tả đúng vùng sectors đứng trước nó
                        start = sectors.data_offset
                        end = sectors.data_offset + sectors.data_size
                    else:
                        start = end = section.offset
                    tables.append((index, table[0], table[1], start, end))
                # `table2` là bản sao dự phòng của `table` nên không cần đọc
        if volume is not None:
            count, sectors_per_chunk, bytes_per_sector = volume
            chunk_size = sectors_per_chunk * bytes_per_sector
            if 512 <= chunk_size <= 64 * 1024 * 1024:
                self.chunk_size = chunk_size
            self.number_of_chunks = count
        self._chunks = self._build_chunks(tables)
        if not self._chunks:
            raise EwfError("Ảnh EWF không có bảng chunk đọc được")
        if self.number_of_chunks and len(self._chunks) < self.number_of_chunks:
            missing = self.number_of_chunks - len(self._chunks)
            self.warnings.append(
                f"Ảnh thiếu {missing:,} chunk: chỉ có {len(self._chunks):,}/{self.number_of_chunks:,} "
                "(thiếu tệp phân đoạn .E01, .E02 … hoặc phân đoạn chưa chép hết)")

    @staticmethod
    def _read_table(handle, section: Section) -> tuple[list[int], int] | None:
        handle.seek(section.data_offset)
        header = handle.read(TABLE_HEADER_SIZE)
        if len(header) < TABLE_HEADER_SIZE:
            return None
        count = struct.unpack_from("<I", header, 0)[0]
        base_offset = struct.unpack_from("<Q", header, 8)[0]
        if count < 2 or count > _MAX_TABLE_ENTRIES:
            return None
        raw = handle.read(4 * count)
        if len(raw) < 8:
            return None
        entries = list(struct.unpack_from("<" + "I" * (len(raw) // 4), raw, 0))
        return entries, base_offset

    def _build_chunks(self, tables: list[tuple[int, list[int], int, int, int]]) -> list[Chunk]:
        chunks: list[Chunk] = []
        for segment, entries, base_offset, data_start, data_end in tables:
            base = self._resolve_base(segment, entries, base_offset, data_start)
            positions = [(value & 0x7FFFFFFF) + base for value in entries]
            for i in range(len(positions) - 1):
                start, end = positions[i], positions[i + 1]
                if end <= start:
                    continue
                compressed = bool(entries[i] & _COMPRESSED_FLAG)
                chunks.append(Chunk(segment, start, end - start, compressed))
            if positions and data_end > positions[-1]:
                # FTK/EnCase: mục cuối là vị trí *đầu* chunk cuối, dữ liệu chạy hết vùng sectors
                compressed = bool(entries[-1] & _COMPRESSED_FLAG)
                chunks.append(Chunk(segment, positions[-1], data_end - positions[-1], compressed))
        return chunks

    def _resolve_base(self, segment: int, entries: list[int], base_offset: int,
                      sectors_data: int) -> int:
        """Chọn cách hiểu offset của bảng: tương đối so với vùng chunk, hoặc tuyệt đối."""
        candidates = list(dict.fromkeys((sectors_data + base_offset, base_offset, sectors_data, 0)))
        for base in candidates:                  # chunk đầu thường bắt đầu ngay đầu vùng sectors
            if (entries[0] & 0x7FFFFFFF) + base == sectors_data and self._first_chunk_ok(
                    segment, entries, base):
                return base
        for base in candidates:
            if self._first_chunk_ok(segment, entries, base):
                return base
        self.warnings.append("Không tự kiểm tra được bảng chunk của phân đoạn " + str(segment + 1))
        return sectors_data + base_offset

    def _first_chunk_ok(self, segment: int, entries: list[int], base: int) -> bool:
        if len(entries) < 2:
            return False
        start = (entries[0] & 0x7FFFFFFF) + base
        end = (entries[1] & 0x7FFFFFFF) + base
        handle = self._handles[segment]
        file_size = self.segments[segment].stat().st_size
        if start < 0 or end <= start or end > file_size:
            return False
        size = end - start
        if size > 4 * self.chunk_size:
            return False
        handle.seek(start)
        head = handle.read(min(size, self.chunk_size + 64))
        if entries[0] & _COMPRESSED_FLAG:
            try:                            # giải nén thử: sai offset sẽ không đủ đúng 1 chunk
                raw = zlib.decompressobj().decompress(head, self.chunk_size)
            except zlib.error:
                return False
            return len(raw) == self.chunk_size
        return size >= self.chunk_size

    # ------------------------------------------------------------ đọc dữ liệu
    @property
    def segment_count(self) -> int:
        """Số tệp phân đoạn của ảnh."""
        return len(self.segments)

    @property
    def closed(self) -> bool:
        return not self._handles

    @property
    def size(self) -> int:
        """Kích thước dữ liệu ổ cứng trong ảnh (byte)."""
        return len(self._chunks) * self.chunk_size

    def _chunk_bytes(self, index: int) -> bytes:
        cached = self._cache.get(index)
        if cached is not None:
            self._cache.move_to_end(index)
            return cached
        chunk = self._chunks[index]
        handle = self._handles[chunk.segment]
        if handle.tell() != chunk.offset:    # chunk liền nhau: đọc tiếp, khỏi seek phá bộ đệm
            handle.seek(chunk.offset)
        data = handle.read(chunk.size)
        raw = self._decompress(chunk, data)
        self._cache[index] = raw
        while len(self._cache) > _CACHE_CHUNKS:
            self._cache.popitem(last=False)
        return raw

    def _decompress(self, chunk: Chunk, data: bytes) -> bytes:
        if not chunk.compressed:
            raw = data[:self.chunk_size]
            if len(data) >= self.chunk_size + 4:
                expected = struct.unpack_from("<I", data, self.chunk_size)[0]
                if zlib.crc32(raw) & 0xFFFFFFFF != expected:
                    self.bad_chunks += 1
        else:
            try:
                raw = zlib.decompressobj().decompress(data)
            except zlib.error:
                self.bad_chunks += 1
                raw = b""
        if len(raw) < self.chunk_size:
            raw += bytes(self.chunk_size - len(raw))
        return raw[:self.chunk_size]

    def seek(self, offset: int, whence: int = 0) -> int:
        if whence == 0:
            position = offset
        elif whence == 1:
            position = self._pos + offset
        else:
            position = self.size + offset
        self._pos = max(0, position)
        return self._pos

    def tell(self) -> int:
        return self._pos

    def read(self, size: int = -1) -> bytes:
        remaining = self.size - self._pos
        if remaining <= 0:
            return b""
        if size is None or size < 0 or size > remaining:
            size = remaining
        out = bytearray()
        position = self._pos
        while len(out) < size:
            index, inner = divmod(position, self.chunk_size)
            if index >= len(self._chunks):
                break
            piece = self._chunk_bytes(index)[inner:inner + (size - len(out))]
            if not piece:
                break
            out += piece
            position += len(piece)
        self._pos = position
        return bytes(out)

    def close(self) -> None:
        for handle in self._handles:
            with contextlib.suppress(OSError):
                handle.close()
        self._handles = []
        self._cache.clear()

    def __enter__(self) -> EwfImage:
        return self

    def __exit__(self, *exc: object) -> None:
        self.close()

