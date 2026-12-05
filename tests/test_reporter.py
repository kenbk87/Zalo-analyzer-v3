import unittest

from zalo_analyzer.core.reporter import Reporter


class ReporterTests(unittest.TestCase):
    def setUp(self):
        self.pct: list[float] = []
        self.stages: list[str] = []
        self.rp = Reporter(progress=self.pct.append, status=self.stages.append)

    def test_stage_maps_progress_into_its_span(self):
        with self.rp.stage("a", 0, 50):
            self.rp.emit(100)
        with self.rp.stage("b", 50, 100):
            self.rp.emit(0)
            with self.rp.stage("c", 0, 50):
                self.rp.emit(100)
        self.assertEqual(self.stages, ["a", "b", "c"])
        self.assertEqual(self.pct, [50.0, 50.0, 75.0])       # lồng nhau được nhân dồn

    def test_progress_never_goes_backwards(self):
        self.rp.emit(90)
        self.rp.emit(10)          # bước sau báo lại từ đầu: giữ mốc cũ, thanh không giật lùi
        self.rp.emit(95)
        self.assertEqual(self.pct, [90.0, 95.0])

    def test_emit_clamps_and_ignores_garbage(self):
        self.rp.emit(200)
        self.rp.emit(None)
        self.rp.emit("x")
        self.assertEqual(self.pct, [100.0])

    def test_stage_span_is_restored(self):
        with self.rp.stage("a", 0, 10):
            pass
        self.rp.emit(30)
        self.assertEqual(self.pct, [30.0])


if __name__ == "__main__":
    unittest.main()
