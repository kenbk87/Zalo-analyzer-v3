"""Phục hồi bản ghi đã xóa/đã sửa từ file DB, WAL, journal và vùng trống của SQLite.

Nguyên lý
---------
Khi xóa hoặc sửa một dòng, SQLite ghi một PHIÊN BẢN TRANG MỚI (vào WAL hoặc vào file DB), còn
các phiên bản trang cũ vẫn tồn tại ở: (1) file DB gốc, (2) các khung WAL đã commit/chưa commit, (3) các
khung WAL cũ còn sót sau checkpoint, (4) vùng freeblock/chưa cấp phát trong chính trang hiện tại,
(5) file journal rollback (bản cũ của trang trước khi sửa), (6) phần còn lại của trang freelist (trang
đã bị SQLite trả về danh sách trống nhưng chưa ghi đè).
Mọi trang lá của bảng ở các phiên bản đó đều được giải mã; bản ghi nào KHÔNG còn trong dữ liệu hiện hành
(so khớp theo nội dung) là ứng viên phục hồi:
    * rowid không còn trong bảng hiện tại      -> kind='deleted'
    * rowid còn nhưng nội dung khác             -> kind='modified' (kèm danh sách cột thay đổi và giá trị hiện hành;
      lớp trình bày phân loại thành "sửa/thu hồi" hay "chỉ đổi thuộc tính")
Bảng không có cột thời gian (vd. danh bạ) vẫn phục hồi được: thay cho phép kiểm tra mốc thời gian,
cột khóa (uid) phải giải mã ra số dương.
Giới hạn: nếu bật secure_delete VÀ không có WAL/journal, hoặc trang đã bị ghi đè hoàn toàn thì không
còn gì để phục hồi.
"""
from __future__ import annotations

import pickle
import shutil
import sqlite3
import struct
import tempfile
from dataclasses import dataclass, field
from pathlib import Path

from zalo_analyzer.core.recovery.journal import JournalError, JournalFile
from zalo_analyzer.core.recovery.sqlite_format import (
    LEAF_TABLE_PAGE,
    TableSpec,
    btree_leaf_pages,
    carve_region,
    scan_freed_leaf_page,
    scan_leaf_page,
)
from zalo_analyzer.core.recovery.wal import WalError, WalFile
from zalo_analyzer.core.reporter import NULL_REPORTER, Reporter

_REGION_VN = {"cell": "bản ghi", "freeblock": "vùng giải phóng", "unallocated": "vùng trống"}
_STATE_VN = {"committed": "đã commit", "uncommitted": "chưa commit", "stale": "khung cũ"}
_CHUNK_PAGES = 256
_LIVE_INDEX_ROWS = 50_000   # bảng hiện hành lớn hơn ngưỡng này thì đối chiếu qua SQLite tạm (xem _LiveIndex)


@dataclass
class RecoveredRow:
    values: tuple                       # TOÀN BỘ cột của bảng (theo PRAGMA table_info), cột rowid-alias = rowid
    rowid: int | None
    kind: str                           # 'deleted' (rowid không còn) | 'modified' (rowid còn, nội dung khác)
    origin: str
    changed: tuple[str, ...] = ()       # (kind='modified') tên các cột khác với bản hiện hành
    live: tuple | None = None           # (kind='modified') toàn bộ cột hiện hành của cùng rowid
    rowid_reused: bool = False          # rowid trùng nhưng gần như mọi cột khác: nhiều khả năng rowid đã bị tái sử dụng
    confidence: float = 1.0             # độ tin cậy 0..1 theo nguồn tìm thấy (WAL commit cao hơn vùng trống)


@dataclass
class RecoveryStats:
    db_pages_scanned: int = 0
    wal_frames: int = 0
    wal_stale: int = 0
    wal_uncommitted: int = 0
    journal_pages: int = 0
    journal_valid: int = 0
    freelist_trunks: int = 0
    deleted: int = 0
    modified: int = 0
    rowid_reused: int = 0
    dropped_tables: int = 0
    notes: list[str] = field(default_factory=list)

    @property
    def recovered(self) -> int:
        return self.deleted + self.modified


