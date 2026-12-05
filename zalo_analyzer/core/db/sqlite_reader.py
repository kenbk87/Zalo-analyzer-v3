"""Đọc SQLite an toàn cho mục đích giám định.

* DB không có -wal/-shm/-journal: mở chỉ-đọc ở chế độ immutable (không sao chép, không ghi gì).
* DB có sidecar: làm việc trên BẢN SAO tạm để áp dụng dữ liệu WAL mà file gốc vẫn nguyên vẹn.
* Câu truy vấn luôn tham số hóa; lỗi được ném ra rõ ràng (SQLiteReadError) thay vì
  trả về None như bản cũ.
"""
from __future__ import annotations

import re
import shutil
import sqlite3
import tempfile
from collections.abc import Sequence
from pathlib import Path
from typing import Any

from zalo_analyzer.config.constants import SNAPSHOT_DATABASES

_IDENT = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*$")


class SQLiteReadError(Exception):
    pass


def is_sqlite_file(path: str | Path) -> bool:
    """Kiểm tra header 'SQLite format 3\\0' (thay cho SqliteDB.isSQLite3 cũ)."""
    p = Path(path)
    try:
        if not p.is_file() or p.stat().st_size < 100:
            return False
        with open(p, "rb") as fd:
            return fd.read(16) == b"SQLite format 3\x00"
    except OSError:
        return False


def _decode(b: bytes) -> str:
    return b.decode("utf-8", "replace")


