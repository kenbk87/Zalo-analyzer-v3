"""Kiểm thử lớp nguồn bằng chứng Zalo Desktop: ảnh ổ cứng, thư mục, ảnh nén, ảnh RAM."""
from __future__ import annotations

import sqlite3
import tempfile
import unittest
import zipfile
from pathlib import Path

from tests.ewf_fixture import build_ewf_image
from tests.ntfs_fixture import build_ntfs_image
from zalo_analyzer.core.evidence.desktop_key import find_uin_in_memory
from zalo_analyzer.core.evidence.disk_source import (
    KIND_ARCHIVE,
    KIND_FOLDER,
    KIND_IMAGE,
    KIND_UNKNOWN,
    detect_kind,
    is_disk_image,
    is_ewf_image_file,
    is_ntfs_image,
    open_evidence,
)
from zalo_analyzer.core.evidence.sqlcipher import SQLCIPHER_PAGE_SIZE, SQLITE_HEADER, encrypt_file
from zalo_analyzer.core.platforms.desktop import local_desktop_root

KEY = "abcdef0123456789abcdef0123456789"
DECOY = "11111111111111111111111111111111"
ACCOUNT = "1506458438436634547"


def synthetic_page_file(path: Path) -> None:
    raw = bytearray(SQLCIPHER_PAGE_SIZE)
    raw[0:16] = SQLITE_HEADER
    raw[16:18] = SQLCIPHER_PAGE_SIZE.to_bytes(2, "big")
    raw[64:80] = b"zalo message db!"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(bytes(raw))


def make_encrypted_db(base: Path) -> Path:
    src = base / "src.db"
    synthetic_page_file(src)
    out = base / "enc" / "110.db"
    encrypt_file(src, out, KEY)
    return out


def make_plain_db(path: Path) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    con = sqlite3.connect(str(path))
    con.execute("CREATE TABLE message (msgId TEXT, message TEXT)")
    con.commit()
    con.close()


def make_folder_tree(base: Path) -> Path:
    root = base / "ZaloData"
    make_plain_db(root / "Database" / "_production" / "1" / "Core" / "Message" / "1.db")
    (root / "logs").mkdir(parents=True)
    (root / "logs" / "zalo.log").write_bytes(b"ninja dkey=" + KEY.encode() + b"\r\n")
    return root


def make_disk_image(base: Path) -> Path:
    encrypted = make_encrypted_db(base)
    return build_ntfs_image(base / "disk.raw", {
        f"ZaloData/Database/_production/{ACCOUNT}/Core/Message/110.db": encrypted.read_bytes(),
        "ZaloData/logs/zalo.log": b"ninja uin=" + KEY.encode() + b" token=" + DECOY.encode(),
        "ZaloData/Media/photo.jpg": b"\xff\xd8\xff\xe0" + b"j" * 600,
    })


def make_disk_image_with_wal(base: Path) -> Path:
    encrypted = make_encrypted_db(base)
    return build_ntfs_image(base / "disk_wal.raw", {
        f"ZaloData/Database/_production/{ACCOUNT}/Core/Message/110.db": encrypted.read_bytes(),
        f"ZaloData/Database/_production/{ACCOUNT}/Core/Message/110.db-wal": b"WAL-frame-data" * 20,
        f"ZaloData/Database/_production/{ACCOUNT}/Core/Message/110.db-journal": b"J" * 300,
    })


def make_e01_image(base: Path) -> list[Path]:
    """Ảnh E01 (nhiều phân đoạn) chứa cùng cây ZaloData như ảnh NTFS thô."""
    raw = make_disk_image_with_wal(base)
    return build_ewf_image(base / "disk.E01", raw.read_bytes(), segments=3)