def build_spec(table_info: list[tuple], ts_column: str | None,
               key_column: str | None = None) -> TableSpec | None:
    """TableSpec từ PRAGMA table_info. ts_column=None: bảng không có thời gian, dùng cột khóa (uid)."""
    cols = [r[1] for r in table_info]
    low = [c.lower() for c in cols]
    ts_index = None
    if ts_column is not None:
        if ts_column.lower() not in low:
            return None
        ts_index = low.index(ts_column.lower())
    key_index = low.index(key_column.lower()) if key_column and key_column.lower() in low else None
    if key_index is None and ts_index is None:      # tự chọn cột định danh quen thuộc
        for name in ("uid", "userid", "zaloid", "id"):
            if name in low:
                key_index = low.index(name)
                break
    pk = [r for r in table_info if r[5]]
    alias = pk[0][0] if len(pk) == 1 and str(pk[0][2]).upper() == "INTEGER" else None
    return TableSpec(cols, ts_index, alias, key_index)


class _LiveIndex:
    """Vùng đối chiếu trên đĩa cho bảng hiện hành, thay cho hai bản sao (dict + set) trong RAM.

    Mỗi dòng còn sống được lưu một lần trong file SQLite tạm; tra cứu theo mã băm nội dung và theo rowid
    đều dùng chỉ mục của SQLite. Với bảng vài trăm nghìn dòng, cách cũ tốn thêm hàng trăm MB vô ích.
    """

    def __init__(self, live_rows: list[tuple], key_of):
        self.dir = Path(tempfile.mkdtemp(prefix="zalo_recover_"))
        self.con = sqlite3.connect(str(self.dir / "live.sqlite"))
        self.con.execute("PRAGMA journal_mode=OFF")
        self.con.execute("PRAGMA synchronous=OFF")
        self.con.execute("PRAGMA temp_store=FILE")
        self.con.executescript("CREATE TABLE k (h INTEGER PRIMARY KEY);"
                               "CREATE TABLE live (rowid INTEGER PRIMARY KEY, v BLOB);")
        batch: list[tuple] = []
        for row in live_rows:
            values = tuple(row[1:])
            batch.append((key_of(values), row[0], sqlite3.Binary(pickle.dumps(values, protocol=5))))
            if len(batch) >= 5000:
                self._flush(batch)
        self._flush(batch)
        self.con.commit()

    def _flush(self, batch: list[tuple]) -> None:
        self.con.executemany("INSERT OR IGNORE INTO k VALUES (?)", [(b[0],) for b in batch])
        self.con.executemany("INSERT OR REPLACE INTO live VALUES (?, ?)",
                             [(b[1], b[2]) for b in batch if b[1] is not None])
        batch.clear()

    def has(self, h: int) -> bool:
        return self.con.execute("SELECT 1 FROM k WHERE h = ?", (h,)).fetchone() is not None

    def live(self, rowid) -> tuple | None:
        row = self.con.execute("SELECT v FROM live WHERE rowid = ?", (rowid,)).fetchone()
        return pickle.loads(row[0]) if row else None

    def close(self) -> None:
        try:
            self.con.close()
        finally:
            shutil.rmtree(self.dir, ignore_errors=True)


def _confidence(origin: str) -> float:
    """Ước lượng độ tin cậy theo nguồn tìm thấy."""
    low = origin.lower()
    if "wal" in low:
        return 0.95 if "committed" in low or "đã commit" in low else 0.85
    if "journal" in low:
        return 0.9
    if "freelist" in low:
        return 0.6
    if "trang" in low or "page" in low:
        return 0.75
    return 0.8


