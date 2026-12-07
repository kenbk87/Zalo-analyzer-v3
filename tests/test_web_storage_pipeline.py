"""Kiểm thử tích hợp: bước thu LevelDB trong đường ống phân tích thật (analyze_job)."""
from __future__ import annotations

import shutil
import tempfile
import unittest
from pathlib import Path

from tests.leveldb_fixture import build_log
from zalo_analyzer.core.jobs import analyze_job
from zalo_analyzer.core.reporter import Reporter
from zalo_analyzer.core.store.case_store import CaseStore

CORPUS = Path(__file__).resolve().parent / "corpus" / "ios"


class LevelDbStageTest(unittest.TestCase):
    """Kho KV iOS nằm sâu trong container; đường ống phải leo lên tận container để tìm thấy."""

    def setUp(self) -> None:
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.source = self.root / "ios"
        shutil.copytree(CORPUS, self.source)
        container = self.source / "private" / "var" / "mobile" / "Containers" / "Data" / "Application"
        kv = container / "UUID-1" / "Documents" / "KVChat" / "ChatSeen" / "129481103"
        kv.mkdir(parents=True)
        (kv / "CURRENT").write_text("MANIFEST-000002\n", encoding="utf-8")
        (kv / "MANIFEST-000002").write_bytes(b"")
        build_log(kv / "000003.log", [
            (10, [(b"LastMsg_100_0", b"\x08\x96\x01"), (b"chatDraft_100", b"xin chao")]),
            (12, [(b"chatDraft_100", None)]),          # nháp bị xoá, chỉ còn trong .log
        ])

    def analyze(self) -> Path:
        case_dir, work = self.root / "cases", self.root / "work"
        case_dir.mkdir()
        work.mkdir()
        out = analyze_job(Reporter(), {"source": str(self.source), "work_dir": str(work),
                                       "case_dir": str(case_dir), "recover": True, "case_name": "kv"})
        return Path(out["case_path"])

    def test_kv_store_reaches_case_database(self) -> None:
        case = self.analyze()
        store = CaseStore(case)
        try:
            rows = store.con.execute(
                "SELECT kind, key, deleted FROM web_storage ORDER BY key").fetchall()
            meta = store.meta()
        finally:
            store.close()
        self.assertEqual(meta["web_storage_total"], 2)
        self.assertEqual(rows, [("app_kv", "LastMsg_100_0", 0), ("app_kv", "chatDraft_100", 1)])
        self.assertEqual(meta["web_storage"]["kinds"], {"app_kv": 2})
        self.assertGreaterEqual(meta["web_storage"]["counts"]["deleted"], 1)


if __name__ == "__main__":
    unittest.main()
