"""Test xóa hồ sơ: chỉ xóa case DB và vùng giải nén do công cụ tạo."""
import json
import tempfile
import unittest
import zipfile
from pathlib import Path

from tests.test_backups import android_chat_db, build_android_backup
from zalo_analyzer.core.evidence.extractor import EXTRACT_MARKER
from zalo_analyzer.core.evidence.integrity import AuditLog
from zalo_analyzer.core.evidence.manifest import manifest_path
from zalo_analyzer.core.jobs import analyze_job
from zalo_analyzer.core.reporter import NULL_REPORTER
from zalo_analyzer.core.store.case_store import update_meta
from zalo_analyzer.qt.infrastructure.case_repository import CaseRepository


class CaseDeletionTests(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self.case_dir = self.root / "cases"
        self.work_dir = self.root / "work"
        db = self.root / "zalo.db"
        android_chat_db(db)
        self.source = self.root / "phone.ab"
        build_android_backup(self.source, [
            ("apps/com.zing.zalo/db/zalo", db.read_bytes())])
        out = analyze_job(NULL_REPORTER, {
            "source": str(self.source),
            "work_dir": str(self.work_dir),
            "case_dir": str(self.case_dir),
            "recover": False,
            "full_extract": False,
        })
        self.case_path = Path(out["case_path"])
        self.repo = CaseRepository(self.case_dir)

    def tearDown(self) -> None:
        self.tmp.cleanup()

    def test_list_cases_and_dashboard_include_analyzed_case(self) -> None:
        cases = self.repo.list_cases()
        self.assertEqual(len(cases), 1)
        self.assertEqual(cases[0].case_path, self.case_path)
        self.assertEqual(self.repo.dashboard_stats().total_cases, 1)

    def test_close_case_marks_state_and_keeps_all_data(self) -> None:
        extracted = Path(self.repo.meta(self.case_path)["extracted_dir"])
        summary = self.repo.close_case(self.case_path)
        self.assertEqual(summary.state, "closed")
        self.assertTrue(summary.is_closed)
        self.assertEqual(summary.state_label, "Đã đóng")
        stats = self.repo.dashboard_stats()
        self.assertEqual((stats.active_cases, stats.closed_cases), (0, 1))
        meta = self.repo.meta(self.case_path)
        self.assertEqual(meta["state"], "closed")
        actions = [item.get("action") for item in meta.get("audit") or []]
        self.assertIn("case_close", actions)
        self.assertTrue(self.case_path.is_file())
        self.assertTrue((extracted / EXTRACT_MARKER).is_file())

    def test_reopen_case_restores_active_and_audits(self) -> None:
        self.repo.close_case(self.case_path)
        summary = self.repo.reopen_case(self.case_path)
        self.assertEqual(summary.state, "active")
        self.assertFalse(summary.is_closed)
        self.assertEqual(summary.state_label, "Đang mở")
        stats = self.repo.dashboard_stats()
        self.assertEqual((stats.active_cases, stats.closed_cases), (1, 0))
        actions = [item.get("action")
                   for item in self.repo.meta(self.case_path).get("audit") or []]
        self.assertIn("case_reopen", actions)
        self.assertTrue(self.case_path.is_file())

    def test_close_records_reason_actor_history_and_manifest(self) -> None:
        summary = self.repo.close_case(
            self.case_path, reason="Đã hoàn tất giám định",
            actor="giamdinh@example.com", lock_edit=True)
        self.assertTrue(summary.is_closed)
        self.assertTrue(summary.edit_locked)
        self.assertEqual(summary.close_reason, "Đã hoàn tất giám định")
        self.assertEqual(summary.closed_by, "giamdinh@example.com")
        meta = self.repo.meta(self.case_path)
        self.assertEqual(len(meta["state_history"]), 1)
        transition = meta["state_history"][0]
        self.assertEqual((transition["from"], transition["to"]), ("active", "closed"))
        self.assertEqual(transition["actor"], "giamdinh@example.com")
        self.assertTrue(manifest_path(self.case_path).is_file())
        report = self.repo.verify_integrity(self.case_path)
        self.assertTrue(report["ok"], report["message"])
        self.assertTrue(report["audit_ok"], report["audit_message"])
        self.assertTrue(AuditLog.verify(meta["audit"])[0])

    def test_locked_case_rejects_edit_until_reopen_then_saves_tags(self) -> None:
        self.repo.close_case(self.case_path, reason="Tạm kết thúc",
                             actor="a@example.com", lock_edit=True)
        with self.assertRaises(PermissionError):
            self.repo.update_case_info(self.case_path, {"note": "Bị chặn"},
                                       actor="a@example.com")
        self.repo.reopen_case(self.case_path, reason="Cần bổ sung",
                              actor="a@example.com")
        summary = self.repo.update_case_info(
            self.case_path,
            {"case_name": "Hồ sơ bổ sung", "tags": ["khẩn", " đối chiếu "],
             "priority": "high"},
            actor="a@example.com")
        self.assertEqual(summary.name, "Hồ sơ bổ sung")
        self.assertEqual(summary.tags, ("khẩn", "đối chiếu"))
        self.assertEqual(summary.priority, "high")
        meta = self.repo.meta(self.case_path)
        self.assertEqual(len(meta["state_history"]), 2)
        edit = next(item for item in meta["audit"]
                    if item.get("action") == "case_edit")
        self.assertEqual(edit["detail"]["after"]["priority"], "high")
        self.assertIn("tags", edit["detail"]["before"])
        self.assertTrue(AuditLog.verify(meta["audit"])[0])

    def test_package_contains_case_manifest_and_audit(self) -> None:
        from zalo_analyzer.qt.application.package_case import PackageCaseUseCase

        self.repo.close_case(self.case_path, reason="Đã xong",
                             actor="a@example.com", lock_edit=True)
        out = self.root / "exports" / "case.zip"
        result = PackageCaseUseCase(self.repo).execute(self.case_path, out)
        self.assertTrue(Path(result["path"]).is_file())
        self.assertEqual(len(result["sha256"]), 64)
        with zipfile.ZipFile(out) as zf:
            names = set(zf.namelist())
            self.assertIn(self.case_path.name, names)
            self.assertIn("manifest.json", names)
            self.assertIn("audit_log.json", names)
            self.assertIn("README.txt", names)
            manifest = json.loads(zf.read("manifest.json").decode("utf-8"))
            audit = json.loads(zf.read("audit_log.json").decode("utf-8"))
            self.assertEqual(manifest["case_path"], str(self.case_path))
            self.assertIn("case_close", [item["action"] for item in audit])

    def test_manifest_detects_changed_source(self) -> None:
        self.assertTrue(self.repo.verify_integrity(self.case_path)["ok"])
        self.source.write_bytes(self.source.read_bytes() + b"tampered")
        report = self.repo.verify_integrity(self.case_path)
        self.assertFalse(report["ok"])
        self.assertEqual(report["status"], "changed")

    def test_update_case_info_changes_metadata_only(self) -> None:
        extracted = Path(self.repo.meta(self.case_path)["extracted_dir"])
        before = self.repo.meta(self.case_path)
        updated = self.repo.update_case_info(self.case_path, {
            "case_name": " Hồ sơ đã đổi tên ",
            "case_number": "HS-2026-001",
            "owner": "Nguyễn Văn A",
            "device": "iPhone 14",
            "officer": "Trần Thị B",
            "note": "Bổ sung ghi chú kiểm tra.",
        })
        self.assertEqual(updated.name, "Hồ sơ đã đổi tên")
        self.assertEqual(updated.case_number, "HS-2026-001")
        self.assertEqual(updated.owner, "Nguyễn Văn A")
        self.assertEqual(updated.officer, "Trần Thị B")
        self.assertEqual(updated.note, "Bổ sung ghi chú kiểm tra.")
        self.assertEqual(updated.state, before.get("state") or "active")
        self.assertEqual(updated.messages, before.get("message_count") or 0)
        self.assertTrue(self.case_path.is_file())
        self.assertTrue((extracted / EXTRACT_MARKER).is_file())
        actions = [item.get("action")
                   for item in self.repo.meta(self.case_path).get("audit") or []]
        self.assertIn("case_edit", actions)

    def test_update_case_info_rejects_blank_name(self) -> None:
        with self.assertRaises(ValueError):
            self.repo.update_case_info(self.case_path, {"case_name": "   "})


    def test_delete_case_removes_db_sidecars_and_extracted_workdir(self) -> None:
        extracted = Path(self.repo.meta(self.case_path)["extracted_dir"])
        self.assertTrue((extracted / EXTRACT_MARKER).is_file())
        for suffix in ("-wal", "-shm", "-journal"):
            Path(str(self.case_path) + suffix).write_bytes(b"")
        result = self.repo.delete_case(self.case_path)
        self.assertEqual(result["errors"], [])
        self.assertTrue(result["extracted_removed"])
        self.assertFalse(self.case_path.exists())
        for suffix in ("-wal", "-shm", "-journal"):
            self.assertFalse(Path(str(self.case_path) + suffix).exists())
        self.assertFalse(extracted.exists())
        self.assertTrue(self.source.is_file())
        self.assertEqual(self.repo.list_cases(), [])

    def test_delete_case_never_removes_tampered_external_directory(self) -> None:
        outside = self.root / "outside"
        outside.mkdir()
        (outside / EXTRACT_MARKER).write_text("x", encoding="utf-8")
        update_meta(self.case_path, {"extracted_dir": str(outside)})
        result = self.repo.delete_case(self.case_path)
        self.assertTrue(outside.is_dir())
        self.assertFalse(result["extracted_removed"])
        self.assertTrue(result["errors"])
        self.assertFalse(self.case_path.exists())

    def test_delete_case_without_extracted_dir_has_no_warning(self) -> None:
        update_meta(self.case_path, {"extracted_dir": ""})
        result = self.repo.delete_case(self.case_path)
        self.assertEqual(result["errors"], [])
        self.assertFalse(result["extracted_removed"])
    def test_delete_case_missing_db_raises(self) -> None:
        with self.assertRaises(FileNotFoundError):
            self.repo.delete_case(self.case_dir / "missing.zalocase.sqlite")


if __name__ == "__main__":
    unittest.main()
