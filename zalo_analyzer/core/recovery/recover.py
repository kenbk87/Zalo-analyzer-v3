"""Phục hồi tin nhắn đã xóa/đã sửa từ file WAL và vùng trống của database SQLite.

Nguyên lý
---------
Khi xóa hoặc sửa một dòng, SQLite ghi một PHIÊN BẢN TRANG MỚI (vào WAL hoặc vào file DB), còn
các phiên bản trang cũ vẫn tồn tại ở: (1) file DB gốc, (2) các khung WAL đã commit/chưa commit, (3) các
khung WAL cũ còn sót sau checkpoint, (4) vùng freeblock/chưa cấp phát trong chính trang hiện tại.
Mọi trang lá của bảng ở các phiên bản đó đều được giải mã; bản ghi nào KHÔNG còn trong dữ liệu hiện hành
(so khớp theo nội dung) là ứng viên phục hồi:
    * rowid không còn trong bảng hiện tại      -> kind='deleted'
    * rowid còn nhưng nội dung khác             -> kind='modified' (kèm danh sách cột thay đổi và giá trị hiện hành;
      lớp trình bày phân loại thành "sửa/thu hồi" hay "chỉ đổi thuộc tính")
Giới hạn: nếu bật secure_delete, hoặc trang đã bị ghi đè hoàn toàn thì không còn gì để phục hồi.
"""
from __future__ import annotations

import os
import struct
from dataclasses import dataclass, field
from pathlib import Path

from zalo_analyzer.core.recovery.sqlite_format import LEAF_TABLE_PAGE, TableSpec, scan_leaf_page
from zalo_analyzer.core.recovery.wal import WalError, WalFile
from zalo_analyzer.core.reporter import NULL_REPORTER, Reporter

_REGION_VN = {"cell": "bản ghi", "freeblock": "vùng giải phóng", "unallocated": "vùng trống"}
_STATE_VN = {"committed": "đã commit", "uncommitted": "chưa commit", "stale": "khung cũ"}
_CHUNK_PAGES = 256


@dataclass
class RecoveredRow:
    values: tuple                       # theo thứ tự `wanted`
    rowid: int | None
    kind: str                           # 'deleted' (rowid không còn) | 'modified' (rowid còn, nội dung khác)
    origin: str
    changed: tuple[str, ...] = ()       # (kind='modified') tên các cột khác với bản hiện hành
    live: tuple | None = None           # (kind='modified') giá trị hiện hành của cùng rowid


@dataclass
class RecoveryStats:
    db_pages_scanned: int = 0
    wal_frames: int = 0
    wal_stale: int = 0
    wal_uncommitted: int = 0
    deleted: int = 0
    modified: int = 0
    notes: list[str] = field(default_factory=list)

    @property
    def recovered(self) -> int:
        return self.deleted + self.modified


def build_spec(table_info: list[tuple], ts_column: str) -> TableSpec | None:
    cols = [r[1] for r in table_info]
    low = [c.lower() for c in cols]
    if ts_column.lower() not in low:
        return None
    pk = [r for r in table_info if r[5]]
    alias = pk[0][0] if len(pk) == 1 and str(pk[0][2]).upper() == "INTEGER" else None
    return TableSpec(cols, low.index(ts_column.lower()), alias)