class DiskSourceTest(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.base = Path(self._tmp.name)

    def _open(self, path: Path) -> object:
        evidence = open_evidence(path)
        self.addCleanup(evidence.close)
        return evidence

    def test_detect_kind_and_ntfs_signature(self):
        folder = make_folder_tree(self.base)
        image = make_disk_image(self.base / "image")
        archive = self.base / "disk.zip"
        with zipfile.ZipFile(archive, "w") as zf:
            zf.writestr("ZaloData/logs/a.log", "xin chào")
        junk = self.base / "notes.txt"
        junk.write_text("xin chào", encoding="utf-8")
        self.assertEqual(detect_kind(folder), KIND_FOLDER)
        self.assertEqual(detect_kind(image), KIND_IMAGE)
        self.assertEqual(detect_kind(archive), KIND_ARCHIVE)
        self.assertEqual(detect_kind(junk), KIND_UNKNOWN)
        self.assertEqual(detect_kind(self.base / "missing.raw"), KIND_UNKNOWN)
        self.assertTrue(is_ntfs_image(image))
        self.assertFalse(is_ntfs_image(folder))
        self.assertFalse(is_ntfs_image(junk))

    def test_folder_evidence_reads_plain_db(self):
        folder = make_folder_tree(self.base)
        evidence = self._open(folder)
        self.assertEqual(evidence.kind, KIND_FOLDER)
        self.assertEqual(evidence.databases, 1)
        self.assertEqual(evidence.accounts, ["1"])
        self.assertIn("Thư mục đã trích xuất", evidence.describe())
        _page, label = evidence.sample_page()
        self.assertTrue(label.endswith("1.db"))
        self.assertEqual(evidence.check(KEY), "plain")

    def test_image_evidence_detects_databases_and_verifies_key(self):
        image = make_disk_image(self.base)
        evidence = self._open(image)
        self.assertEqual(evidence.kind, KIND_IMAGE)
        self.assertEqual(evidence.databases, 1)
        self.assertEqual(evidence.accounts, [ACCOUNT])
        self.assertIn("Ảnh ổ cứng (NTFS thô/E01)", evidence.describe())
        _page, label = evidence.sample_page()
        self.assertEqual(label, "110.db")
        self.assertEqual(evidence.check(KEY), "ok")
        self.assertEqual(evidence.check(DECOY), "wrong")
        result = evidence.find_key()
        self.assertEqual(result.key, KEY)
        self.assertTrue(result.verified)

    def test_e01_image_is_read_like_raw_ntfs(self):
        segments = make_e01_image(self.base)
        self.assertTrue(is_ewf_image_file(segments[0]))
        self.assertTrue(is_disk_image(segments[0]))
        self.assertEqual(detect_kind(segments[1]), KIND_IMAGE)
        evidence = self._open(segments[2])             # mở từ phân đoạn bất kỳ
        self.assertEqual(evidence.kind, KIND_IMAGE)      # type: ignore[attr-defined]
        self.assertEqual(evidence.databases, 1)          # type: ignore[attr-defined]
        self.assertEqual(evidence.accounts, [ACCOUNT])   # type: ignore[attr-defined]
        self.assertIn("E01", evidence.describe())        # type: ignore[attr-defined]
        self.assertEqual(evidence.check(KEY), "ok")      # type: ignore[attr-defined]

    def test_e01_materialize_copies_wal_and_journal(self):
        segments = make_e01_image(self.base)
        evidence = self._open(segments[0])
        dest = self.base / "work_e01"
        self.assertIsNotNone(evidence.materialize(dest))  # type: ignore[attr-defined]
        folder = dest / "ZaloData" / "Database" / "_production" / ACCOUNT / "Core" / "Message"
        self.assertEqual((folder / "110.db").read_bytes(), (self.base / "enc" / "110.db").read_bytes())
        self.assertEqual((folder / "110.db-wal").read_bytes(), b"WAL-frame-data" * 20)
        self.assertTrue((folder / "110.db-journal").exists())

    def test_image_scan_skips_media_files(self):
        evidence = self._open(make_disk_image(self.base))
        labels = [label for label, _stream in evidence.text_sources()]
        self.assertTrue(any(label.endswith("zalo.log") for label in labels))
        self.assertFalse(any(label.endswith("photo.jpg") for label in labels))

    def test_image_materialize_builds_zalodata_tree(self):
        image = make_disk_image(self.base)
        evidence = self._open(image)
        dest = self.base / "work"
        tree = evidence.materialize(dest)
        self.assertIsNotNone(tree)
        self.assertEqual(local_desktop_root(dest), dest / "ZaloData")
        copied = dest / "ZaloData" / "Database" / "_production" / ACCOUNT / "Core" / "Message" / "110.db"
        page, _label = evidence.sample_page()
        self.assertEqual(copied.read_bytes(), page)          # chép đúng từng byte từ ảnh
        self.assertEqual(evidence.check(KEY), "ok")

    def test_image_materialize_copies_index_db(self):
        encrypted = make_encrypted_db(self.base)
        image = build_ntfs_image(self.base / "disk_meta.raw", {
            f"ZaloData/Database/_production/{ACCOUNT}/Core/Message/110.db": encrypted.read_bytes(),
            f"ZaloData/Database/_production/{ACCOUNT}/Core/Index.db":
                SQLITE_HEADER + b"index-db" * 40,
        })
        evidence = self._open(image)
        dest = self.base / "work_meta"
        self.assertIsNotNone(evidence.materialize(dest))
        copied = dest / "ZaloData" / "Database" / "_production" / ACCOUNT / "Core" / "Index.db"
        self.assertTrue(copied.is_file())                 # danh bạ đi kèm DB hội thoại
        self.assertTrue(copied.read_bytes().startswith(SQLITE_HEADER))
        self.assertEqual(evidence.databases, 1)           # Index.db không tính là DB hội thoại

    def test_image_materialize_honours_stop(self):
        evidence = self._open(make_disk_image(self.base))
        self.assertIsNone(evidence.materialize(self.base / "work_stop", stop=lambda: True))

    def test_archive_evidence_extracts_temp_tree(self):
        encrypted = make_encrypted_db(self.base)
        archive = self.base / "disk.zip"
        with zipfile.ZipFile(archive, "w") as zf:
            zf.writestr(f"ZaloData/Database/_production/{ACCOUNT}/Core/Message/110.db", encrypted.read_bytes())
            zf.writestr("ZaloData/logs/zalo.log", "uin=" + KEY)
        evidence = open_evidence(archive)
        self.assertEqual(evidence.kind, KIND_ARCHIVE)
        self.assertEqual(evidence.databases, 1)
        self.assertEqual(evidence.check(KEY), "ok")
        temp = evidence._temp
        self.assertIsNotNone(temp)
        evidence.close()
        self.assertIsNone(evidence._temp)
        self.assertFalse(Path(temp).exists())

    def test_open_unknown_source_has_no_databases(self):
        junk = self.base / "notes.txt"
        junk.write_text("xin chào", encoding="utf-8")
        evidence = self._open(junk)
        self.assertEqual(evidence.kind, KIND_UNKNOWN)
        self.assertEqual(evidence.databases, 0)
        self.assertIn("Không nhận dạng", evidence.describe())
        self.assertEqual(evidence.check(KEY), "no_db")
        self.assertIsNone(evidence.materialize(self.base / "work"))


class MemoryImageTest(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.base = Path(self._tmp.name)

    def _page(self) -> bytes:
        encrypted = make_encrypted_db(self.base)
        return encrypted.read_bytes()[:SQLCIPHER_PAGE_SIZE]

    def test_finds_key_in_utf16_memory(self):
        ram = self.base / "mem.raw"
        ram.write_bytes(b"\x00" * 6000 + KEY.encode("utf-16-le") + b"\x00" * 4000
                        + DECOY.encode() + b"\x00" * 100)
        result = find_uin_in_memory(ram, self._page())
        self.assertEqual(result.key, KEY)
        self.assertTrue(result.verified)

    def test_without_sample_page_key_is_unverified(self):
        ram = self.base / "mem.raw"
        ram.write_bytes(b"\x00" * 100 + KEY.encode("utf-16-le") + b"\x00" * 100)
        result = find_uin_in_memory(ram)
        self.assertEqual(result.key, "")            # không có DB mẫu thì không kết luận
        self.assertFalse(result.verified)
        self.assertEqual(result.candidates, 1)

    def test_stop_and_missing_file(self):
        ram = self.base / "mem.raw"
        ram.write_bytes(b"\x00" * 100 + KEY.encode() + b"\x00" * 100)
        self.assertTrue(find_uin_in_memory(ram, stop=lambda: True).stopped)
        with self.assertRaises(FileNotFoundError):
            find_uin_in_memory(self.base / "missing.raw")


if __name__ == "__main__":
    unittest.main()
