"""Các hàm đọc định dạng file SQLite ở mức thấp: varint, bản ghi, trang b-tree lá của bảng.

Phục vụ phục hồi dữ liệu đã xóa: ngoài các cell còn nguyên, còn dò (carve) bản ghi trong
vùng freeblock và vùng chưa cấp phát của trang. Tham chiếu: https://www.sqlite.org/fileformat2.html
"""
from __future__ import annotations

import re
import struct
from collections.abc import Callable, Iterator
from dataclasses import dataclass

LEAF_TABLE_PAGE = 0x0D
INTERIOR_TABLE_PAGE = 0x05
TS_MIN_MS = 1_199_145_600_000   # 2008-01-01
TS_MAX_MS = 4_102_444_800_000   # 2100-01-01

# Mili-giây epoch hợp lệ (>= 2008) cần 41 bit nên luôn được lưu bằng serial type 5 (6 byte) hoặc 6 (8 byte)
TS_SERIAL_TYPES = (5, 6)
_NONZERO = re.compile(rb"[^\x00]")
_FIXED = {0: 0, 1: 1, 2: 2, 3: 3, 4: 4, 5: 6, 6: 8, 7: 8, 8: 0, 9: 0}


def read_varint(buf: bytes, pos: int) -> tuple[int, int]:
    result = 0
    for i in range(8):
        b = buf[pos + i]
        result = (result << 7) | (b & 0x7F)
        if b < 0x80:
            return result, pos + i + 1
    return (result << 8) | buf[pos + 8], pos + 9


def serial_size(t: int) -> int:
    if t in _FIXED:
        return _FIXED[t]
    if t >= 12:
        return (t - 12) // 2 if t % 2 == 0 else (t - 13) // 2
    raise ValueError(f"serial type không hợp lệ: {t}")


def decode_value(t: int, data: bytes, enc: int):
    if t == 0:
        return None
    if t in (1, 2, 3, 4, 5, 6):
        return int.from_bytes(data, "big", signed=True)
    if t == 7:
        return struct.unpack(">d", data)[0]
    if t == 8:
        return 0
    if t == 9:
        return 1
    if t >= 12 and t % 2 == 0:
        return bytes(data)
    codec = {1: "utf-8", 2: "utf-16-le", 3: "utf-16-be"}.get(enc, "utf-8")
    return data.decode(codec, "replace")


@dataclass
class TableSpec:
    """Mô tả bảng cần phục hồi (lấy từ PRAGMA table_info).

    ts_index=None: bảng không có cột thời gian (vd. danh bạ) - khi đó key_index là cột định danh
    (uid) và phải giải mã ra số dương, thay cho phép kiểm tra mốc thời gian.
    """
    columns: list[str]
    ts_index: int | None
    rowid_alias: int | None = None
    key_index: int | None = None

    @property
    def ncols(self) -> int:
        return len(self.columns)

    @property
    def min_hs(self) -> int:
        return 2 if self.ts_index is None else self.ts_index + 2

    @property
    def max_hs(self) -> int:
        return min(127, 1 + 3 * self.ncols)

    def plausible(self, values: list) -> bool:
        """Chống nhận nhầm dữ liệu của bảng khác: số cột hợp lý; cột thời gian là mili-giây hợp lệ
        hoặc (bảng không có thời gian) cột khóa là số dương."""
        if not (0 < len(values) <= self.ncols):
            return False
        if self.ts_index is not None:
            if self.ts_index >= len(values):
                return False
            v = values[self.ts_index]
            if not (isinstance(v, int) and not isinstance(v, bool) and TS_MIN_MS <= v < TS_MAX_MS):
                return False
        if self.key_index is not None:
            if self.key_index >= len(values):
                return False
            k = values[self.key_index]
            if isinstance(k, bytes):
                k = k.decode("utf-8", "ignore")
            if isinstance(k, bool):
                return False
            if isinstance(k, int):
                if k <= 0:
                    return False
            elif isinstance(k, str):
                if not k.strip().isdigit():
                    return False
            else:
                return False
        return True


