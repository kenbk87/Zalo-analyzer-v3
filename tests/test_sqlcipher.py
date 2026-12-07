"""Kiểm thử giải mã SQLCipher 4 (lớp evidence/sqlcipher).

Tệp thử dựng tổng hợp, không lấy DB thật của Zalo: khóa do bài test chọn.
"""
from __future__ import annotations

import shutil
import sqlite3
import struct
import tempfile
import unittest
from pathlib import Path

from zalo_analyzer.core.evidence.sqlcipher import (
    SQLCIPHER_PAGE_SIZE,
    SQLITE_HEADER,
    SQLCipherError,
    _encrypt_page,
    decrypt_file,
    decrypt_journal,
    decrypt_wal,
    derive_keys,
    encrypt_file,
    ensure_plain,
    is_plain_sqlite,
    looks_encrypted,
    prepare_plain,
    verify_key,
)
from zalo_analyzer.core.recovery.journal import MAGIC as JOURNAL_MAGIC
from zalo_analyzer.core.recovery.journal import JournalFile
from zalo_analyzer.core.recovery.wal import MAGIC_LE, WalFile, wal_checksum

KEY = "0123456789abcdef0123456789abcdef"


def synthetic_db() -> bytes:
    """Tệp 2 trang: trang 1 có header SQLite, 80 byte cuối mỗi trang để trống (vùng IV+HMAC)."""
    raw = bytearray(SQLCIPHER_PAGE_SIZE * 2)
    raw[0:16] = SQLITE_HEADER
    raw[16:18] = SQLCIPHER_PAGE_SIZE.to_bytes(2, "big")
    raw[100:120] = b"hello sqlcipher page"
    raw[SQLCIPHER_PAGE_SIZE + 32:SQLCIPHER_PAGE_SIZE + 48] = b"tin nhan thu hai"
    return bytes(raw)


