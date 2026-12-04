"""Test tạo báo cáo .docx: docxtpl chuẩn và dự phòng python-docx."""
from __future__ import annotations

import html
import re
import sys
import tempfile
import unittest
import zipfile
from pathlib import Path
from unittest.mock import patch

from zalo_analyzer.core.services.report_service import ReportService


ROOT = Path(__file__).resolve().parents[1]
TEMPLATE = ROOT / "ZaloAnalyzer_Report.docx"
CONTEXT = {
    "phien_ban_tool": "Zalo Analyzer 3.0",
    "thoi_diem_phan_tich": "2026-01-01 00:00:00 UTC",
    "nen_tang": "iOS",
    "so_tk_zalo": "1",
    "id_chu_tk": "123",
    "ten_chu_tk": "Nguyễn Văn A",
    "so_hoi_thoai": "2",
    "so_tin_nhan": "3",
    "mui_gio": "UTC+7",
    "sha256_anh": "abc",
    "so_ho_so": "HS-1",
    "chu_thiet_bi": "Chủ A",
    "thiet_bi": "iPhone",
    "giam_dinh_vien": "Giám định A",
    "trang_thai_ho_so": "Đang mở",
    "nhan_ho_so": "khẩn, đối chiếu",
    "muc_uu_tien": "Cao",
    "ly_do_dong": "",
    "nguoi_dong": "",
    "thoi_diem_dong": "",
    "lich_su_trang_thai": [],
    "phuong_phap": "Phương pháp kiểm thử",
    "gioi_han": "Giới hạn kiểm thử",
}


def _text_of(path: Path) -> str:
    from docx import Document
    doc = Document(str(path))
    return "\n".join(p.text for p in doc.paragraphs)


class ReportExportTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        if not TEMPLATE.is_file():
            raise unittest.SkipTest("thiếu mẫu ZaloAnalyzer_Report.docx")

    def test_docxtpl_renders_template(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            out = ReportService(TEMPLATE).create(CONTEXT, Path(tmp) / "report.docx")
            text = _text_of(out)
            self.assertIn("Nguyễn Văn A", text)
            self.assertIn("HS-1", text)
            self.assertIn("Giám định A", text)
            self.assertIn("khẩn, đối chiếu", text)
            self.assertIn("Phương pháp kiểm thử", text)
            self.assertNotIn("{{", text)

    def test_python_docx_fallback_fills_simple_placeholders(self) -> None:
        with tempfile.TemporaryDirectory() as tmp, patch.dict(
                sys.modules, {"docxtpl": None}):
            out = ReportService(TEMPLATE).create(CONTEXT, Path(tmp) / "report.docx")
            text = _text_of(out)
            self.assertIn("Nguyễn Văn A", text)
            self.assertIn("HS-1", text)
            self.assertIn("Phương pháp kiểm thử", text)
            self.assertNotIn("{{", text)

    def test_default_template_contains_lifecycle_fields(self) -> None:
        from zalo_analyzer.qt.infrastructure.report_template import ensure_report_template
        template = ensure_report_template()
        with zipfile.ZipFile(template) as package:
            xml = package.read("word/document.xml").decode("utf-8")
        for token in ("so_ho_so", "trang_thai_ho_so", "nhan_ho_so",
                      "muc_uu_tien", "phuong_phap", "gioi_han"):
            self.assertIn(token, xml)

    def test_builtin_fallback_works_without_docx_library(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            output = Path(tmp) / "report.docx"
            with patch.dict(sys.modules, {"docxtpl": None, "docx": None}):
                out = ReportService(TEMPLATE).create(CONTEXT, output)
            with zipfile.ZipFile(out) as package:
                xml = package.read("word/document.xml").decode("utf-8")
            text = html.unescape(re.sub(r"<[^>]+>", "", xml))
            self.assertIn("Nguyễn Văn A", text)
            self.assertIn("HS-1", text)
            self.assertIn("Phương pháp kiểm thử", text)
            self.assertNotIn("{{", text)
            # Tệp vẫn là .docx hợp lệ, đọc lại được sau khi khôi phục thư viện.
            self.assertIn("Nguyễn Văn A", _text_of(out))