def recover_deleted(db_path: str | Path, table_info: list[tuple], ts_column: str | None,
                    live_rows: list[tuple], reporter: Reporter = NULL_REPORTER,
                    include_db_pages: bool = True, key_column: str | None = None,
                    root_page: int | None = None,
                    other_roots: dict[str, int] | None = None
                    ) -> tuple[list[RecoveredRow], RecoveryStats]:
    """live_rows: các dòng HIỆN HÀNH dạng (rowid, *TẤT CẢ các cột theo thứ tự table_info).

    So sánh trên TẤT CẢ các cột (không chỉ vài cột hiển thị) nên phát hiện được cả thay đổi trạng thái gửi/xem.
    ts_column=None: bảng không có cột thời gian (danh bạ); khi đó cần key_column (uid) để kiểm tra hợp lệ.

    root_page: trang gốc b-tree của bảng (từ sqlite_master). Có giá trị thì chỉ quét các trang lá
    của chính bảng đó trong file DB và bỏ qua các khung WAL/journal của trang đang thuộc bảng khác
    (``other_roots``) — nếu không, trang của bảng khác cùng số cột bị giải mã nhầm thành dòng của
    bảng này và sinh bản ghi "đã xóa" giả. Trang freelist vẫn được dò vì có thể còn dữ liệu cũ.
    """
    db_path = Path(db_path)
    stats = RecoveryStats()
    spec = build_spec(table_info, ts_column, key_column)
    if spec is None:
        return [], stats
    with open(db_path, "rb") as f:
        header = f.read(100)
    if len(header) < 100 or header[:16] != b"SQLite format 3\x00":
        return [], stats
    page_size = struct.unpack(">H", header[16:18])[0] or 65536
    if page_size == 1:
        page_size = 65536
    usable = page_size - header[20]
    enc = struct.unpack(">I", header[56:60])[0] or 1

    masked = {spec.rowid_alias} if spec.rowid_alias is not None else set()
    ncols = spec.ncols

    def key_of(tup: tuple) -> int:
        return hash(tuple(None if k in masked else v for k, v in enumerate(tup)))

    # Bảng lớn: đối chiếu qua SQLite tạm thay vì giữ thêm hai bản sao toàn bộ dữ liệu hiện hành trong RAM.
    live_index = _LiveIndex(live_rows, key_of) if len(live_rows) > _LIVE_INDEX_ROWS else None
    live_by_rowid = ({r[0]: tuple(r[1:]) for r in live_rows if r[0] is not None} if live_index is None else {})
    live_keys = {key_of(tuple(r[1:])) for r in live_rows} if live_index is None else set()
    found: dict[int, RecoveredRow] = {}
    seen_pages: set[int] = set()   # trang có nội dung giống hệt (WAL ghi lại trang DB, v.v.) chỉ cần quét một lần

    def is_new_page(page: bytes) -> bool:
        h = hash(page)
        if h in seen_pages:
            return False
        seen_pages.add(h)
        return True

    def consider(values: list, rowid: int | None, origin: str) -> None:
        full = tuple(rowid if i == spec.rowid_alias else (values[i] if i < len(values) else None) for i in range(ncols))
        h = key_of(full)
        if (live_index.has(h) if live_index is not None else h in live_keys):
            return
        cur = found.get(h)
        if cur is not None:
            if cur.rowid is None and rowid is not None:   # bản dò được có rowid thì ưu tiên (thông tin đầy đủ hơn)
                cur.rowid = rowid
                _classify(cur)
            # nếu cùng nội dung nhưng nguồn mới có độ tin cậy cao hơn, cập nhật origin/confidence
            if _confidence(origin) > cur.confidence:
                cur.origin = origin
                cur.confidence = _confidence(origin)
            return
        found[h] = row = RecoveredRow(full, rowid, "deleted", origin,
                                      confidence=_confidence(origin))
        _classify(row)

    def _classify(row: RecoveredRow) -> None:
        if row.rowid is None:
            live = None
        elif live_index is not None:
            live = live_index.live(row.rowid)
        else:
            live = live_by_rowid.get(row.rowid)
        if live is None:
            row.kind, row.changed, row.live = "deleted", (), None
            return
        changed = tuple(c for k, c in enumerate(spec.columns) if k not in masked and row.values[k] != live[k])
        comparable = max(0, spec.ncols - len(masked))
        if comparable >= 3 and len(changed) >= comparable - 1:
            # Gần như mọi cột đều khác trong khi rowid trùng: dấu hiệu rowid được cấp lại cho dòng khác,
            # không phải một dòng bị sửa. Giữ nguyên bản cũ như bản ghi đã xóa để không báo sai "đã sửa".
            row.kind, row.changed, row.live = "deleted", (), None
            row.rowid_reused = True
            row.origin += "; rowid có thể đã được tái sử dụng"
            return
        row.kind, row.live = "modified", live
        row.changed = changed

    with open(db_path, "rb") as dbf:
        def db_page(pgno: int) -> bytes | None:
            dbf.seek((pgno - 1) * page_size)
            data = dbf.read(page_size)
            return data if len(data) == page_size else None

        # Phạm vi dò phải theo ĐÚNG cây b-tree của bảng: quét mọi trang lá trong file sẽ giải mã
        # trang của bảng khác (cùng số cột) thành dòng của bảng này. Không xác định được cây
        # (bảng đã bị DROP, trang gốc hỏng) thì giữ cách cũ: quét mọi trang lá.
        table_pages = btree_leaf_pages(db_page, root_page) if root_page else set()
        # Trang đang là lá của bảng khác: khung WAL/journal của nó thuộc bảng đó, không phải bảng này.
        foreign_pages: set[int] = set()
        if table_pages:
            for other in (other_roots or {}).values():
                if other and other != root_page:
                    foreign_pages |= btree_leaf_pages(db_page, other)
            foreign_pages -= table_pages

        # ---- 1) các khung WAL (kể cả khung cũ/chưa commit)
        wal_path = db_path.with_name(db_path.name + "-wal")
        if wal_path.is_file() and wal_path.stat().st_size > 32:
            try:
                wal = WalFile(wal_path)
                if wal.page_size != page_size:
                    stats.notes.append("Bỏ qua WAL: page size khác với database")
                else:
                    _scan_wal(wal, spec, usable, enc, db_page, consider, stats, is_new_page, foreign_pages)
            except WalError as exc:
                stats.notes.append(f"Không đọc được WAL: {exc}")

        # ---- 2) file journal rollback: bản CŨ của trang trước khi bị sửa/xóa
        journal_path = db_path.with_name(db_path.name + "-journal")
        if journal_path.is_file() and journal_path.stat().st_size > 28:
            try:
                journal = JournalFile(journal_path, fallback_page_size=page_size)
                stats.notes.extend(journal.notes)
                if journal.page_size != page_size:
                    stats.notes.append("Bỏ qua journal: page size khác với database")
                else:
                    _scan_journal(journal, spec, usable, enc, db_page, consider, stats, is_new_page,
                                  foreign_pages)
            except (JournalError, OSError) as exc:
                stats.notes.append(f"Không đọc được journal: {exc}")

        # ---- 3) các trang trong file DB gốc (gồm trang freelist và vùng trống trong trang)
        # Nếu WAL/journal đã cho bản ghi chính xác thì không dò vùng giải phóng nữa: bản dò từ freeblock
        # có thể thiếu header nên sinh thêm một bản ghi "gần giống" cho cùng dòng (trùng lặp khó phân biệt).
        exact_rows = len(found)
        if include_db_pages:
            npages = db_path.stat().st_size // page_size
            for start in range(0, npages, _CHUNK_PAGES):
                dbf.seek(start * page_size)
                chunk = dbf.read(min(_CHUNK_PAGES, npages - start) * page_size)
                for j in range(len(chunk) // page_size):
                    pgno = start + j + 1
                    if pgno == 1 or chunk[j * page_size] != LEAF_TABLE_PAGE:
                        continue
                    if table_pages and pgno not in table_pages:
                        continue
                    page = chunk[j * page_size:(j + 1) * page_size]
                    if not is_new_page(page):
                        continue
                    stats.db_pages_scanned += 1
                    for values, rowid, region in scan_leaf_page(page, spec, usable, enc, db_page,
                                                               carve_freeblocks=not exact_rows):
                        consider(values, rowid, f"DB gốc, trang {pgno}, {_REGION_VN[region]}")
            # Trang freelist: SQLite không xóa nội dung khi trả trang về danh sách trống, nhưng trang
            # "thân" (trunk) bị ghi đè 8 byte đầu nên phải dò phần còn lại thay vì đọc như trang lá.
            _scan_freelist(header, spec, usable, enc, db_page, consider, stats, is_new_page)

    if live_index is not None:
        live_index.close()
    # Khử trùng lặp theo rowid + nội dung: giữ bản ghi có độ tin cậy cao nhất.
    deduped: dict[tuple, RecoveredRow] = {}
    for r in found.values():
        key = (r.rowid, r.values)
        prev = deduped.get(key)
        if prev is None or r.confidence > prev.confidence:
            deduped[key] = r
    rows = list(deduped.values())
    stats.deleted = sum(r.kind == "deleted" for r in rows)
    stats.modified = len(rows) - stats.deleted
    stats.rowid_reused = sum(r.rowid_reused for r in rows)
    if rows:
        reporter.log(f"{db_path.name}: phục hồi {stats.deleted} bản ghi đã xóa, {stats.modified} bản ghi cũ của dòng đã đổi")
    return rows, stats


def _scan_wal(wal: WalFile, spec: TableSpec, usable: int, enc: int, db_page, consider, stats: RecoveryStats,
              is_new_page, skip_pages: set[int] | None = None) -> None:
    frames = wal.frames()
    stats.wal_frames = len(frames)
    stats.wal_stale = sum(f.state == "stale" for f in frames)
    stats.wal_uncommitted = sum(f.state == "uncommitted" for f in frames)
    if not wal.header_ok:
        stats.notes.append("Checksum header WAL không khớp: toàn bộ khung được coi là khung cũ")
    latest: dict[int, int] = {}
    with open(wal.path, "rb") as fh:
        def read_at(off: int) -> bytes:
            fh.seek(off)
            return fh.read(wal.page_size)

        def overflow(pgno: int) -> bytes | None:
            off = latest.get(pgno)
            return read_at(off) if off is not None else db_page(pgno)

        for fr in frames:
            latest[fr.page_number] = fr.data_offset
            if fr.page_number == 1 or (skip_pages and fr.page_number in skip_pages):
                continue
            fh.seek(fr.data_offset)
            first = fh.read(1)
            if not first or first[0] != LEAF_TABLE_PAGE:
                continue
            page = first + fh.read(wal.page_size - 1)
            if not is_new_page(page):
                continue
            origin = f"WAL khung #{fr.index + 1}, trang {fr.page_number} ({_STATE_VN[fr.state]})"
            for values, rowid, region in scan_leaf_page(page, spec, usable, enc, overflow):
                consider(values, rowid, f"{origin}, {_REGION_VN[region]}")


def _scan_journal(journal: JournalFile, spec: TableSpec, usable: int, enc: int, db_page, consider,
                  stats: RecoveryStats, is_new_page, skip_pages: set[int] | None = None) -> None:
    """Quét các phiên bản trang cũ trong journal; checksum sai vẫn quét (ghi dở dang vẫn có ích)."""
    pages = journal.pages()
    stats.journal_pages = len(pages)
    stats.journal_valid = sum(1 for p in pages if p.checksum_ok)
    known = {p.page_number: p.data for p in pages if p.checksum_ok}

    def overflow(pgno: int) -> bytes | None:
        return known.get(pgno) or db_page(pgno)

    for page in pages:
        if (page.page_number == 1 or (skip_pages and page.page_number in skip_pages)
                or not page.data or page.data[0] != LEAF_TABLE_PAGE):
            continue
        if not is_new_page(page.data):
            continue
        note = "" if page.checksum_ok else ", checksum lỗi"
        origin = f"Journal trang {page.page_number} (bản cũ){note}"
        for values, rowid, region in scan_leaf_page(page.data, spec, usable, enc, overflow):
            consider(values, rowid, f"{origin}, {_REGION_VN[region]}")


def _scan_freelist(header: bytes, spec: TableSpec, usable: int, enc: int, db_page, consider,
                   stats: RecoveryStats, is_new_page) -> None:
    """Đi theo chuỗi trang freelist; dò phần còn lại của trang thân (nội dung cũ chưa bị ghi đè hết)."""
    def scan_free(page: bytes | None, origin: str) -> None:
        if page is None or not is_new_page(page):
            return
        if page[0] == LEAF_TABLE_PAGE:
            for values, rowid, region in scan_leaf_page(page, spec, usable, enc, db_page):
                consider(values, rowid, f"{origin}, {_REGION_VN[region]}")
        else:
            # Trang đã bị trả về freelist: 8 byte đầu (header b-tree) có thể đã bị ghi đè.
            for values, rowid, region in scan_freed_leaf_page(page, spec, usable, enc, db_page):
                consider(values, rowid, f"{origin}, {_REGION_VN[region]}")

    trunk = struct.unpack(">I", header[32:36])[0]
    seen: set[int] = set()
    while trunk and trunk not in seen:
        seen.add(trunk)
        page = db_page(trunk)
        if page is None:
            break
        leaves = min(int.from_bytes(page[4:8], "big"), (len(page) - 8) // 4)
        stats.freelist_trunks += 1
        # Trang trunk có danh sách lá thì 4 byte đầu mỗi lá đã đè lên mảng con trỏ cell; chỉ dò phần đuôi.
        if page[0] == LEAF_TABLE_PAGE or leaves == 0:
            scan_free(page, f"DB gốc, trang {trunk} (trang freelist)")
        begin = 8 + 4 * leaves
        if begin < len(page) and page[0] != LEAF_TABLE_PAGE:
            for values in carve_region(page, begin, len(page), "freeblock", spec, enc):
                # Bản dò cuối trang trunk dễ ghép nhầm toàn số; chỉ nhận khi có ít nhất một chuỗi.
                if not any(isinstance(v, str) and v.strip() for v in values):
                    continue
                consider(values, None, f"DB gốc, trang {trunk} (trang freelist), vùng còn lại")
        for i in range(leaves):
            leaf = int.from_bytes(page[8 + 4 * i:12 + 4 * i], "big")
            if leaf and leaf not in seen:
                scan_free(db_page(leaf), f"DB gốc, trang {leaf} (freelist)")
        trunk = int.from_bytes(page[0:4], "big")
