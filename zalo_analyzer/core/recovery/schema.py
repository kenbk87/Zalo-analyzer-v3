"""Phát hiện bảng đã bị DROP và dựng lại mô tả cột từ CREATE TABLE cũ.

SQLite không xóa ngay định nghĩa bảng khỏi sqlite_master: sau DROP TABLE, dòng cũ vẫn còn
trong freeblock/unallocated của trang 1, trong khung WAL cũ hoặc trong journal rollback.
Module này đọc các phiên bản trang đó, lấy lại (type, name, rootpage, sql), rồi so với schema
hiện hành. Nhờ vậy có thể phục hồi dữ liệu của một bảng đã biến mất khỏi schema.

Tham khảo ý tưởng từ FQLite và sqlite-forensic; mã dưới đây viết độc lập cho định dạng SQLite.
"""
from __future__ import annotations

import re
import struct
from dataclasses import dataclass
from pathlib import Path

from zalo_analyzer.core.db.sqlite_reader import SQLiteReadError, SQLiteSource
from zalo_analyzer.core.recovery.journal import JournalError, JournalFile
from zalo_analyzer.core.recovery.recover import RecoveryStats, recover_deleted
from zalo_analyzer.core.recovery.sqlite_format import (TableSpec, carve_region, scan_freed_leaf_page,
                                                        scan_leaf_page)
from zalo_analyzer.core.recovery.wal import WalError, WalFile
from zalo_analyzer.core.reporter import NULL_REPORTER, Reporter

_SCHEMA_COLUMNS = ["type", "name", "tbl_name", "rootpage", "sql"]
# rootpage ở vị trí 3 vừa là khóa hợp lệ vừa loại trigger/view (rootpage = 0).
_SCHEMA_SPEC = TableSpec(_SCHEMA_COLUMNS, None, key_index=3)
_REGION_VN = {"cell": "bản ghi", "freeblock": "vùng giải phóng", "unallocated": "vùng trống"}


@dataclass(frozen=True)
class SchemaObject:
    """Một dòng sqlite_master đọc được từ bất kỳ phiên bản trang nào."""
    type: str
    name: str
    tbl_name: str
    rootpage: int
    sql: str
    origin: str


def _as_text(value) -> str:
    if value is None:
        return ""
    if isinstance(value, bytes):
        if b"\x00" in value:
            codec = "utf-16-be" if value[:1] == b"\x00" else "utf-16-le"
            return value.decode(codec, "replace")
        return value.decode("utf-8", "replace")
    return str(value)


def _make_object(values: list, origin: str) -> SchemaObject | None:
    if len(values) != 5:
        return None
    kind = _as_text(values[0]).strip().lower()
    if kind not in ("table", "index", "trigger", "view"):
        return None
    name = _as_text(values[1]).strip()
    tbl_name = _as_text(values[2]).strip()
    try:
        rootpage = int(values[3])
    except (TypeError, ValueError):
        return None
    sql = _as_text(values[4]).strip()
    if not name or rootpage <= 0:
        return None
    if kind == "table":
        if name.lower().startswith("sqlite_") or not sql.upper().startswith("CREATE TABLE"):
            return None
    return SchemaObject(kind, name, tbl_name, rootpage, sql, origin)


def read_schema_page(page: bytes, header_offset: int, usable: int, enc: int,
                     overflow, origin: str) -> list[SchemaObject]:
    """Đọc các dòng sqlite_master trong một trang lá (kể cả freeblock/unallocated)."""
    out: list[SchemaObject] = []
    for values, _rowid, region in scan_leaf_page(page, _SCHEMA_SPEC, usable, enc, overflow,
                                                  header_offset=header_offset):
        obj = _make_object(values, f"{origin}, {_REGION_VN.get(region, region)}")
        if obj is not None:
            out.append(obj)
    return out