def recover_deleted(db_path: str | Path, table_info: list[tuple], wanted: list[str], ts_column: str,
                    live_rows: list[tuple], reporter: Reporter = NULL_REPORTER,
                    include_db_pages: bool = True) -> tuple[list[RecoveredRow], RecoveryStats]:
    """live_rows: các dòng HIỆN HÀNH dạng (rowid, *giá trị theo thứ tự `wanted`).

    Trả về các dòng phục hồi với giá trị theo đúng thứ tự `wanted`.
    """
    db_path = Path(db_path)
    stats = RecoveryStats()
    spec = build_spec(table_info, ts_column)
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

    low = [c.lower() for c in spec.columns]
    wanted_idx = [low.index(w.lower()) if w.lower() in low else None for w in wanted]
    masked = {k for k, i in enumerate(wanted_idx) if i is not None and i == spec.rowid_alias}

    def key_of(tup: tuple) -> int:
        return hash(tuple(None if k in masked else v for k, v in enumerate(tup)))

    live_by_rowid = {r[0]: tuple(r[1:]) for r in live_rows if r[0] is not None}
    live_keys = {key_of(tuple(r[1:])) for r in live_rows}
    found: dict[int, RecoveredRow] = {}
    seen_pages: set[int] = set()   # trang có nội dung giống hệt (WAL ghi lại trang DB, v.v.) chỉ cần quét một lần

    def is_new_page(page: bytes) -> bool:
        h = hash(page)
        if h in seen_pages:
            return False
        seen_pages.add(h)
        return True

    def consider(values: list, rowid: int | None, origin: str) -> None:
        tup = tuple(None if i is None else (rowid if i == spec.rowid_alias else (values[i] if i < len(values) else None))
                    for i in wanted_idx)
        h = key_of(tup)
        if h in live_keys:
            return
        cur = found.get(h)
        if cur is not None:
            if cur.rowid is None and rowid is not None:   # bản dò được có rowid thì ưu tiên (thông tin đầy đủ hơn)
                cur.rowid = rowid
                _classify(cur)
            return
        found[h] = row = RecoveredRow(tup, rowid, "deleted", origin)
        _classify(row)

    def _classify(row: RecoveredRow) -> None:
        live = live_by_rowid.get(row.rowid) if row.rowid is not None else None
        if live is None:
            row.kind, row.changed, row.live = "deleted", (), None
            return
        row.kind, row.live = "modified", live
        row.changed = tuple(w for k, w in enumerate(wanted)
                            if k not in masked and row.values[k] != live[k])

    with open(db_path, "rb") as dbf:
        def db_page(pgno: int) -> bytes | None:
            dbf.seek((pgno - 1) * page_size)
            data = dbf.read(page_size)
            return data if len(data) == page_size else None

        # ---- 1) các khung WAL (kể cả khung cũ/chưa commit)
        wal_path = db_path.with_name(db_path.name + "-wal")
        if wal_path.is_file() and wal_path.stat().st_size > 32:
            try:
                wal = WalFile(wal_path)
                if wal.page_size != page_size:
                    stats.notes.append("Bỏ qua WAL: page size khác với database")
                else:
                    _scan_wal(wal, spec, usable, enc, db_page, consider, stats, is_new_page)
            except WalError as exc:
                stats.notes.append(f"Không đọc được WAL: {exc}")

        # ---- 2) các trang trong file DB gốc (gồm trang freelist và vùng trống trong trang)
        if include_db_pages:
            npages = db_path.stat().st_size // page_size
            for start in range(0, npages, _CHUNK_PAGES):
                dbf.seek(start * page_size)
                chunk = dbf.read(min(_CHUNK_PAGES, npages - start) * page_size)
                for j in range(len(chunk) // page_size):
                    pgno = start + j + 1
                    if pgno == 1 or chunk[j * page_size] != LEAF_TABLE_PAGE:
                        continue
                    page = chunk[j * page_size:(j + 1) * page_size]
                    if not is_new_page(page):
                        continue
                    stats.db_pages_scanned += 1
                    for values, rowid, region in scan_leaf_page(page, spec, usable, enc, db_page):
                        consider(values, rowid, f"DB gốc, trang {pgno}, {_REGION_VN[region]}")

    rows = list(found.values())
    stats.deleted = sum(r.kind == "deleted" for r in rows)
    stats.modified = len(rows) - stats.deleted
    if rows:
        reporter.log(f"{db_path.name}: phục hồi {stats.deleted} bản ghi đã xóa, {stats.modified} bản ghi cũ của dòng đã đổi")
    return rows, stats


def _scan_wal(wal: WalFile, spec: TableSpec, usable: int, enc: int, db_page, consider, stats: RecoveryStats,
              is_new_page) -> None:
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
            if fr.page_number == 1:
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