def parse_record(buf: bytes, pos: int, limit: int, enc: int) -> tuple[list, int]:
    hs, p = read_varint(buf, pos)
    if hs < 1 or pos + hs > limit:
        raise ValueError("header size")
    types = []
    while p < pos + hs:
        t, p = read_varint(buf, p)
        types.append(t)
    if p != pos + hs:
        raise ValueError("header length")
    body, values = pos + hs, []
    for t in types:
        sz = serial_size(t)
        if body + sz > limit:
            raise ValueError("body overflow")
        values.append(decode_value(t, buf[body:body + sz], enc))
        body += sz
    return values, body


@dataclass
class Cell:
    values: list
    rowid: int


def parse_leaf_cell(page: bytes, off: int, usable: int, enc: int,
                    overflow: Callable[[int], bytes | None]) -> Cell | None:
    plen, p = read_varint(page, off)
    rowid, p = read_varint(page, p)
    x = usable - 35
    if plen <= x:
        local = plen
    else:
        m = ((usable - 12) * 32 // 255) - 23
        k = m + ((plen - m) % (usable - 4))
        local = k if k <= x else m
    if p + local > len(page):
        return None
    payload = page[p:p + local]
    if plen > local:  # nội dung dài tràn sang overflow page
        if p + local + 4 > len(page):
            return None
        nxt = int.from_bytes(page[p + local:p + local + 4], "big")
        data, remaining, hops = bytearray(payload), plen - local, 0
        while remaining > 0 and nxt and hops < 100_000:
            pb = overflow(nxt)
            if pb is None or len(pb) < usable:
                return None
            take = min(remaining, usable - 4)
            data += pb[4:4 + take]
            remaining -= take
            nxt = int.from_bytes(pb[:4], "big")
            hops += 1
        if remaining > 0:
            return None
        payload = bytes(data)
    values, _ = parse_record(payload, 0, len(payload), enc)
    return Cell(values, rowid)


def _decode_body(buf: bytes, body: int, limit: int, types: list[int], spec: TableSpec, enc: int):
    if not (0 < len(types) <= spec.ncols):
        return None
    if spec.ts_index is not None and (len(types) <= spec.ts_index
                                      or types[spec.ts_index] not in TS_SERIAL_TYPES):
        return None
    end = body
    for t in types:
        end += serial_size(t)
        if end > limit:
            return None
    values, pos = [], body
    for t in types:
        sz = serial_size(t)
        values.append(decode_value(t, buf[pos:pos + sz], enc))
        pos += sz
    return (values, end) if spec.plausible(values) else None


def try_record(buf: bytes, p: int, limit: int, spec: TableSpec, enc: int):
    """Header bình thường bắt đầu tại p -> (values, độ dài) hoặc None."""
    try:
        hs = buf[p]
        if hs < spec.min_hs or hs > spec.max_hs or p + hs > limit:
            return None
        types, q = [], p + 1
        while q < p + hs:
            t, q = read_varint(buf, q)
            types.append(t)
        if q != p + hs:
            return None
        res = _decode_body(buf, p + hs, limit, types, spec, enc)
        return (res[0], res[1] - p) if res else None
    except (IndexError, ValueError, struct.error):
        return None


# Kiểu serial thường gặp của cột số nguyên đầu tiên (1/2/3/4/5/6 byte, hằng 0, hằng 1, NULL)
_FIRST_TYPES = (1, 8, 9, 2, 3, 0, 4, 5, 6)


def _headless(buf: bytes, q: int, limit: int, spec: TableSpec, enc: int, known: list[int]):
    """Dãy serial type bắt đầu tại q; `known` là các serial type đầu đã bị mất và được giả định.
    Kiểm tra kiểu của cột thời gian NGAY khi đọc tới nó để loại phần lớn vị trí sai chỉ sau vài thao tác."""
    try:
        types, pos, ts_i = list(known), q, spec.ts_index
        while len(types) < spec.ncols:
            b = buf[pos]
            if b < 0x80:
                t, pos = b, pos + 1
            else:
                t, pos = read_varint(buf, pos)
            if t == 10 or t == 11:
                return None
            types.append(t)
            if ts_i is not None and len(types) - 1 == ts_i and t not in TS_SERIAL_TYPES:
                return None
        res = _decode_body(buf, pos, limit, types, spec, enc)
        return (res[0], res[1] - q) if res else None
    except (IndexError, ValueError, struct.error):
        return None


def try_headless(buf: bytes, q: int, limit: int, spec: TableSpec, enc: int):
    """Khi cell bị freeblock ghi đè 4 byte đầu, header của bản ghi có thể mất:
    (1) mất byte header-size; (2) mất cả header-size và serial type của cột đầu (dòng ngắn).
    Cột thời gian phải giải mã ra mili-giây hợp lệ nên rất ít khi nhận nhầm."""
    got = _headless(buf, q, limit, spec, enc, [])
    if got is None and (spec.ts_index is None or spec.ts_index >= 1):
        for t0 in _FIRST_TYPES:
            got = _headless(buf, q, limit, spec, enc, [t0])
            if got:
                break
    return got


def _cell_values(cell: Cell, spec: TableSpec) -> list:
    """INTEGER PRIMARY KEY được lưu là NULL trong record; thay bằng rowid để kiểm tra hợp lệ."""
    values = list(cell.values)
    if (spec.rowid_alias is not None and spec.rowid_alias < len(values)
            and values[spec.rowid_alias] is None):
        values[spec.rowid_alias] = cell.rowid
    return values


def scan_freed_leaf_page(page: bytes, spec: TableSpec, usable: int, enc: int,
                        overflow: Callable[[int], bytes | None]) -> Iterator[tuple[list, int | None, str]]:
    """Dò trang lá bảng đã bị trả về freelist và 8 byte đầu bị ghi đè.

    Khi DROP TABLE, SQLite ghi đè 8 byte đầu của trang (con trỏ trunk/kế tiếp) nhưng mảng con trỏ cell
    ở offset 8 thường còn nguyên. Không có số cell nên đọc lần lượt từng con trỏ 2 byte cho tới khi gặp
    giá trị không thể là offset hợp lệ.
    """
    if len(page) < 16 or page[0] == LEAF_TABLE_PAGE:
        return
    for i in range(8, len(page) - 1, 2):
        off = _u16(page, i)
        if off < 12 or off >= len(page) - 3:
            break
        try:
            cell = parse_leaf_cell(page, off, usable, enc, overflow)
        except (IndexError, ValueError, struct.error):
            continue
        if cell:
            values = _cell_values(cell, spec)
            if spec.plausible(values):
                yield values, cell.rowid, "cell"


def carve_region(buf: bytes, a: int, b: int, kind: str, spec: TableSpec, enc: int) -> Iterator[list]:
    """Dò bản ghi trong [a, b). Bỏ qua các đoạn byte 0 (vùng đã bị secure_delete ghi đè) để chạy nhanh."""
    p = a
    while p < b:
        if buf[p] == 0:
            m = _NONZERO.search(buf, p, b)
            if m is None:
                return
            p = m.start()
        got = try_record(buf, p, b, spec, enc)
        # Chỉ dò "mất header" cho bảng có cột thời gian: 4 byte đầu freeblock luôn bị ghi đè nên với
        # bảng danh bạ (không có cột thời gian) cách dò này hay ghép lệch cột. Bản ghi còn nguyên header
        # vẫn được try_record nhận ở đúng vị trí của nó.
        if got is None and kind == "freeblock" and spec.ts_index is not None:
            got = try_headless(buf, p, b, spec, enc)
        if got is None:
            p += 1
            continue
        yield got[0]
        p += max(got[1], 1)


def _u16(page: bytes, off: int) -> int:
    return (page[off] << 8) | page[off + 1]


def scan_leaf_page(page: bytes, spec: TableSpec, usable: int, enc: int,
                   overflow: Callable[[int], bytes | None],
                   carve_freeblocks: bool = True, header_offset: int = 0) -> Iterator[tuple[list, int | None, str]]:
    """Sinh (values, rowid|None, vùng) với vùng: 'cell' | 'freeblock' | 'unallocated'.

    header_offset=100 dùng cho trang 1 (phần đầu là header của database, không phải b-tree).
    Mọi offset cell/freeblock vẫn tính từ đầu trang theo định dạng SQLite.
    """
    if header_offset + 8 > len(page) or page[header_offset] != LEAF_TABLE_PAGE:
        return
    ncells, content = _u16(page, header_offset + 3), _u16(page, header_offset + 5) or 65536
    ptr_end = header_offset + 8 + 2 * ncells
    if ptr_end > len(page):
        return
    for i in range(ncells):
        off = _u16(page, header_offset + 8 + 2 * i)
        if off < ptr_end or off >= len(page) - 3:
            continue
        try:
            cell = parse_leaf_cell(page, off, usable, enc, overflow)
        except (IndexError, ValueError, struct.error):
            continue
        if cell:
            values = _cell_values(cell, spec)
            if spec.plausible(values):
                yield values, cell.rowid, "cell"

    regions = []
    if min(content, len(page)) > ptr_end:
        regions.append((ptr_end, min(content, len(page)), "unallocated"))
    fb, seen = _u16(page, header_offset + 1), set()
    while fb and fb not in seen and fb + 4 <= len(page):
        seen.add(fb)
        size = _u16(page, fb + 2)
        if size < 4:
            break
        if carve_freeblocks:
            regions.append((fb, min(fb + size, len(page)), "freeblock"))
        fb = _u16(page, fb)
    for a, b, kind in regions:
        for values in carve_region(page, a, b, kind, spec, enc):
            yield values, None, kind


def btree_leaf_pages(read_page: Callable[[int], bytes | None], root: int,
                     max_pages: int = 100_000) -> set[int]:
    """Số hiệu các trang LÁ của cây b-tree bảng có trang gốc ``root``.

    Phục hồi phải giới hạn phạm vi dò theo cây của đúng bảng: nếu quét mọi trang lá trong
    file, trang của bảng khác (cùng số cột) bị giải mã thành dòng của bảng đang xét và sinh
    bản ghi "đã xóa" không có thật. Trả về tập rỗng nếu không đi được (trang gốc hỏng, không
    phải b-tree bảng, hoặc bảng WITHOUT ROWID có trang lá kiểu chỉ mục).
    """
    leaves: set[int] = set()
    seen: set[int] = set()
    stack = [root]
    while stack and len(seen) < max_pages:
        pgno = stack.pop()
        if pgno <= 0 or pgno in seen:
            continue
        seen.add(pgno)
        page = read_page(pgno)
        if not page:
            continue
        kind = page[0]
        if kind == LEAF_TABLE_PAGE:
            leaves.add(pgno)
            continue
        if kind != INTERIOR_TABLE_PAGE or len(page) < 12:
            continue
        ncell = int.from_bytes(page[3:5], "big")
        stack.append(int.from_bytes(page[8:12], "big"))      # con phải nhất
        # Mảng con trỏ cell: mỗi ô 2 byte, trỏ tới cell bắt đầu bằng 4 byte số trang con.
        ptr = 12
        for _ in range(ncell):
            if ptr + 2 > len(page):
                break
            off = int.from_bytes(page[ptr:ptr + 2], "big")
            if off + 4 <= len(page):
                stack.append(int.from_bytes(page[off:off + 4], "big"))
            ptr += 2
    return leaves