def _walk_schema_leaves(page: bytes, header_offset: int, db_page, seen: set[int] | None = None):
    """Đi theo các trang lá của cây sqlite_master (gốc là trang 1)."""
    seen = seen if seen is not None else set()
    if header_offset + 8 > len(page):
        return
    kind = page[header_offset]
    if kind == 0x0D:
        yield page
        return
    if kind != 0x05:
        return
    ncells = int.from_bytes(page[header_offset + 3:header_offset + 5], "big")
    starts = []
    # Trang trong có thêm con trỏ 4 byte tới trang con phải nhất ở ngay sau header.
    if header_offset + 12 <= len(page):
        starts.append(int.from_bytes(page[header_offset + 8:header_offset + 12], "big"))
    for i in range(ncells):
        pos = header_offset + 12 + 2 * i
        if pos + 2 > len(page):
            break
        off = int.from_bytes(page[pos:pos + 2], "big")
        if off + 4 > len(page):
            continue
        starts.append(int.from_bytes(page[off:off + 4], "big"))
    for child in starts:
        if not child or child in seen:
            continue
        seen.add(child)
        child_page = db_page(child)
        if child_page is not None:
            yield from _walk_schema_leaves(child_page, 0, db_page, seen)


def read_freed_schema_page(page: bytes, usable: int, enc: int, overflow, origin: str) -> list[SchemaObject]:
    """Đọc trang sqlite_master đã bị trả về freelist và mất 8 byte header b-tree."""
    out: list[SchemaObject] = []
    for values, _rowid, region in scan_freed_leaf_page(page, _SCHEMA_SPEC, usable, enc, overflow):
        obj = _make_object(values, f"{origin}, {_REGION_VN.get(region, region)}")
        if obj is not None:
            out.append(obj)
    return out


def _header(path: Path) -> tuple[int, int, int] | None:
    try:
        with open(path, "rb") as f:
            head = f.read(100)
    except OSError:
        return None
    if len(head) < 100 or head[:16] != b"SQLite format 3\x00":
        return None
    page_size = struct.unpack(">H", head[16:18])[0] or 65536
    if page_size == 1:
        page_size = 65536
    usable = page_size - head[20]
    if not 0 < usable <= page_size:
        usable = page_size
    return page_size, usable, struct.unpack(">I", head[56:60])[0] or 1


def _current_table_names(path: Path) -> set[str] | None:
    try:
        with SQLiteSource(path) as db:
            return {t.lower() for t in db.tables() if not t.lower().startswith("sqlite_")}
    except (OSError, SQLiteReadError, ValueError):
        return None


