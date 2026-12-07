"""Băm SHA-256 ảnh gốc trên luồng phụ: phải báo tiến độ để ảnh hàng chục GB không "đứng" ở 0 %."""
import hashlib
import tempfile
import threading
import time
import unittest
from pathlib import Path

from zalo_analyzer.core.jobs import _hash_async, _join_hash
from zalo_analyzer.core.reporter import Reporter


class HashProgressTests(unittest.TestCase):
    def test_hash_reports_progress_and_matches_sha256(self):
        with tempfile.TemporaryDirectory() as tmp:
            p = Path(tmp) / "img.tar"
            p.write_bytes(b"a" * (9 * 1024 * 1024))
            statuses: list[str] = []
            logs: list[str] = []
            rp = Reporter(log=logs.append, status=statuses.append)
            thread, box = _hash_async(p, rp)
            thread.join(30)
            self.assertEqual(box["sha"], hashlib.sha256(p.read_bytes()).hexdigest())
            self.assertTrue(any(s.startswith("Đang tính SHA-256 ảnh:") for s in statuses))
            self.assertIn("Đã băm 50 % ảnh gốc", logs)
            self.assertEqual(statuses[-1], "Đã tính xong SHA-256 ảnh, chờ kết quả phân tích")

    def test_hash_without_reporter(self):
        with tempfile.TemporaryDirectory() as tmp:
            p = Path(tmp) / "a.bin"
            p.write_bytes(b"xyz")
            thread, box = _hash_async(p)
            thread.join(10)
            self.assertEqual(box["sha"], hashlib.sha256(b"xyz").hexdigest())

    def test_hash_error_is_returned_not_raised(self):
        thread, box = _hash_async(Path("khong-ton-tai.img"))
        thread.join(10)
        self.assertIn("err", box)


class JoinHashTests(unittest.TestCase):
    def test_percent_of_hash_moves_final_stage(self):
        pcts: list[float] = []
        rp = Reporter(progress=pcts.append)
        box = {"pct": 40.0}
        thread = threading.Thread(target=lambda: time.sleep(0.6), daemon=True)
        thread.start()
        _join_hash(thread, box, rp)
        self.assertTrue(pcts)
        self.assertTrue(all(value >= 88 for value in pcts), pcts)   # nằm trong đoạn 88-100 %
        self.assertEqual(pcts[-1], 100.0)


if __name__ == "__main__":
    unittest.main()
