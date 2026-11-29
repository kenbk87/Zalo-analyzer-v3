'''Kiểm thử bộ đo CPU/RAM dùng cho bảng theo dõi tiến trình (chỉ thư viện chuẩn).'''
import os
import time
import unittest

from zalo_analyzer.core.procmon import UsageMeter, hhmmss, sample


class SampleTests(unittest.TestCase):
    def setUp(self):
        if sample(os.getpid()) is None:
            self.skipTest('hệ điều hành này không đọc được số đo tiến trình')

    def test_own_process_reports_cpu_time_memory_and_threads(self):
        cpu, rss, threads = sample(os.getpid())
        self.assertGreaterEqual(cpu, 0.0)
        self.assertGreater(rss, 0.0)
        self.assertGreaterEqual(threads or 0, 1)         # tiến trình nào cũng có ít nhất một luồng

    def test_unknown_pid_is_none_not_an_error(self):
        self.assertIsNone(sample(999_999_999))

    def test_first_reading_has_no_cpu_percent_yet(self):
        meter = UsageMeter()
        first = meter.read(os.getpid())
        self.assertGreater(first['rss_mb'], 0.0)
        self.assertGreaterEqual(first['threads'] or 0, 1)
        self.assertEqual(first['cpu_pct'], 0.0)          # chưa có mốc để so sánh

    def test_missing_pid_is_none(self):
        meter = UsageMeter()
        self.assertIsNone(meter.read(None))
        self.assertIsNone(meter.read(999_999_999))

    def test_busy_process_shows_high_cpu_percent(self):
        meter = UsageMeter()
        meter.read(os.getpid())
        end = time.monotonic() + 0.3
        while time.monotonic() < end:                    # bận hết một nhân
            pass
        usage = meter.read(os.getpid())
        # 100 % = toàn bộ máy: bận một nhân trên máy N nhân ~ 100/N %. Ngưỡng dưới rất rộng để không
        # phụ thuộc lúc máy đang tải, nhưng phải thấy rõ đây là phần trăm của cả máy.
        self.assertGreater(usage['cpu_pct'], 50.0 / (os.cpu_count() or 1))
        self.assertLessEqual(usage['cpu_pct'], 100.0)

    def test_one_full_core_never_exceeds_one_hundred(self):
        meter = UsageMeter(cpus=4)                       # giả lập máy 4 nhân để số đo ổn định
        meter.read(os.getpid())
        end = time.monotonic() + 0.25
        while time.monotonic() < end:
            pass
        usage = meter.read(os.getpid())
        self.assertGreater(usage['cpu_pct'], 5.0)        # bận 1 nhân / 4 nhân ~ 25 %
        self.assertLessEqual(usage['cpu_pct'], 100.0)


class ControllerRowTests(unittest.TestCase):
    """Bảng theo dõi trên giao diện lấy số liệu từ controller: mỗi tác vụ đang chạy là một dòng."""

    class View:
        def append_logs(self, lines): pass
        def set_tasks(self, *a): pass
        def set_process_rows(self, rows): pass

    def test_running_task_becomes_one_row_with_elapsed_time(self):
        from zalo_analyzer.app import controller as ctl
        from zalo_analyzer.core.tasks import Task

        if sample(os.getpid()) is None:
            self.skipTest('hệ điều hành này không đọc được số đo tiến trình')

        class Process:
            pid = os.getpid()

        controller = ctl.AppController(self.View())
        task = Task(1, 'analyze', 'Phân tích Zalo_2024.zip', Process())
        task.started = time.monotonic() - 5.0
        controller.runner.tasks[1] = task
        rows = controller.process_rows()
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]['pid'], os.getpid())
        self.assertGreaterEqual(rows[0]['seconds'], 5.0)
        self.assertGreater(rows[0]['ram_mb'], 0.0)

    def test_no_task_means_no_row(self):
        from zalo_analyzer.app import controller as ctl

        controller = ctl.AppController(self.View())
        self.assertEqual(controller.process_rows(), [])


class FormatTests(unittest.TestCase):
    def test_hhmmss(self):
        self.assertEqual(hhmmss(0), '00:00')
        self.assertEqual(hhmmss(42.9), '00:42')
        self.assertEqual(hhmmss(3725), '1:02:05')
        self.assertEqual(hhmmss(-3), '00:00')