def discover_schema_objects(db_path: str | Path) -> list[SchemaObject]:
    """Thu mọi định nghĩa bảng còn dấu trong DB, WAL, journal và freelist."""
    path = Path(db_path)
    meta = _header(path)
    if meta is None:
        return []
    page_size, usable, enc = meta
    found: dict[tuple[str, int, str], SchemaObject] = {}

    def add(objs: list[SchemaObject]) -> None:
        for obj in objs:
            found.setdefault((obj.name.lower(), obj.rootpage, obj.sql), obj)

    with open(path, "rb") as f:
        def db_page(pgno: int) -> bytes | None:
            f.seek((pgno - 1) * page_size)
            data = f.read(page_size)
            return data if len(data) == page_size else None

        page1 = db_page(1)
        if page1 is not None:
            if page1[100] == 0x0D:
                add(read_schema_page(page1, 100, usable, enc, db_page, "DB gốc, trang 1"))
            else:
                for leaf in _walk_schema_leaves(page1, 100, db_page):
                    add(read_schema_page(leaf, 0, usable, enc, db_page,
                                         "DB gốc, trang lá sqlite_master"))

        # Trang 1 có thể là trang trong (0x05); khi đó các dòng schema nằm ở trang lá.
        # Quét các trang freelist vì sau DROP TABLE, trang lá của sqlite_master có thể đã bị trả về đó.
        try:
            with open(path, "rb") as fh:
                head = fh.read(100)
            trunk = struct.unpack(">I", head[32:36])[0]
            seen: set[int] = set()
            while trunk and trunk not in seen:
                seen.add(trunk)
                page = db_page(trunk)
                if page is None:
                    break
                leaves = min(int.from_bytes(page[4:8], "big"), (len(page) - 8) // 4)
                begin = 8 + 4 * leaves
                add(read_freed_schema_page(page, usable, enc, db_page,
                                           f"DB gốc, trang {trunk} (freelist)"))
                for values in carve_region(page, begin, len(page), "freeblock", _SCHEMA_SPEC, enc):
                    obj = _make_object(values, f"DB gốc, trang {trunk} (freelist), vùng còn lại")
                    if obj is not None:
                        add([obj])
                for i in range(leaves):
                    leaf = int.from_bytes(page[8 + 4 * i:12 + 4 * i], "big")
                    if leaf and leaf not in seen:
                        leaf_page = db_page(leaf)
                        if leaf_page is not None:
                            if leaf_page[0] == 0x0D:
                                add(read_schema_page(leaf_page, 0, usable, enc, db_page,
                                                     f"DB gốc, trang {leaf} (freelist)"))
                            else:
                                add(read_freed_schema_page(leaf_page, usable, enc, db_page,
                                                           f"DB gốc, trang {leaf} (freelist)"))
                trunk = int.from_bytes(page[0:4], "big")
        except (OSError, struct.error):
            pass

        wal_path = path.with_name(path.name + "-wal")
        if wal_path.is_file() and wal_path.stat().st_size > 32:
            try:
                wal = WalFile(wal_path)
                if wal.page_size == page_size:
                    frames = wal.frames()
                    latest = {fr.page_number: fr.data_offset for fr in frames}
                    with open(wal_path, "rb") as wf:
                        def wal_page(pgno: int) -> bytes | None:
                            off = latest.get(pgno)
                            if off is None:
                                return db_page(pgno)
                            wf.seek(off)
                            data = wf.read(page_size)
                            return data if len(data) == page_size else None

                        for fr in frames:
                            wf.seek(fr.data_offset)
                            first = wf.read(1)
                            if len(first) != 1:
                                continue
                            if fr.page_number != 1 and first != b"\x0d":
                                continue
                            page = first + wf.read(page_size - 1)
                            if len(page) != page_size:
                                continue
                            origin = f"WAL khung #{fr.index + 1}, trang {fr.page_number} ({fr.state})"
                            if fr.page_number == 1:
                                if page[100] == 0x0D:
                                    add(read_schema_page(page, 100, usable, enc, wal_page, origin))
                                else:
                                    for leaf in _walk_schema_leaves(page, 100, wal_page):
                                        add(read_schema_page(leaf, 0, usable, enc, wal_page, origin))
                            else:
                                add(read_schema_page(page, 0, usable, enc, wal_page, origin))
            except (WalError, OSError):
                pass

        journal_path = path.with_name(path.name + "-journal")
        if journal_path.is_file() and journal_path.stat().st_size > 28:
            try:
                journal = JournalFile(journal_path, fallback_page_size=page_size)
                if journal.page_size == page_size:
                    pages = journal.pages()
                    known = {p.page_number: p.data for p in pages if p.checksum_ok and p.data}

                    def journal_page(pgno: int) -> bytes | None:
                        return known.get(pgno) or db_page(pgno)

                    for page in pages:
                        if page.page_number == 1:
                            note = "" if page.checksum_ok else ", checksum lỗi"
                            if page.data and page.data[100] == 0x0D:
                                add(read_schema_page(page.data, 100, usable, enc, journal_page,
                                                     f"Journal trang 1{note}"))
                            elif page.data:
                                for leaf in _walk_schema_leaves(page.data, 100, journal_page):
                                    add(read_schema_page(leaf, 0, usable, enc, journal_page,
                                                         f"Journal trang 1{note}"))
                        elif page.data and page.data[0] == 0x0D:
                            note = "" if page.checksum_ok else ", checksum lỗi"
                            add(read_schema_page(page.data, 0, usable, enc, journal_page,
                                                 f"Journal trang {page.page_number}{note}"))
            except (JournalError, OSError):
                pass

    return list(found.values())


def discover_dropped_tables(db_path: str | Path) -> list[SchemaObject]:
    """Các bảng có định nghĩa cũ nhưng không còn trong sqlite_master hiện hành."""
    current = _current_table_names(Path(db_path))
    if current is None:
        return []
    out = [obj for obj in discover_schema_objects(db_path)
           if obj.type == "table" and obj.name.lower() not in current]
    return sorted(out, key=lambda o: (o.name.lower(), o.rootpage))


# ---------------------------------------------------------------------------
# Dựng lại table_info từ câu CREATE TABLE (không chạy SQL của chứng cứ)
# ---------------------------------------------------------------------------
_CONSTRAINT_STARTS = ("constraint", "primary", "unique", "check", "foreign")


def _strip_comments(sql: str) -> str:
    out: list[str] = []
    i, n = 0, len(sql)
    quote = ""
    while i < n:
        ch = sql[i]
        if quote:
            out.append(ch)
            if ch == quote:
                if i + 1 < n and sql[i + 1] == quote:
                    out.append(sql[i + 1])
                    i += 1
                else:
                    quote = ""
            i += 1
            continue
        if ch in ("\'", '"', "`", "["):
            quote = "]" if ch == "[" else ch
            out.append(ch)
            i += 1
            continue
        if sql.startswith("--", i):
            j = sql.find("\n", i)
            i = n if j < 0 else j + 1
            continue
        if sql.startswith("/*", i):
            j = sql.find("*/", i + 2)
            i = n if j < 0 else j + 2
            continue
        out.append(ch)
        i += 1
    return "".join(out)


def _read_ident(text: str, i: int) -> tuple[str, int] | None:
    n = len(text)
    while i < n and text[i].isspace():
        i += 1
    if i >= n:
        return None
    if text[i] in ("\'", '"', "`", "["):
        quote = text[i]
        close = "]" if quote == "[" else quote
        i += 1
        out: list[str] = []
        while i < n:
            ch = text[i]
            if ch == close:
                if close != "]" and i + 1 < n and text[i + 1] == close:
                    out.append(close)
                    i += 2
                    continue
                return "".join(out), i + 1
            out.append(ch)
            i += 1
        return None
    start = i
    while i < n and not text[i].isspace() and text[i] not in "(),":
        i += 1
    name = text[start:i]
    return (name, i) if name else None


def _find_close(text: str, open_i: int) -> int:
    depth, i, n = 0, open_i, len(text)
    quote = ""
    while i < n:
        ch = text[i]
        if quote:
            if ch == quote:
                if i + 1 < n and text[i + 1] == quote:
                    i += 1
                else:
                    quote = ""
        elif ch in ("\'", '"', "`", "["):
            quote = "]" if ch == "[" else ch
        elif ch == "(":
            depth += 1
        elif ch == ")":
            depth -= 1
            if depth == 0:
                return i
        i += 1
    return -1


def _split_defs(body: str) -> list[str]:
    out: list[str] = []
    start, depth, i, n = 0, 0, 0, len(body)
    quote = ""
    while i < n:
        ch = body[i]
        if quote:
            if ch == quote:
                if i + 1 < n and body[i + 1] == quote:
                    i += 1
                else:
                    quote = ""
        elif ch in ("\'", '"', "`", "["):
            quote = "]" if ch == "[" else ch
        elif ch == "(":
            depth += 1
        elif ch == ")":
            depth = max(0, depth - 1)
        elif ch == "," and depth == 0:
            out.append(body[start:i].strip())
            start = i + 1
        i += 1
    tail = body[start:].strip()
    if tail:
        out.append(tail)
    return out


def table_info_from_sql(sql: str) -> list[tuple] | None:
    """[(cid, name, type, notnull, dflt, pk)] từ CREATE TABLE; None nếu không đọc được."""
    text = _strip_comments(sql)
    m = re.search(r"\bCREATE\s+(?:TEMP(?:ORARY)?\s+)?TABLE\s+(?:IF\s+NOT\s+EXISTS\s+)?", text, re.I)
    if not m:
        return None
    got = _read_ident(text, m.end())
    if got is None:
        return None
    open_i = text.find("(", got[1])
    if open_i < 0:
        return None
    close_i = _find_close(text, open_i)
    if close_i < 0:
        return None
    if re.search(r"\bWITHOUT\s+ROWID\b", text[close_i + 1:], re.I):
        return None

    defs = _split_defs(text[open_i + 1:close_i])
    rows: list[tuple] = []
    names: list[str] = []
    for definition in defs:
        low = definition.strip().lower()
        if not low:
            continue
        if any(low == s or low.startswith(s + " ") for s in _CONSTRAINT_STARTS):
            continue
        col = _read_ident(definition, 0)
        if col is None:
            continue
        name, pos = col
        rest = definition[pos:].strip()
        tm = re.match(r"([A-Za-z0-9_]+(?:\s*\([^)]*\))?)", rest)
        decl_type = (tm.group(1).strip() if tm else "")
        upper_type = decl_type.upper()
        inline_pk = bool(re.search(r"\bPRIMARY\s+KEY\b", rest, re.I)) and upper_type == "INTEGER"
        notnull = 1 if re.search(r"\bNOT\s+NULL\b", rest, re.I) else 0
        idx = len(rows)
        rows.append((idx, name, decl_type, notnull, None, 1 if inline_pk else 0))
        names.append(name.lower())

    if not rows:
        return None
    # Đánh dấu cột thuộc PRIMARY KEY ở cấp bảng (kể cả khóa ghép).
    lowered = [name.lower() for name in names]
    for definition in defs:
        low = definition.strip().lower()
        if not any(low == s or low.startswith(s + " ") for s in _CONSTRAINT_STARTS):
            continue
        t = definition.strip()
        if t.lower().startswith("constraint "):
            g = _read_ident(t, len("constraint"))
            if g is None:
                continue
            t = t[g[1]:].lstrip()
        if not t.lower().startswith("primary key"):
            continue
        oi = t.find("(")
        ci = _find_close(t, oi) if oi >= 0 else -1
        if ci < 0:
            continue
        for part in _split_defs(t[oi + 1:ci]):
            g = _read_ident(part, 0)
            if g is None:
                continue
            key = g[0].lower()
            if key in lowered:
                i = lowered.index(key)
                r = rows[i]
                rows[i] = (r[0], r[1], r[2], r[3], r[4], 1)
    return rows


def timestamp_column(info: list[tuple]) -> str | None:
    cols = [str(r[1]) for r in info]
    low = [c.lower() for c in cols]
    for name in ("timestamp", "time_stamp", "msgtime", "sendtime", "senttime",
                 "createdat", "created_at", "ts", "time"):
        if name in low:
            return cols[low.index(name)]
    for name, low_name in zip(cols, low):
        if "time" in low_name or low_name.endswith("date"):
            return name
    return None


def key_column(info: list[tuple]) -> str | None:
    cols = [str(r[1]) for r in info]
    low = [c.lower() for c in cols]
    for name in ("uid", "userid", "user_id", "zaloid", "zalo_id", "id"):
        if name in low:
            return cols[low.index(name)]
    return None


def recover_dropped_table(db_path: str | Path, obj: SchemaObject,
                          reporter: Reporter = NULL_REPORTER,
                          live_rows: list[tuple] | None = None) -> tuple[list, RecoveryStats]:
    """Phục hồi các dòng của bảng đã bị DROP bằng TableSpec dựng từ CREATE TABLE cũ."""
    info = table_info_from_sql(obj.sql)
    stats = RecoveryStats()
    if not info:
        stats.notes.append(f"Không đọc được định nghĩa cột của bảng đã xóa {obj.name}")
        return [], stats
    ts = timestamp_column(info)
    key = None if ts else key_column(info)
    if ts is None and key is None:
        stats.notes.append(f"Bảng đã xóa {obj.name} không có cột thời gian/khóa để kiểm tra hợp lệ")
        return [], stats
    rows, stats = recover_deleted(db_path, info, ts, live_rows or [], reporter, key_column=key)
    for row in rows:
        row.origin = f"Bảng đã bị xóa '{obj.name}' ({obj.origin}); {row.origin}"
    stats.dropped_tables = 1
    stats.notes.append(f"Phát hiện bảng '{obj.name}' không còn trong schema hiện hành")
    return rows, stats


def recover_dropped_chatcontent(db_path: str | Path, reporter: Reporter = NULL_REPORTER,
                                live_rows: list[tuple] | None = None
                                ) -> tuple[list, RecoveryStats, list[tuple] | None]:
    """Tìm bảng ChatContent đã bị DROP và phục hồi các dòng còn dấu."""
    obj = next((o for o in discover_dropped_tables(db_path)
                if o.name.lower() == "chatcontent"), None)
    if obj is None:
        return [], RecoveryStats(), None
    info = table_info_from_sql(obj.sql)
    rows, stats = recover_dropped_table(db_path, obj, reporter, live_rows)
    return rows, stats, info
