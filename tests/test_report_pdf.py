"""Test xuất PDF tóm tắt hồ sơ (Qt, không cần Word)."""
from __future__ import annotations

import os
import tempfile
import unittest
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

try:  # pragma: no cover - phụ thuộc môi trường
    from PySide6.QtWidgets import QApplication
except ImportError:  # pragma: no cover
    QApplication = None  # type: ignore[assignment]


@unittest.skipUnless(QApplication is not None, "chưa cài PySide6")
class ReportPdfTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.app = QApplication.instance() or QApplication([])

    def test_create_summary_pdf(self) -> None:
        from zalo_analyzer.qt.infrastructure.report_pdf import ReportPdfService

        with tempfile.TemporaryDirectory() as tmp:
            out = ReportPdfService().create({
                "ten_ho_so": "Hồ sơ kiểm thử",
                "trang_thai_ho_so": "Đã đóng",
                "ly_do_dong": "Đã hoàn tất",
                "phuong_phap": "Trích xuất có kiểm chứng SHA-256.",
                "gioi_han": "Không phục hồi được dữ liệu đã bị ghi đè.",
                "lich_su_trang_thai": [
                    {"thoi_gian": "2026-01-01T00:00:00+00:00",
                     "tu": "Đang mở", "den": "Đã đóng",
                     "ly_do": "Xong", "nguoi_thuc_hien": "a@example.com"},
                ],
            }, Path(tmp) / "summary")
            self.assertEqual(out.suffix, ".pdf")
            self.assertTrue(out.is_file())
            self.assertGreater(out.stat().st_size, 500)
            self.assertEqual(out.read_bytes()[:5], b"%PDF-")


if __name__ == "__main__":  # pragma: no cover
    unittest.main()
