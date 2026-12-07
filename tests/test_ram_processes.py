"""Kiểm thử bộ tái dựng tiến trình từ ảnh RAM (pool tag `Proc` + tự học offset _EPROCESS)."""
from __future__ import annotations

import io
import tempfile
import unittest
from pathlib import Path

from tests.ram_fixture import build_ram_image
from zalo_analyzer.core.evidence.ram_processes import (
    FILETIME_EPOCH,
    ProcessScan,
    filetime_to_ms,
    scan_processes,
)

CREATED_MS = 1_700_000_000_000
CREATED_FT = CREATED_MS * 10_000 + FILETIME_EPOCH
PROCESSES = [
    (4, 0, "System", CREATED_FT),
    (612, 4, "smss.exe", CREATED_FT + 1_000_000),
    (812, 612, "Zalo.exe", CREATED_FT + 2_000_000),
    (1204, 812, "ZaloHelper.exe", CREATED_FT + 3_000_000),
    (2048, 812, "chrome.exe", None),
    (5324, 4, "explorer.exe", CREATED_FT + 4_000_000),
]


class RamProcessTest(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.base = Path(self._tmp.name)

    def _image(self, arch: str = "x64", processes=PROCESSES, **kwargs) -> Path:
        return build_ram_image(self.base / f"mem_{arch}.raw", processes, arch=arch, **kwargs)

    def test_zalo_processes_are_flagged_for_disk_correlation(self) -> None:
        scan = scan_processes(self._image())
        self.assertEqual([(p.pid, p.name) for p in scan.zalo_processes()],
                         [(812, "Zalo.exe"), (1204, "ZaloHelper.exe")])
        self.assertIn("Zalo: Zalo.exe (PID 812), ZaloHelper.exe (PID 1204)", scan.describe())
        # Ghi chú phải nói rõ vì sao bảng tiến trình liên quan tới việc lấy khóa UIN của DB trên ổ cứng.
        self.assertTrue(any("Dò khóa từ ảnh RAM" in note for note in scan.notes))

    def test_processes_without_zalo_point_to_other_key_sources(self) -> None:
        procs = [(4, 0, "System", CREATED_FT), (612, 4, "smss.exe", CREATED_FT + 1),
                 (5324, 4, "explorer.exe", CREATED_FT + 2)]
        scan = scan_processes(self._image(processes=procs))
        self.assertEqual(scan.zalo_processes(), [])
        self.assertIn("không thấy tiến trình Zalo", scan.describe())
        self.assertTrue(any("pagefile.sys" in note for note in scan.notes))

    def test_rebuilds_processes_from_x64_pool_tags(self) -> None:
        scan = scan_processes(self._image())
        found = [(p.pid, p.ppid, p.name) for p in scan.processes]
        self.assertEqual(found, [(4, 0, "System"), (612, 4, "smss.exe"), (812, 612, "Zalo.exe"),
                                 (1204, 812, "ZaloHelper.exe"), (2048, 812, "chrome.exe"),
                                 (5324, 4, "explorer.exe")])
        self.assertEqual(scan.offsets["ImageFileName"], 0x450)
        self.assertEqual(scan.offsets["UniqueProcessId"], 0x2e0)
        self.assertEqual(scan.offsets["InheritedFromUniqueProcessId"], 0x3e8)
        self.assertEqual(scan.tags, len(PROCESSES))
        self.assertFalse(scan.truncated)
        self.assertEqual(scan.processes[2].created_ms, CREATED_MS + 200)
        self.assertIsNone(scan.processes[4].created_ms)

    def test_rebuilds_processes_from_x86_pool_tags(self) -> None:
        scan = scan_processes(self._image("x86"))
        self.assertEqual([p.name for p in scan.processes][:3], ["System", "smss.exe", "Zalo.exe"])
        self.assertEqual(scan.offsets["UniqueProcessId"], 0x2e0)

    def test_stream_input_avoids_raw_copy(self) -> None:
        image = self._image()
        with open(image, "rb") as handle:
            scan = scan_processes("mem.raw", stream=io.BytesIO(handle.read()))
        self.assertEqual(len(scan.processes), len(PROCESSES))
        self.assertEqual(scan.offsets["UniqueProcessId"], 0x2e0)

    def test_small_or_empty_image_is_reported(self) -> None:
        small = self.base / "small.raw"
        small.write_bytes(b"\x00" * 400)
        self.assertIn("quá nhỏ", scan_processes(small).notes[0])

    def test_image_without_pool_tags_is_reported(self) -> None:
        image = self.base / "noise.raw"
        image.write_bytes(bytes(range(256)) * 4096)
        scan = scan_processes(image)
        self.assertEqual(scan.processes, [])
        self.assertTrue(any("Proc" in note for note in scan.notes))

    def test_candidate_limit_is_reported(self) -> None:
        scan = scan_processes(self._image(), max_candidates=6)
        self.assertTrue(scan.truncated)
        self.assertTrue(scan.processes)

    def test_stop_signal_stops_scanning(self) -> None:
        scan = scan_processes(self._image(), stop=lambda: True)
        self.assertEqual(scan.processes, [])
        self.assertTrue(any("Dừng quét" in note for note in scan.notes))

    def test_rebuilds_from_real_x64_pool_header(self) -> None:
        # Header pool x64 thật: 16 byte, tag "Proc" ở +4 nên đối tượng nằm ở tag+12.
        image = build_ram_image(self.base / "mem_real.raw", PROCESSES, delta=12)
        scan = scan_processes(image)
        self.assertEqual([(p.pid, p.name) for p in scan.processes][:3],
                         [(4, "System"), (612, "smss.exe"), (812, "Zalo.exe")])
        self.assertEqual(scan.offsets["ImageFileName"], 0x450)
        self.assertEqual(scan.offsets["UniqueProcessId"], 0x2e0)
        self.assertEqual(len(scan.processes), len(PROCESSES))

    def test_fifteen_character_names_are_kept(self) -> None:
        # ImageFileName là mảng 15 byte: tên đúng 15 ký tự không có NUL, không được cắt bớt.
        processes = [(4, 0, "System", CREATED_FT),
                     (512, 4, "SecurityHealthS", CREATED_FT + 1_000_000),
                     (612, 4, "smss.exe", CREATED_FT + 2_000_000),
                     (712, 612, "Zalo.exe", None)]
        scan = scan_processes(build_ram_image(self.base / "mem_long.raw", processes, delta=12))
        names = [p.name for p in scan.processes]
        self.assertIn("SecurityHealthS", names)
        self.assertEqual(len(names), len(processes))

    def test_pid_only_table_when_names_are_wiped(self) -> None:
        stripped = [(pid, ppid, "", created) for pid, ppid, _name, created in PROCESSES]
        scan = scan_processes(build_ram_image(self.base / "mem_noname.raw", stripped, delta=12))
        self.assertEqual([p.pid for p in scan.processes], [4, 612, 812, 1204, 2048, 5324])
        self.assertTrue(all(not p.name for p in scan.processes))
        self.assertNotIn("ImageFileName", scan.offsets)
        self.assertTrue(any("ImageFileName" in note for note in scan.notes))
        self.assertIn("chưa rõ tên", scan.describe())

    def test_learns_through_proc_string_noise(self) -> None:
        # Ảnh RAM thật có rất nhiều chuỗi "Proc" trong mã/dữ liệu; bộ dò phải bỏ qua chúng.
        processes = [(100 + index * 4, 4, f"proc{index}.exe", CREATED_FT + index)
                     for index in range(40)]
        scan = scan_processes(build_ram_image(self.base / "mem_noise.raw", processes,
                                              decoys=1500))
        self.assertEqual(scan.offsets["UniqueProcessId"], 0x2e0)
        self.assertEqual(scan.offsets["ImageFileName"], 0x450)
        pids = {proc.pid for proc in scan.processes}
        self.assertTrue({pid for pid, _ppid, _name, _created in processes} <= pids)

    def test_scan_describe_summarises(self) -> None:
        scan = scan_processes(self._image())
        self.assertIn("6 tiến trình", scan.describe())
        self.assertEqual(ProcessScan().describe(), "Không dựng lại được tiến trình nào từ ảnh RAM.")

    def test_filetime_bounds(self) -> None:
        self.assertEqual(filetime_to_ms(CREATED_FT), CREATED_MS)
        self.assertIsNone(filetime_to_ms(0))
        self.assertIsNone(filetime_to_ms(FILETIME_EPOCH * 100))


if __name__ == "__main__":
    unittest.main()
