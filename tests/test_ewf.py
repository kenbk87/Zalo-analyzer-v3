"""Kiểm thử bộ đọc ảnh E01 (EWF1) và tích hợp với bộ đọc NTFS."""
from __future__ import annotations

import random
import tempfile
import unittest
from pathlib import Path

from tests.ewf_fixture import build_ewf_image
from tests.ntfs_fixture import build_ntfs_image
from zalo_analyzer.core.evidence.ewf import (
    EwfError,
    EwfImage,
    is_ewf_image,
    iter_sections,
    segment_number,
    segment_paths,
)
from zalo_analyzer.core.evidence.ntfs import NtfsImage

CHUNK = 32768
RAW = random.Random(7).randbytes(200_000)          # dữ liệu khó nén → chunk nén vẫn lớn
PADDED = RAW + bytes(-len(RAW) % CHUNK)


class EwfReaderTest(unittest.TestCase):
    def setUp(self) -> None:
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)               # ảnh đóng trước khi xoá thư mục (LIFO)
        self.base = Path(tmp.name)

    def _build(self, **kwargs) -> list[Path]:
        return build_ewf_image(self.base / "disk.E01", RAW, **kwargs)

    def _open(self, segments: list[Path]) -> EwfImage:
        image = EwfImage(segments[0])
        self.addCleanup(image.close)
        return image

    def test_recognises_segment_files(self) -> None:
        segments = self._build(segments=2)
        self.assertEqual(len(segments), 2)
        self.assertEqual([p.name for p in segments], ["disk.E01", "disk.E02"])
        self.assertTrue(is_ewf_image(segments[1]))
        self.assertEqual([p.name for p in segment_paths(segments[1])], ["disk.E01", "disk.E02"])
        junk = self.base / "junk.bin"
        junk.write_bytes(b"\x00" * 64)
        self.assertFalse(is_ewf_image(junk))
        self.assertFalse(is_ewf_image(self.base / "missing.E01"))

    def test_segment_paths_continue_after_e99(self) -> None:
        for name in ("disk.E01", "disk.E99", "disk.EAA", "disk.EAB", "disk.ECG", "disk.FAA"):
            (self.base / name).write_bytes(b"")
        self.assertEqual(segment_number("158"), 158)
        self.assertEqual(segment_number("AA", "E"), 100)
        self.assertEqual(segment_number("CG", "E"), 158)
        self.assertEqual(segment_number("AA", "F"), 776)
        self.assertIsNone(segment_number("1x"))
        names = [path.name for path in segment_paths(self.base / "disk.ECG")]
        self.assertEqual(names, ["disk.E01", "disk.E99", "disk.EAA", "disk.EAB",
                                 "disk.ECG", "disk.FAA"])

    def test_reads_table_without_trailing_end_entry(self) -> None:
        image = self._open(self._build(tail_entry=False, segments=2))
        self.assertEqual(image.read(), PADDED)         # chunk cuối chạy tới hết vùng sectors
        self.assertEqual(image.bad_chunks, 0)
        self.assertFalse(image.warnings)

    def test_reads_whole_image_across_segments(self) -> None:
        image = self._open(self._build(segments=3))
        self.assertEqual(image.segment_count, 3)
        self.assertEqual(image.chunk_size, CHUNK)
        self.assertEqual(image.read(), PADDED)
        self.assertEqual(image.read(), b"")                  # đã ở cuối ảnh

    def test_random_access_matches_bytes(self) -> None:
        image = self._open(self._build(segments=2))
        for offset, size in ((0, 16), (1000, 5000), (CHUNK - 8, 32), (120_000, 90_000), (199_990, 64)):
            image.seek(offset)
            self.assertEqual(image.read(size), PADDED[offset:offset + size], f"offset {offset}")
        self.assertEqual(image.tell(), 199_990 + 64)

    def test_reads_uncompressed_chunks(self) -> None:
        image = self._open(self._build(compress=False, segments=2))
        self.assertEqual(image.read(), PADDED)
        self.assertEqual(image.bad_chunks, 0)

    def test_reads_absolute_table_offsets(self) -> None:
        image = self._open(self._build(offsets="absolute", segments=2))
        self.assertEqual(image.read(), PADDED)
        self.assertFalse(image.warnings)

    def test_reads_table_with_base_offset(self) -> None:
        image = self._open(self._build(offsets="based", segments=2))
        self.assertEqual(image.read(), PADDED)
        self.assertFalse(image.warnings)

    def test_rejects_file_without_ewf_signature(self) -> None:
        junk = self.base / "junk.E01"
        junk.write_bytes(b"NOT-EWF!" + b"\x00" * 200)
        with self.assertRaises(EwfError):
            EwfImage(junk)
        with self.assertRaises(OSError):
            EwfImage(self.base / "missing.E01")

    def test_missing_segment_is_reported(self) -> None:
        segments = self._build(segments=3)
        segments[1].unlink()
        image = self._open([segments[0]])
        self.assertTrue(any("phân đoạn" in warning.lower() for warning in image.warnings))
        self.assertLess(len(image.read()), len(PADDED))

    def test_corrupt_compressed_chunk_is_zero_filled(self) -> None:
        segments = self._build(segments=2)
        with segments[0].open("rb") as handle:
            sections = list(iter_sections(handle, segments[0].stat().st_size))
        sectors = [s for s in sections if s.type == "sectors"][0]
        data = bytearray(segments[0].read_bytes())
        data[sectors.data_offset + 5000:sectors.data_offset + 5064] = bytes(64)
        segments[0].write_bytes(bytes(data))
        image = self._open(segments)
        image.seek(0)
        self.assertEqual(image.read(64), bytes(64))           # chunk hỏng → đọc ra số 0
        self.assertEqual(image.bad_chunks, 1)
        image.seek(CHUNK)
        self.assertEqual(image.read(16), PADDED[CHUNK:CHUNK + 16])

    def test_chunk_cache_is_bounded(self) -> None:
        image = self._open(self._build(segments=1))
        for offset in range(0, 10 * CHUNK, CHUNK):
            image.seek(offset)
            image.read(16)
        self.assertLessEqual(len(image._cache), 8)

    def test_ntfs_image_reads_through_ewf(self) -> None:
        ntfs = build_ntfs_image(self.base / "disk.raw", {
            "ZaloData/Database/_production/1/Core/Message/1.db": b"message-table" * 400,
            "ZaloData/logs/a.log": b"hello",
        })
        segments = build_ewf_image(self.base / "evidence.E01", ntfs.read_bytes(), segments=6)
        ewf = EwfImage(segments[0])
        image = NtfsImage(segments[0], stream=ewf)
        names = {entry.name for entry in image.files()}
        self.assertIn("1.db", names)
        entry = image.find(lambda item: item.name == "1.db")[0]
        self.assertEqual(image.read_head(entry, 8), b"message-")
        image.close()
        self.assertTrue(ewf.closed)


if __name__ == "__main__":
    unittest.main()
