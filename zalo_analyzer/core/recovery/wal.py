"""Đọc file WAL của SQLite (kể cả các khung CŨ còn sót lại).

Sau checkpoint, SQLite không xóa file WAL mà ghi lại từ đầu với salt mới; các khung của
lần ghi trước (salt không khớp) vẫn nằm phía sau và thường chứa phiên bản cũ của trang dữ liệu.
Mỗi khung được phân loại:
    committed   - hợp lệ (salt + checksum) và nằm trước/tại giao dịch commit cuối cùng
    uncommitted - hợp lệ nhưng sau commit cuối (giao dịch chưa hoàn tất / bị rollback)
    stale       - salt hoặc checksum không khớp (dữ liệu của lần ghi trước)
"""
from __future__ import annotations

import struct
import sys
from array import array
from dataclasses import dataclass
from pathlib import Path

MAGIC_LE = 0x377F0682   # checksum tính theo little-endian
MAGIC_BE = 0x377F0683   # checksum tính theo big-endian
HEADER_SIZE = 32
FRAME_HEADER = 24
_MASK = 0xFFFFFFFF


class WalError(Exception):
    pass


@dataclass(frozen=True)
class WalFrame:
    index: int          # bắt đầu từ 0
    page_number: int
    commit_size: int    # > 0: khung commit
    state: str          # committed | uncommitted | stale
    data_offset: int    # vị trí dữ liệu trang trong file


def wal_checksum(data: bytes, s0: int, s1: int, big_endian_words: bool) -> tuple[int, int]:
    arr = array("I")
    arr.frombytes(data)
    if big_endian_words != (sys.byteorder == "big"):
        arr.byteswap()
    for i in range(0, len(arr), 2):
        s0 = (s0 + arr[i] + s1) & _MASK
        s1 = (s1 + arr[i + 1] + s0) & _MASK
    return s0, s1


class WalFile:
    def __init__(self, path: str | Path):
        self.path = Path(path)
        with open(self.path, "rb") as f:
            head = f.read(HEADER_SIZE)
        if len(head) < HEADER_SIZE:
            raise WalError("File WAL quá ngắn")
        magic, _ver, ps, self.checkpoint_seq, s1, s2, c1, c2 = struct.unpack(">8I", head)
        if magic not in (MAGIC_LE, MAGIC_BE):
            raise WalError("Sai magic number của WAL")
        if ps < 512 or ps > 65536 or ps & (ps - 1):
            raise WalError(f"Page size không hợp lệ: {ps}")
        self.page_size, self.salt, self._big = ps, (s1, s2), magic == MAGIC_BE
        s0h, s1h = wal_checksum(head[:24], 0, 0, self._big)
        self.header_ok = (s0h, s1h) == (c1, c2)
        self._start = (c1, c2)
        self.frame_count = (self.path.stat().st_size - HEADER_SIZE) // (FRAME_HEADER + ps)

    def frames(self) -> list[WalFrame]:
        ps, fsz = self.page_size, FRAME_HEADER + self.page_size
        raw: list[tuple[int, int, int, str, int]] = []
        s0, s1 = self._start
        chain, last_commit = self.header_ok, -1
        with open(self.path, "rb") as f:
            f.seek(HEADER_SIZE)
            for i in range(self.frame_count):
                blob = f.read(fsz)
                if len(blob) < fsz:
                    break
                pgno, commit, salt1, salt2, c1, c2 = struct.unpack(">6I", blob[:24])
                state = "stale"
                if chain and (salt1, salt2) == self.salt:
                    n0, n1 = wal_checksum(blob[:8] + blob[24:], s0, s1, self._big)
                    if (n0, n1) == (c1, c2):
                        s0, s1, state = n0, n1, "valid"
                        if commit > 0:
                            last_commit = i
                    else:
                        chain = False
                else:
                    chain = False
                raw.append((i, pgno, commit, state, HEADER_SIZE + i * fsz + FRAME_HEADER))
        return [WalFrame(i, pg, cm, ("committed" if i <= last_commit else "uncommitted") if st == "valid" else "stale", off)
                for i, pg, cm, st, off in raw]
