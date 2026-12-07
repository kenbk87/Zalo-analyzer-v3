"""Đọc file journal (rollback journal) của SQLite - nguồn phục hồi thứ ba sau DB và WAL.

Trước khi sửa một trang, SQLite ghi BẢN CŨ của trang đó vào '<db>-journal' để có thể hoàn tác. Nếu
ứng dụng bị đóng hoặc mất điện giữa giao dịch, file journal còn lại (hot journal) chứa nguyên phiên bản
trước khi xóa/sửa - kể cả khi secure_delete đã ghi đè vùng trống của DB hiện hành.

Định dạng (https://www.sqlite.org/fileformat2.html#journal):
    header 28 byte: magic 8 | nRec 4 | checksum khởi tạo 4 | số trang DB 4 | sector 4 | page size 4
    phần đệm tới kích thước sector, rồi các bản ghi:
    [số trang 4 byte][nội dung trang page_size byte][checksum 4 byte]
"""
from __future__ import annotations

import struct
from dataclasses import dataclass
from pathlib import Path

MAGIC = bytes.fromhex("d9d505f920a163d7")
HEADER_SIZE = 28
MIN_SECTOR = 512
NREC_UNKNOWN = 0xFFFFFFFF


class JournalError(Exception):
    """File không phải journal SQLite đọc được."""


@dataclass(frozen=True)
class JournalPage:
    page_number: int
    data: bytes
    checksum_ok: bool


def page_checksum(data: bytes, init: int = 0) -> int:
    """Checksum journal của SQLite: cộng các byte tại page_size-200, -400, ... (pager.c: pager_cksum)."""
    cksum, i = init & 0xFFFFFFFF, len(data) - 200
    while i > 0:
        cksum = (cksum + data[i]) & 0xFFFFFFFF
        i -= 200
    return cksum


class JournalFile:
    """Header + danh sách phiên bản trang cũ trong file journal."""

    def __init__(self, path: str | Path, fallback_page_size: int | None = None):
        self.path = Path(path)
        try:
            with open(self.path, "rb") as f:
                head = f.read(HEADER_SIZE)
        except OSError as exc:
            raise JournalError(str(exc)) from exc
        if len(head) < HEADER_SIZE:
            raise JournalError("File journal quá ngắn")
        magic, self.nrec, self.checksum_init, self.db_pages, sector, page_size = struct.unpack(
            ">8sIIIII", head)
        # SQLite chỉ ghi magic + nRec khi header hoàn tất: giao dịch bị ngắt giữa chừng để lại header
        # toàn 0, nhưng phần bản ghi phía sau vẫn là phiên bản TRƯỚC khi sửa nên vẫn đọc được.
        self.header_ok = magic == MAGIC
        self.notes: list[str] = []
        if not self.header_ok and magic != bytes(8):
            raise JournalError("Sai magic number của journal")
        ps = page_size or fallback_page_size or 0
        if ps < 512 or ps > 65536 or ps & (ps - 1):
            raise JournalError(f"Page size không hợp lệ: {ps}")
        if not self.header_ok:
            if not self.db_pages or not page_size:
                raise JournalError("Header journal chưa hoàn tất")
            self.notes.append("Header journal chưa hoàn tất (giao dịch bị ngắt giữa chừng): vẫn đọc bản ghi trang cũ")
        self.page_size = ps
        # Header được đệm tới kích thước sector; giá trị lạ (0, quá lớn) thì dùng 512.
        self.sector_size = sector if MIN_SECTOR <= sector <= 65536 and sector % MIN_SECTOR == 0 else MIN_SECTOR
        try:
            self.size = self.path.stat().st_size
        except OSError:
            self.size = 0

    def pages(self, max_pages: int = 200_000) -> list[JournalPage]:
        """Các bản ghi trang cũ; checksum sai vẫn trả về (kèm cờ) vì đó có thể là lần ghi dở dang."""
        record = 4 + self.page_size + 4
        offset = self.sector_size
        available = max(0, (self.size - offset) // record)
        if self.nrec in (0, NREC_UNKNOWN):
            limit = available
        else:
            limit = min(self.nrec, available)
        out: list[JournalPage] = []
        with open(self.path, "rb") as f:
            for _ in range(min(limit, max_pages)):
                f.seek(offset)
                number = f.read(4)
                data = f.read(self.page_size)
                tail = f.read(4)
                if len(number) < 4 or len(data) < self.page_size or len(tail) < 4:
                    break
                page_number = int.from_bytes(number, "big")
                if page_number == 0:
                    break
                expected = int.from_bytes(tail, "big")
                out.append(JournalPage(page_number, data, page_checksum(data, self.checksum_init) == expected))
                offset += record
        return out
