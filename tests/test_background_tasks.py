"""Test các tác vụ nền mới: JobRunner.task và các use case chạy nền."""
from __future__ import annotations

import tempfile
import threading
import unittest
from pathlib import Path
from types import SimpleNamespace


def _collect(events: list, done: threading.Event):
    def listener(event, payload=None):
        events.append((event, payload))
        if event in ("done", "error", "cancelled"):
            done.set()
    return listener


class JobRunnerTaskTests(unittest.TestCase):
    def test_task_runs_in_worker_thread_and_emits_done(self) -> None:
        from zalo_analyzer.qt.infrastructure.job_runner import JobRunner

        runner = JobRunner()
        events: list = []
        done = threading.Event()
        seen: dict = {}

        def work(rp):
            seen["thread"] = threading.current_thread().name
            rp.status("đang chạy")
            rp.progress(50)
            return {"value": 42}

        runner.task("Việc thử", "demo", work, _collect(events, done))
        self.assertTrue(done.wait(5), "tác vụ nền không kết thúc")
        self.assertEqual(events[-1], ("done", {"value": 42}))
        self.assertNotEqual(seen["thread"], threading.current_thread().name)
        self.assertIn("status", [e for e, _ in events])
        self.assertEqual(runner.active(), [])

    def test_task_error_is_reported_as_error_event(self) -> None:
        from zalo_analyzer.qt.infrastructure.job_runner import JobRunner

        runner = JobRunner()
        events: list = []
        done = threading.Event()

        def boom(rp):
            raise RuntimeError("hỏng có chủ đích")

        runner.task("Việc lỗi", "demo", boom, _collect(events, done))
        self.assertTrue(done.wait(5))
        self.assertEqual(events[-1][0], "error")
        self.assertIn("hỏng có chủ đích", str(events[-1][1]))


class BackgroundUseCaseTests(unittest.TestCase):
    def test_case_history_reports_progress_and_result(self) -> None:
        from zalo_analyzer.qt.application.case_history import CaseHistoryUseCase
        from zalo_analyzer.qt.infrastructure.job_runner import JobRunner

        class Repo:
            def verify_integrity(self, case, progress=None):
                if progress:
                    progress(50)
                return {"ok": True, "message": "khớp"}

            def audit_entries(self, case):
                return [{"action": "start"}]

        events: list = []
        done = threading.Event()
        use = CaseHistoryUseCase(Repo(), JobRunner())
        use.execute_async(Path("x.zalocase.sqlite"), _collect(events, done))
        self.assertTrue(done.wait(5))
        event, payload = events[-1]
        self.assertEqual(event, "done")
        self.assertEqual(payload["integrity"]["message"], "khớp")
        self.assertEqual(payload["entries"], [{"action": "start"}])
        self.assertIn("progress", [e for e, _ in events])

    def test_package_async_returns_path_and_hash(self) -> None:
        from zalo_analyzer.qt.application.package_case import PackageCaseUseCase
        from zalo_analyzer.qt.infrastructure.job_runner import JobRunner

        class Repo:
            def audit_entries(self, case):
                return []

        with tempfile.TemporaryDirectory() as tmp:
            case = Path(tmp) / "a.zalocase.sqlite"
            case.write_bytes(b"case-db")
            out = Path(tmp) / "pkg.zip"
            events: list = []
            done = threading.Event()
            PackageCaseUseCase(Repo(), JobRunner()).execute_async(
                case, out, _collect(events, done))
            self.assertTrue(done.wait(5))
            event, payload = events[-1]
            self.assertEqual(event, "done")
            self.assertTrue(out.is_file())
            self.assertEqual(len(payload["sha256"]), 64)

    def test_export_case_list_writes_csv(self) -> None:
        from zalo_analyzer.qt.application.export_case_list import ExportCaseListUseCase
        from zalo_analyzer.qt.infrastructure.job_runner import JobRunner

        rows = [SimpleNamespace(
            display_name="Hồ sơ A", platform="android", messages=10,
            recovered=2, conversations=3, contacts=4, calls=5,
            state_label="Đang mở", priority_label="Bình thường",
            tags=("khẩn",), updated_at="2026-01-01 00:00:00",
            case_path=Path("a.zalocase.sqlite"))]
        with tempfile.TemporaryDirectory() as tmp:
            out = Path(tmp) / "list.csv"
            events: list = []
            done = threading.Event()
            ExportCaseListUseCase(JobRunner()).execute_async(
                rows, out, _collect(events, done))
            self.assertTrue(done.wait(5))
            self.assertEqual(events[-1][0], "done")
            text = out.read_text(encoding="utf-8-sig")
            self.assertIn("Hồ sơ A", text)
            self.assertIn("Tên,Nền tảng,Tin nhắn", text)


if __name__ == "__main__":  # pragma: no cover
    unittest.main()
