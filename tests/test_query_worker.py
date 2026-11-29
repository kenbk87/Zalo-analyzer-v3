"""Kiểm tra luồng truy vấn case DB khi giao diện chậm hoặc chưa mở kết quả."""
import queue
import time
import unittest

from zalo_analyzer.app.query_worker import QueryWorker


class ResultQueueTests(unittest.TestCase):
    def setUp(self):
        self.worker = QueryWorker()

    def tearDown(self):
        self.worker.close()
        self.worker._thread.join(5)

    def test_queue_is_bounded_and_drops_the_oldest(self):
        """Giao diện đọc chậm: hàng đợi có trần, kết quả cũ bị bỏ thay vì phình bộ nhớ."""
        size = self.worker._results.maxsize
        self.assertGreater(size, 0)                       # phải là hàng đợi có trần
        for i in range(size):
            self.worker._put((i, i, None))
        self.worker._put((10**6, "moi_nhat", None))        # một kết quả nữa: tràn

        items = []
        while True:
            try:
                items.append(self.worker._results.get_nowait())
            except queue.Empty:
                break
        self.assertEqual(len(items), size)
        self.assertEqual(items[0][0], 1)                  # mất đúng kết quả cũ nhất (token 0)
        self.assertEqual(items[-1][0], 10**6)             # kết quả mới luôn còn
        self.assertEqual(items[-1][1], "moi_nhat")

    def test_result_arrives_without_a_case_open(self):
        """Chưa mở kết quả: báo lỗi rõ ràng cho giao diện, không treo chờ."""
        self.worker.submit(7, lambda store: "khong_bao_gio")
        deadline = time.monotonic() + 5
        got = []
        while not got and time.monotonic() < deadline:
            got = self.worker.poll()
            time.sleep(0.01)
        self.assertTrue(got, "không có kết quả trả về: luồng truy vấn bị treo")
        token, value, error = got[0]
        self.assertEqual(token, 7)
        self.assertIsNone(value)
        self.assertIn("Chưa mở kết quả", error)

    def test_close_stops_the_thread(self):
        self.worker.close()
        self.worker._thread.join(5)
        self.assertFalse(self.worker._thread.is_alive())


if __name__ == "__main__":
    unittest.main()