class SQLCipherTest(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.root = Path(self._tmp.name)
        self.plain = self.root / "plain.db"
        self.plain.write_bytes(synthetic_db())
        self.encrypted = self.root / "enc.db"
        encrypt_file(self.plain, self.encrypted, KEY)

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def test_derive_keys_is_deterministic_and_keyless(self):
        salt = bytes(range(16))
        self.assertEqual(derive_keys(KEY, salt), derive_keys(KEY, salt))
        self.assertNotEqual(derive_keys(KEY, salt), derive_keys(KEY[::-1], salt))
        master, mac_key = derive_keys(KEY, salt)
        self.assertEqual((len(master), len(mac_key)), (32, 32))

    def test_verify_key_accepts_only_the_right_passphrase(self):
        self.assertTrue(verify_key(self.encrypted, KEY))
        self.assertFalse(verify_key(self.encrypted, "f" * 32))
        self.assertFalse(verify_key(self.encrypted, ""))
        self.assertFalse(verify_key(self.plain, KEY))          # tệp không mã hóa
        self.assertFalse(verify_key(self.root / "missing.db", KEY))

    def test_roundtrip_decrypt_file(self):
        out = self.root / "out" / "decoded.db"
        pages = decrypt_file(self.encrypted, out, KEY)
        self.assertEqual(pages, 2)
        self.assertEqual(out.read_bytes(), synthetic_db())
        self.assertTrue(is_plain_sqlite(out))

    def test_wrong_key_raises(self):
        out = self.root / "bad.db"
        with self.assertRaises(SQLCipherError):
            decrypt_file(self.encrypted, out, "0" * 32)
        with self.assertRaises(SQLCipherError):
            decrypt_file(self.plain, self.root / "x.db", KEY)   # không phải bội số trang

    def test_looks_encrypted_and_plain_detection(self):
        self.assertTrue(looks_encrypted(self.encrypted))
        self.assertFalse(looks_encrypted(self.plain))
        weird = self.root / "weird.db"
        weird.write_bytes(b"abc")
        self.assertFalse(looks_encrypted(weird))

    def test_ensure_plain_copies_or_decrypts(self):
        copy = self.root / "copy" / "plain.db"
        self.assertFalse(ensure_plain(self.plain, copy, "ignored"))
        self.assertEqual(copy.read_bytes(), synthetic_db())
        out = self.root / "copy" / "dec.db"
        self.assertTrue(ensure_plain(self.encrypted, out, KEY))
        self.assertEqual(out.read_bytes(), synthetic_db())


def build_wal_bytes(pages: list[tuple[int, int, bytes]], *, passphrase: str = "") -> bytes:
    """WAL tổng hợp từ (số trang, commit, nội dung); `passphrase` khác rỗng thì mã hóa như SQLCipher."""
    salt = bytes(range(16))
    master, mac_key = derive_keys(passphrase, salt) if passphrase else (b"", b"")
    header = struct.pack(">6I", MAGIC_LE, 3007000, SQLCIPHER_PAGE_SIZE, 1, 1, 2)
    s0, s1 = wal_checksum(header, 0, 0, False)      # khung đầu nối tiếp checksum của header
    body = bytearray(header + struct.pack(">2I", s0, s1))
    for pgno, commit, page in pages:
        data = _encrypt_page(page, pgno, salt, master, mac_key) if passphrase else page
        s0, s1 = wal_checksum(struct.pack(">2I", pgno, commit) + data, s0, s1, False)
        body += struct.pack(">6I", pgno, commit, 1, 2, s0, s1) + data
    return bytes(body)


def read_wal_pages(path: Path) -> list[tuple[int, bytes]]:
    raw = path.read_bytes()
    out: list[tuple[int, bytes]] = []
    offset = 32
    while offset + 24 + SQLCIPHER_PAGE_SIZE <= len(raw):
        pgno = struct.unpack(">I", raw[offset:offset + 4])[0]
        out.append((pgno, raw[offset + 24:offset + 24 + SQLCIPHER_PAGE_SIZE]))
        offset += 24 + SQLCIPHER_PAGE_SIZE
    return out


def zero_tail(text: bytes) -> bytes:
    """Trang SQLCipher: 80 byte cuối là vùng dành riêng (IV+HMAC khi ở trên đĩa)."""
    return text[:SQLCIPHER_PAGE_SIZE - 80].ljust(SQLCIPHER_PAGE_SIZE, b"\x00")


def make_wal_pair(base: Path) -> tuple[Path, Path]:
    """DB + WAL của SQLite thường; dòng thêm sau checkpoint chỉ nằm trong WAL."""
    db = base / "wal.db"
    con = sqlite3.connect(str(db))
    try:
        con.execute("PRAGMA journal_mode=WAL")
        con.execute("PRAGMA wal_autocheckpoint=0")
        con.execute("CREATE TABLE message (msgId TEXT, message TEXT)")
        con.execute("INSERT INTO message VALUES ('1', 'tin cũ')")
        con.commit()
        con.execute("PRAGMA wal_checkpoint(TRUNCATE)")
        con.execute("INSERT INTO message VALUES ('2', 'tin chỉ có trong WAL')")
        con.commit()
        shutil.copyfile(db, base / "copy.db")
        shutil.copyfile(Path(str(db) + "-wal"), base / "copy.db-wal")
    finally:
        con.close()
    return base / "copy.db", base / "copy.db-wal"


def write_journal(path: Path, pages: list[tuple[int, bytes]]) -> None:
    header = bytearray(512)
    struct.pack_into(">8sIIIII", header, 0, JOURNAL_MAGIC, len(pages), 0, 10, 512, SQLCIPHER_PAGE_SIZE)
    body = bytearray(header)
    for number, data in pages:
        body += number.to_bytes(4, "big") + data + struct.pack(">I", 0)
    path.write_bytes(bytes(body))


class WalJournalTest(unittest.TestCase):
    """Giải mã WAL/journal của SQLCipher: trang trong WAL là trang ĐÃ MÃ HÓA, journal là trang thường."""

    def setUp(self) -> None:
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.base = Path(tmp.name)

    def test_decrypt_wal_roundtrips_pages(self) -> None:
        pages = [(3, 0, zero_tail(b"trang ba" * 512)), (3, 2, zero_tail(b"trang BA" * 512)),
                 (4, 0, zero_tail(b"trang bon" * 512))]
        enc = self.base / "enc.db-wal"
        enc.write_bytes(build_wal_bytes(pages, passphrase=KEY))
        out = self.base / "out.db-wal"
        written, skipped = decrypt_wal(enc, out, KEY, bytes(range(16)))
        self.assertEqual((written, skipped), (3, 0))
        self.assertEqual(read_wal_pages(out), [(pgno, data) for pgno, _commit, data in pages])
        frames = WalFile(out).frames()
        self.assertEqual([frame.state for frame in frames], ["committed", "committed", "uncommitted"])

    def test_broken_chain_keeps_later_frames_for_recovery(self) -> None:
        pages = [(3, 0, zero_tail(b"trang ba" * 512)), (4, 2, zero_tail(b"trang bon" * 512)),
                 (5, 2, zero_tail(b"trang nam" * 512))]
        enc = self.base / "enc.db-wal"
        data = bytearray(build_wal_bytes(pages, passphrase=KEY))
        second = 32 + 24 + SQLCIPHER_PAGE_SIZE            # khung thứ hai: salt lệch → chuỗi đứt
        data[second + 8:second + 12] = b"\x00\x00\x00\x09"
        enc.write_bytes(bytes(data))
        out = self.base / "out.db-wal"
        written, skipped = decrypt_wal(enc, out, KEY, bytes(range(16)))
        self.assertEqual((written, skipped), (3, 0))
        # khung 1 hợp lệ nhưng chưa commit (commit = 0), từ khung 2 chuỗi đứt nên salt bị đổi
        self.assertEqual([frame.state for frame in WalFile(out).frames()],
                         ["uncommitted", "stale", "stale"])
        self.assertEqual(read_wal_pages(out), [(pgno, page) for pgno, _commit, page in pages])

    def test_wal_with_wrong_key_is_dropped(self) -> None:
        enc = self.base / "enc.db-wal"
        enc.write_bytes(build_wal_bytes([(3, 2, zero_tail(b"bi mat" * 512))], passphrase=KEY))
        out = self.base / "wrong.db-wal"
        written, skipped = decrypt_wal(enc, out, "f" * 32, bytes(range(16)))
        self.assertEqual(written, 0)
        self.assertEqual(skipped, 1)
        self.assertFalse(out.exists())

    def test_plain_db_keeps_its_wal(self) -> None:
        db, _wal = make_wal_pair(self.base)
        copy = prepare_plain(db, self.base / "plain_out.db", KEY)
        self.assertFalse(copy.encrypted)
        self.assertGreaterEqual(copy.wal_frames, 1)
        con = sqlite3.connect(str(self.base / "plain_out.db"))
        try:
            rows = con.execute("SELECT msgId, message FROM message ORDER BY msgId").fetchall()
        finally:
            con.close()
        self.assertEqual(rows, [("1", "tin cũ"), ("2", "tin chỉ có trong WAL")])

    def test_decrypt_journal_restores_encrypted_pages(self) -> None:
        salt = bytes(range(16))
        master, mac_key = derive_keys(KEY, salt)
        wanted = [zero_tail(b"trang ba" * 512), zero_tail(b"trang nam" * 512)]
        plain_journal = self.base / "plain.db-journal"
        write_journal(plain_journal, [(3, wanted[0]), (5, wanted[1])])
        body = bytearray(plain_journal.read_bytes()[:512])
        for number, data in ((3, wanted[0]), (5, wanted[1])):
            enc = _encrypt_page(data, number, salt, master, mac_key)
            body += number.to_bytes(4, "big") + enc + struct.pack(">I", 0)
        enc_journal = self.base / "enc.db-journal"
        enc_journal.write_bytes(bytes(body))
        out = self.base / "out.db-journal"
        kept, dropped = decrypt_journal(enc_journal, out, KEY, salt)
        self.assertEqual((kept, dropped), (2, 0))
        pages = JournalFile(out, SQLCIPHER_PAGE_SIZE).pages()
        self.assertEqual([(p.page_number, p.data) for p in pages], [(3, wanted[0]), (5, wanted[1])])
        self.assertTrue(all(p.checksum_ok for p in pages))

    def test_prepare_plain_reports_missing_aux_files(self) -> None:
        db, wal = make_wal_pair(self.base)
        wal.unlink()
        copy = prepare_plain(db, self.base / "no_wal.db", KEY)
        self.assertEqual((copy.wal_frames, copy.journal_pages), (0, 0))
        self.assertFalse(copy.notes)


if __name__ == "__main__":
    unittest.main()