class SQLiteSource:
    """Context manager mở một DB và cho phép chạy nhiều truy vấn."""

    def __init__(self, path: str | Path, snapshot: bool | None = None):
        self.path = Path(path)
        self.snapshot = SNAPSHOT_DATABASES if snapshot is None else snapshot
        self._conn: sqlite3.Connection | None = None
        self._tmp: str | None = None

    def __enter__(self) -> SQLiteSource:
        self._connect()
        return self

    def __exit__(self, *exc) -> None:
        self.close()

    def _connect(self) -> sqlite3.Connection:
        if self._conn is not None:
            return self._conn
        if not self.path.is_file():
            raise SQLiteReadError(f"Không tìm thấy file: {self.path}")
        try:
            sidecars = [side for suffix in ("-wal", "-shm", "-journal")
                        if (side := self.path.with_name(self.path.name + suffix)).is_file()
                        and side.stat().st_size > 0]
            if self.snapshot and sidecars:
                # Có dữ liệu chưa checkpoint: làm việc trên bản sao để áp dụng WAL mà không chạm file gốc.
                # KHÔNG chép -journal: SQLite sẽ tự rollback (khôi phục trạng thái trước khi xóa) và như vậy
                # phần phục hồi từ journal chẳng còn gì để tìm. Giữ nguyên file DB như bản giám định và đọc
                # journal riêng trong recover_deleted.
                self._tmp = tempfile.mkdtemp(prefix="zalo_analyzer_")
                dst = Path(self._tmp) / self.path.name
                shutil.copy2(self.path, dst)
                for side in sidecars:
                    if side.name.endswith("-journal"):
                        continue
                    shutil.copy2(side, dst.with_name(dst.name + side.name[len(self.path.name):]))
                conn = sqlite3.connect(str(dst))
            else:
                # Không có sidecar: mở chỉ-đọc + immutable, KHÔNG cần sao chép (nhanh, không tốn đĩa)
                flags = "mode=ro&immutable=1" if self.snapshot else "mode=ro"
                conn = sqlite3.connect(f"{self.path.resolve().as_uri()}?{flags}", uri=True)
            conn.text_factory = _decode  # dữ liệu pháp y có thể chứa UTF-8 lỗi
            self._conn = conn
            return conn
        except (OSError, sqlite3.Error) as exc:
            self.close()
            raise SQLiteReadError(f"{self.path}: {exc}") from exc

    def close(self) -> None:
        if self._conn is not None:
            try:
                self._conn.close()
            finally:
                self._conn = None
        if self._tmp:
            shutil.rmtree(self._tmp, ignore_errors=True)
            self._tmp = None

    def query(self, sql: str, params: Sequence[Any] = ()) -> list[tuple]:
        conn = self._connect()
        try:
            cur = conn.execute(sql, tuple(params))
            rows = cur.fetchall()
            cur.close()
            return rows
        except sqlite3.Error as exc:
            raise SQLiteReadError(f"{self.path.name}: {exc} | {sql}") from exc

    def query_iter(self, sql: str, params: Sequence[Any] = (), batch: int = 2000):
        """Đọc kết quả theo từng lô bằng fetchmany (thay fetchall): bảng lớn không nằm trọn trong RAM."""
        conn = self._connect()
        try:
            cur = conn.execute(sql, tuple(params))
        except sqlite3.Error as exc:
            raise SQLiteReadError(f"{self.path.name}: {exc} | {sql}") from exc
        try:
            while True:
                try:
                    chunk = cur.fetchmany(batch)
                except sqlite3.Error as exc:
                    raise SQLiteReadError(f"{self.path.name}: {exc} | {sql}") from exc
                if not chunk:
                    return
                yield from chunk
        finally:
            cur.close()

    def tables(self) -> list[str]:
        return [r[0] for r in self.query("SELECT name FROM sqlite_master WHERE type='table'")]

    def has_table(self, table: str) -> bool:
        return table.lower() in (t.lower() for t in self.tables())

    def root_pages(self) -> dict[str, int]:
        """Tên bảng -> trang gốc b-tree (từ sqlite_master). Bảng ảo/không có rootpage bị bỏ qua."""
        try:
            rows = self.query("SELECT name, rootpage FROM sqlite_master WHERE type='table' AND rootpage > 0")
        except SQLiteReadError:
            return {}
        return {str(name): int(root) for name, root in rows if root}

    def root_page(self, table: str) -> int | None:
        want = table.lower()
        return next((root for name, root in self.root_pages().items()
                     if name.lower() == want), None)

    def columns(self, table: str) -> list[str]:
        if not _IDENT.match(table):
            raise ValueError(f"Tên bảng không hợp lệ: {table!r}")
        return [r[1] for r in self.query(f"PRAGMA table_info({table})")]

    def table_info(self, table: str) -> list[tuple]:
        if not _IDENT.match(table):
            raise ValueError(f"Tên bảng không hợp lệ: {table!r}")
        return self.query(f"PRAGMA table_info({table})")

    def select_all(self, table: str) -> tuple[list[tuple], list[tuple]]:
        """(table_info, các dòng (rowid, *tất cả cột)). rowid = None nếu bảng WITHOUT ROWID."""
        info = self.table_info(table)
        cols = ", ".join('"' + r[1].replace('"', '""') + '"' for r in info)
        try:
            return info, self.query(f"SELECT rowid, {cols} FROM {table}")
        except SQLiteReadError:
            return info, [(None, *r) for r in self.query(f"SELECT {cols} FROM {table}")]

    def select_existing(self, table: str, wanted: Sequence[str], with_rowid: bool = False) -> list[tuple]:
        """SELECT các cột có thật; cột thiếu trả về NULL (chịu được khác biệt schema).

        with_rowid=True: thêm rowid vào đầu mỗi dòng (None nếu bảng WITHOUT ROWID).
        """
        have = {c.lower() for c in self.columns(table)}
        cols = ", ".join(c if c.lower() in have else f"NULL AS {c}" for c in wanted)
        if with_rowid:
            try:
                return self.query(f"SELECT rowid, {cols} FROM {table}")
            except SQLiteReadError:
                return [(None, *r) for r in self.query(f"SELECT {cols} FROM {table}")]
        return self.query(f"SELECT {cols} FROM {table}")
