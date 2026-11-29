import queue
import threading
import time
import unittest

from zalo_analyzer.core.tasks import Task, TaskRunner

JOBS = "zalo_analyzer.core.jobs"


class Harness:
    def __init__(self):
        self.ui: "queue.Queue" = queue.Queue()
        self.logs, self.progress, self.finished = [], [], []
        self.runner = TaskRunner(self.ui.put)
        self.done = threading.Event()

    def start(self, params, kind="analyze", func="selftest_job"):
        return self.runner.start(kind, "test", JOBS, func, params, self.logs.append, self.progress.append, self._finish)

    def _finish(self, task, status, payload):
        self.finished.append((task.id, status, payload))

    def pump(self, until, timeout=60):
        end = time.monotonic() + timeout
        while time.monotonic() < end and not until():
            try:
                self.ui.get(timeout=0.1)()
            except queue.Empty:
                pass
        return until()


class TaskRunnerTests(unittest.TestCase):
    def test_success_streams_logs_and_progress(self):
        h = Harness()
        h.start({"steps": 4, "delay": 0.02, "echo": "xin chào"})
        self.assertTrue(h.pump(lambda: h.finished))
        _, status, payload = h.finished[0]
        self.assertEqual((status, payload), ("done", {"ok": True, "echo": "xin chào"}))
        self.assertEqual(h.logs, [f"bước {i}" for i in range(1, 5)])
        self.assertEqual(h.progress[-1], 100.0)

    def test_error_is_reported_with_traceback(self):
        h = Harness()
        h.start({"steps": 1, "delay": 0, "fail": True})
        self.assertTrue(h.pump(lambda: h.finished))
        _, status, payload = h.finished[0]
        self.assertEqual(status, "error")
        self.assertIn("lỗi giả lập", payload)

    def test_cancel_terminates_process(self):
        h = Harness()
        task = h.start({"steps": 1000, "delay": 0.05})
        time.sleep(1.5)                                  # chờ tiến trình con khởi động
        started = time.monotonic()
        h.runner.cancel(task)
        self.assertTrue(h.pump(lambda: h.finished, timeout=15))
        self.assertEqual(h.finished[0][1], "cancelled")
        self.assertLess(time.monotonic() - started, 10)
        self.assertFalse(task.process.is_alive())
        self.assertEqual(h.runner.running(), [])

    def test_several_tasks_run_concurrently(self):
        h = Harness()
        h.start({"steps": 3, "delay": 0.05, "echo": 1}, kind="export")
        h.start({"steps": 3, "delay": 0.05, "echo": 2}, kind="report")
        self.assertEqual(len(h.runner.running()), 2)
        self.assertTrue(h.pump(lambda: len(h.finished) == 2))
        self.assertEqual(sorted(p["echo"] for _, s, p in h.finished if s == "done"), [1, 2])

    def test_unknown_job_is_an_error_not_a_hang(self):
        h = Harness()
        h.start({}, func="khong_ton_tai")
        self.assertTrue(h.pump(lambda: h.finished))
        self.assertEqual(h.finished[0][1], "error")


class StubProcess:
    """Tiến trình giả: không tạo ống/process thật (môi trường sandbox chặn Win32 pipe)."""

    def __init__(self, alive: bool = False, exitcode: int | None = -9):
        self._alive, self.exitcode = alive, exitcode

    def is_alive(self) -> bool:
        return self._alive

    def join(self, timeout=None) -> None:
        return None


class StubQueue:
    """Hàng đợi giả: hết thông điệp thì ném đúng lỗi mà mp.Queue ném khi đường ống đã đóng."""

    def __init__(self, items=(), error=EOFError):
        self.items, self.error = list(items), error

    def get(self, timeout=None):
        if self.items:
            return self.items.pop(0)
        raise self.error()


class PumpTests(unittest.TestCase):
    """Đường ống đóng mà không có 'done'/'error' không được làm luồng đọc chết im lặng (giao diện treo ở 100%)."""

    def _run(self, task: Task, q) -> list:
        finished: list = []
        runner = TaskRunner(lambda cb: cb())
        with runner._lock:
            runner.tasks[task.id] = task
        runner._pump(task, q, lambda m: None, lambda p: None, lambda t, s, p: finished.append((s, p)))
        return finished

    def test_closed_pipe_reports_error_instead_of_hanging(self):
        task = Task(1, "analyze", "test", StubProcess(alive=False, exitcode=-9))
        finished = self._run(task, StubQueue(error=EOFError))
        self.assertEqual(len(finished), 1)                        # luôn có đúng một sự kiện kết thúc
        self.assertEqual(finished[0][0], "error")
        self.assertIn("-9", finished[0][1])
        self.assertEqual(TaskRunner(lambda cb: cb()).running(), [])

    def test_closed_pipe_after_cancel_is_cancelled(self):
        task = Task(2, "analyze", "test", StubProcess(alive=False, exitcode=1))
        task.cancelled = True
        finished = self._run(task, StubQueue(error=OSError))
        self.assertEqual(finished[0], ("cancelled", None))

    def test_done_message_still_wins(self):
        task = Task(3, "analyze", "test", StubProcess(alive=False, exitcode=0))
        finished = self._run(task, StubQueue(items=[("done", {"ok": True})], error=EOFError))
        self.assertEqual(finished[0], ("done", {"ok": True}))


if __name__ == "__main__":
    unittest.main()
