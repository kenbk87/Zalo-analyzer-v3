"""Kiểm thử bộ đọc ảnh NTFS thô (bảng MFT) dùng cho bằng chứng ổ cứng."""
from __future__ import annotations

import tempfile
import unittest
from pathlib import Path

from tests.ntfs_fixture import CLUSTER, MFT_LCN, RECORD, build_ntfs_image
from zalo_analyzer.core.evidence.ntfs import NtfsError, NtfsImage, _parse_runs, read_geometry

BIG = b"ZaloData-db-content!" * 900          # hơn 3 cụm → ghi thành nhiều extents


class NtfsImageTest(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)     # sau khi các ảnh đã đóng (LIFO)
        self.base = Path(self._tmp.name)
        self.image = build_ntfs_image(self.base / "disk.raw", {
            "ZaloData/Database/_production/1/Core/Message/1.db": BIG,
            "ZaloData/logs/a.log": b"hello world",
            "ZaloData/Media/photo.jpg": b"\xff\xd8\xff\xe0" + b"j" * 500,
        })


    def _open(self) -> NtfsImage:
        image = NtfsImage(self.image)
        self.addCleanup(image.close)
        return image

    def test_prefers_long_file_name_over_dos_alias(self):
        image_path = build_ntfs_image(self.base / "alias.raw", {
            "ZaloData/Database/_production/1/Core/Message/1443407055829458771.db": BIG,
        }, short_names={"ZaloData/Database/_production/1/Core/Message/1443407055829458771.db":
                        "144340~1.DB"})
        image = NtfsImage(image_path)
        self.addCleanup(image.close)
        names = {entry.name for entry in image.files()}
        self.assertIn("1443407055829458771.db", names)
        self.assertNotIn("144340~1.DB", names)
        entry = image.find(lambda item: item.name == "1443407055829458771.db")[0]
        self.assertTrue(entry.path.endswith("_production\\1\\Core\\Message\\1443407055829458771.db"))

    def test_geometry_from_boot_sector(self):
        with self.image.open("rb") as stream:
            geometry = read_geometry(stream)
        self.assertIsNotNone(geometry)
        assert geometry is not None
        self.assertEqual(geometry.cluster_size, CLUSTER)
        self.assertEqual(geometry.record_size, RECORD)
        self.assertEqual(geometry.mft_offset, MFT_LCN * CLUSTER)

    def test_rejects_non_ntfs_file(self):
        junk = self.base / "not_ntfs.bin"
        junk.write_bytes(b"\x00" * 512)
        with junk.open("rb") as stream:
            self.assertIsNone(read_geometry(stream))       # không phải ảnh NTFS
        with self.assertRaises(NtfsError):
            NtfsImage(junk)
        with self.assertRaises(OSError):
            NtfsImage(self.base / "missing.raw")

    def test_lists_files_with_resolved_paths(self):
        names = {entry.name for entry in self._open().files()}
        self.assertIn("1.db", names)
        self.assertIn("a.log", names)
        entry = self._open().find(lambda e: e.name == "1.db")[0]
        self.assertIn("_production", entry.path)
        self.assertTrue(entry.path.lower().endswith("core\\message\\1.db"))
        self.assertEqual(entry.size, len(BIG))

    def test_fragmented_file_has_several_runs(self):
        entry = self._open().find(lambda e: e.name == "1.db")[0]
        self.assertGreater(len(entry.runs), 1)
        capacity = sum(count for _lcn, count in entry.runs) * CLUSTER
        self.assertGreaterEqual(capacity, len(BIG))
        self.assertLess(capacity - len(BIG), 2 * CLUSTER)          # ít nhất 2 extent

    def test_read_head_and_iter_bytes_limit(self):
        image = self._open()
        entry = image.find(lambda e: e.name == "1.db")[0]
        self.assertEqual(image.read_head(entry, 16), BIG[:16])
        data = b"".join(image.iter_bytes(entry, limit=100))
        self.assertEqual(len(data), 100)
        self.assertEqual(data, BIG[:100])

    def test_copy_to_writes_exact_bytes(self):
        image = self._open()
        entry = image.find(lambda e: e.name == "1.db")[0]
        target = self.base / "copy.db"
        self.assertEqual(image.copy_to(entry, target), len(BIG))
        self.assertEqual(target.read_bytes(), BIG)

    def test_copy_to_stops_when_cancelled(self):
        image = self._open()
        entry = image.find(lambda e: e.name == "1.db")[0]
        target = self.base / "copy_stop.db"
        self.assertEqual(image.copy_to(entry, target, stop=lambda: True), 0)
        self.assertFalse(target.exists())

    def test_find_returns_empty_when_missing(self):
        self.assertEqual(self._open().find(lambda e: e.name == "nope.db"), [])

    def test_parse_runs_handles_end_sparse_and_truncated(self):
        self.assertEqual(_parse_runs(b"\x00"), [])
        self.assertEqual(_parse_runs(b"\x01\x05\x00"), [(-1, 5)])   # khoảng trống (sparse)
        self.assertEqual(_parse_runs(b"\x21\x01"), [])              # runlist bị cắt cụt


if __name__ == "__main__":
    unittest.main()
