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
from zalo_analyzer.core.store.case_store import CaseStore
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
            image_a = Path(tmp) / "anh-a.png"
            image_a.write_bytes(b"png-a")
            image_b = Path(tmp) / "anh-b.jpg"
            image_b.write_bytes(b"jpg-b")
            dialog.image_picker.add_paths([image_a, image_b])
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
        self.assertEqual(values["sample_images"], [image_a, image_b])

    def test_case_info_dialog_stages_multiple_image_changes(self) -> None:
        from zalo_analyzer.qt.domain.entities import CaseSummary
        from zalo_analyzer.qt.presentation.dialogs.case_info import (
            CaseInfoDialog)

        with tempfile.TemporaryDirectory() as tmp:
            added = Path(tmp) / "anh-moi.png"
            added.write_bytes(b"new")
            existing = {"id": 7, "name": "anh-cu.png", "mime": "image/png",
                        "size_bytes": 12, "sha256": "abc", "added_at": ""}
            dialog = CaseInfoDialog(CaseSummary(
                case_path=Path(tmp) / "case.db", name="Hồ sơ A",
                sample_images=(existing,)))
            self.assertEqual(dialog.image_picker.count(), 1)
            dialog.image_picker.list.item(0).setSelected(True)
            dialog.image_picker.remove_selected()
            dialog.image_picker.add_paths([added])
            new_images, removed_ids = dialog.image_changes()
            self.assertEqual(new_images, [added])
            self.assertEqual(removed_ids, [7])
            self.assertEqual(dialog.image_picker.count(), 1)
            dialog.deleteLater()


class CaseMetadataPersistenceTests(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        db = self.root / "zalo.db"
        android_chat_db(db)
        self.source = self.root / "phone.ab"
        build_android_backup(self.source, [
            ("apps/com.zing.zalo/db/zalo", db.read_bytes())])
        from PIL import Image

        self.image_a = self.root / "anh-mau-1.png"
        Image.new("RGB", (12, 10), (30, 90, 160)).save(self.image_a)
        self.image_b = self.root / "anh-mau-2.jpg"
        Image.new("RGB", (10, 12), (190, 70, 50)).save(self.image_b)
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
            "sample_images": [str(self.image_a), str(self.image_b)],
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

    def test_sample_images_are_embedded_in_case_db(self) -> None:
        meta = self.repo.meta(self.case_path)
        images = meta["sample_images"]
        self.assertEqual([item["name"] for item in images],
                         ["anh-mau-1.png", "anh-mau-2.jpg"])
        self.assertEqual([item["size_bytes"] for item in images],
                         [len(self.image_a.read_bytes()), len(self.image_b.read_bytes())])
        self.assertEqual(self.repo.list_cases(7.0)[0].sample_images, tuple(images))
        store = CaseStore(self.case_path)
        try:
            self.assertEqual(store.sample_image_bytes(images[0]["id"]),
                             self.image_a.read_bytes())
            thumb = store.sample_image_thumbnail(images[0]["id"])
            self.assertTrue(thumb and thumb.startswith(b"\x89PNG"))
            summary = self.repo.list_cases(7.0)[0]
            self.assertEqual(summary.thumbnail, thumb)
            preview = self.repo.sample_preview(summary)
            self.assertTrue(preview.startswith(b"\x89PNG"))
        finally:
            store.close()

    def test_case_info_update_adds_and_removes_sample_images(self) -> None:
        images = self.repo.meta(self.case_path)["sample_images"]
        image_c = self.root / "anh-mau-3.webp"
        image_c.write_bytes(b"webp-noi-dung-c")
        updated = self.repo.update_case_info(
            self.case_path, {"note": "Đã bổ sung ảnh mẫu"},
            actor="tester", add_sample_images=[image_c],
            remove_sample_image_ids=[images[0]["id"]], tz_hours=7.0)
        names = [item["name"] for item in updated.sample_images]
        self.assertEqual(names, ["anh-mau-2.jpg", "anh-mau-3.webp"])
        actions = [entry.get("action")
                   for entry in self.repo.audit_entries(self.case_path)]
        self.assertIn("case_images_add", actions)
        self.assertIn("case_images_remove", actions)
        store = CaseStore(self.case_path)
        try:
            self.assertIsNone(store.sample_image_bytes(images[0]["id"]))
            self.assertEqual(len(store.sample_images()), 2)
        finally:
            store.close()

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
