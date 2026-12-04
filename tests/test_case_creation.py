"""Kiểm tra biểu mẫu tạo hồ sơ và quy đổi múi giờ khi hiển thị."""
from __future__ import annotations

import os
import tempfile
import unittest
from datetime import datetime
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

try:  # pragma: no cover - phụ thuộc môi trường
    from PySide6.QtWidgets import QApplication, QDialog
except ImportError:  # pragma: no cover
    QApplication = None  # type: ignore[assignment]

from tests.test_backups import android_chat_db, build_android_backup
from zalo_analyzer.core.jobs import analyze_job
from zalo_analyzer.core.reporter import NULL_REPORTER
from zalo_analyzer.core.services.report_service import ReportService
from zalo_analyzer.core.timeutil import format_iso, to_tz
from zalo_analyzer.qt.infrastructure.case_repository import CaseRepository


class TimeFormatTests(unittest.TestCase):
    def test_format_iso_converts_utc_to_selected_timezone(self) -> None:
        self.assertEqual(format_iso("2026-08-08T13:20:00+00:00", 7.0),
                         "2026-08-08 20:20:00")

    def test_format_iso_keeps_legacy_naive_value(self) -> None:
        self.assertEqual(format_iso("2026-08-08 13:20:00", 7.0),
                         "2026-08-08 13:20:00")


@unittest.skipUnless(QApplication is not None, "chưa cài PySide6")
class NewCaseDialogTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.app = QApplication.instance() or QApplication([])

    def test_form_collects_metadata_and_requires_name(self) -> None:
        from zalo_analyzer.qt.presentation.dialogs.case_create import (
            NewCaseDialog)

        with tempfile.TemporaryDirectory() as tmp:
            source = Path(tmp) / "phone.ab"
            source.write_bytes(b"demo")
            dialog = NewCaseDialog()
            dialog.source_edit.setText(str(source))
            dialog._accept()
            self.assertIn("Tên hồ sơ", dialog.error.text())

            dialog.edit_name.setText("Vụ án mẫu")
            dialog.edit_number.setText("HS-01")
            dialog.edit_owner.setText("Chủ A")
            dialog.edit_device.setText("iPhone 13")
            dialog.edit_officer.setText("Giám định A")
            dialog.edit_tags.setText("khẩn, đối chiếu")
            dialog.priority_box.setCurrentIndex(2)
            dialog.edit_note.setPlainText("Ghi chú")
            dialog._accept()
            self.assertEqual(dialog.result(), QDialog.Accepted)
            values = dialog.values()
            dialog.deleteLater()

        self.assertEqual(values["case_name"], "Vụ án mẫu")
        self.assertEqual(values["case_number"], "HS-01")
        self.assertEqual(values["owner"], "Chủ A")
        self.assertEqual(values["device"], "iPhone 13")
        self.assertEqual(values["officer"], "Giám định A")
        self.assertEqual(values["note"], "Ghi chú")
        self.assertEqual(values["tags"], ["khẩn", "đối chiếu"])
        self.assertEqual(values["priority"], "urgent")
        self.assertEqual(values["source"], source)
        self.assertTrue(values["recover"])


class CaseMetadataPersistenceTests(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        db = self.root / "zalo.db"
        android_chat_db(db)
        self.source = self.root / "phone.ab"
        build_android_backup(self.source, [
            ("apps/com.zing.zalo/db/zalo", db.read_bytes())])
        self.case_dir = self.root / "cases"
        out = analyze_job(NULL_REPORTER, {
            "source": str(self.source),
            "work_dir": str(self.root / "work"),
            "case_dir": str(self.case_dir),
            "recover": False,
            "full_extract": False,
            "case_name": "Vụ án Alpha",
            "case_number": "HS-9",
            "owner": "Chủ Alpha",
            "device": "Pixel",
            "officer": "Giám định B",
            "note": "Ghi chú vụ án",
            "tags": ["quan-trong"],
            "priority": "high",
        })
        self.case_path = Path(out["case_path"])
        self.repo = CaseRepository(self.case_dir)

    def tearDown(self) -> None:
        self.tmp.cleanup()

    def test_entered_metadata_is_saved_on_new_case(self) -> None:
        meta = self.repo.meta(self.case_path)
        self.assertEqual(meta["case_name"], "Vụ án Alpha")
        self.assertEqual(meta["case_number"], "HS-9")
        self.assertEqual(meta["owner"], "Chủ Alpha")
        self.assertEqual(meta["device"], "Pixel")
        self.assertEqual(meta["officer"], "Giám định B")
        self.assertEqual(meta["note"], "Ghi chú vụ án")
        self.assertEqual(meta["tags"], ["quan-trong"])
        self.assertEqual(meta["priority"], "high")

    def test_case_name_is_used_in_filename(self) -> None:
        self.assertIn("Vụ_án_Alpha", self.case_path.name)

    def test_summary_times_are_rendered_in_utc_plus_7(self) -> None:
        summary = self.repo.list_cases(7.0)[0]
        meta = self.repo.meta(self.case_path)
        expected = to_tz(datetime.fromisoformat(meta["created_utc"]),
                         7.0).strftime("%Y-%m-%d %H:%M:%S")
        self.assertEqual(summary.created_at, expected)

    def test_report_timestamp_uses_selected_timezone_label(self) -> None:
        meta = self.repo.meta(self.case_path)
        context = ReportService("unused.docx").build_context_from_meta(
            meta, 7.0)
        self.assertTrue(context["thoi_diem_phan_tich"].endswith("(UTC+7)"))


if __name__ == "__main__":  # pragma: no cover
    unittest.main()
