"""Test giải mã ảnh sao lưu có mật khẩu (Android Backup và iTunes/Finder)."""
import tempfile
import unittest
import zipfile
from pathlib import Path

from tests.test_backups import (
    android_chat_db,
    build_encrypted_android_backup,
    ios_source_files,
    write_encrypted_itunes_manifest,
)
from zalo_analyzer.core.evidence.android_backup import (
    AndroidBackupLockedError,
)
from zalo_analyzer.core.evidence.android_backup import (
    verify_password as verify_android_password,
)
from zalo_analyzer.core.evidence.archive import ArchiveReader
from zalo_analyzer.core.evidence.itunes_backup import (
    BackupLockedError,
    encryption_status,
    verify_archive_password,
)
from zalo_analyzer.core.evidence.itunes_backup import (
    verify_password as verify_itunes_password,
)
from zalo_analyzer.core.services.analysis_service import AnalysisService

PASSWORD = "mật khẩu thử"


class EncryptedBackupTests(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)

    def tearDown(self) -> None:
        self.tmp.cleanup()

    def test_encrypted_android_backup_needs_password(self) -> None:
        db = self.root / "zalo.db"
        android_chat_db(db)
        ab = self.root / "locked.ab"
        build_encrypted_android_backup(
            ab, [("apps/com.zing.zalo/db/zalo", db.read_bytes())], PASSWORD)
        self.assertEqual(encryption_status(ab), (True, "Android Backup"))
        with self.assertRaises(AndroidBackupLockedError):
            AnalysisService().run_source(ab, self.root / "work")

    def test_encrypted_android_backup_decrypts_with_password(self) -> None:
        db = self.root / "zalo.db"
        android_chat_db(db, "tin nhắn mã hóa")
        ab = self.root / "locked.ab"
        build_encrypted_android_backup(
            ab, [("apps/com.zing.zalo/db/zalo", db.read_bytes())], PASSWORD)
        result, work = AnalysisService().run_source(
            ab, self.root / "work", backup_password=PASSWORD)
        self.assertEqual([m.content for m in result.messages], ["tin nhắn mã hóa"])
        self.assertTrue(
            (work / "data/data/com.zing.zalo/databases/zalo").is_file())

    def test_encrypted_android_backup_wrong_password_is_rejected(self) -> None:
        db = self.root / "zalo.db"
        android_chat_db(db)
        ab = self.root / "locked.ab"
        build_encrypted_android_backup(
            ab, [("apps/com.zing.zalo/db/zalo", db.read_bytes())], PASSWORD)
        with self.assertRaises(AndroidBackupLockedError) as caught:
            AnalysisService().run_source(
                ab, self.root / "work", backup_password="sai mật khẩu")
        self.assertIn("Mật khẩu không đúng", str(caught.exception))
        self.assertNotIn("sai mật khẩu", str(caught.exception))

    def test_encrypted_itunes_folder_decrypts_with_password(self) -> None:
        rows = ios_source_files(self.root, "iOS mã hóa")
        backup = self.root / "backup"
        backup.mkdir()
        write_encrypted_itunes_manifest(backup, rows, PASSWORD)
        self.assertEqual(encryption_status(backup), (True, "iTunes/Finder"))
        result, work = AnalysisService().run_source(
            backup, self.root / "work", backup_password=PASSWORD)
        self.assertEqual(result.platform, "ios")
        self.assertEqual([m.content for m in result.messages], ["iOS mã hóa"])
        self.assertEqual(result.contacts.get(222), "Bạn A")
        self.assertTrue(list(work.rglob("Documents/chat_dbs/222.db")))

    def test_encrypted_itunes_zip_decrypts_with_password(self) -> None:
        rows = ios_source_files(self.root, "zip mã hóa")
        backup = self.root / "backup"
        backup.mkdir()
        write_encrypted_itunes_manifest(backup, rows, PASSWORD)
        archive = self.root / "backup.zip"
        with zipfile.ZipFile(archive, "w") as zf:
            for path in backup.rglob("*"):
                if path.is_file():
                    zf.write(path, path.relative_to(backup).as_posix())
        self.assertEqual(encryption_status(archive), (True, "iTunes/Finder"))
        result, work = AnalysisService().run_source(
            archive, self.root / "work", backup_password=PASSWORD)
        self.assertEqual([m.content for m in result.messages], ["zip mã hóa"])
        self.assertTrue(list(work.rglob("Documents/chat_dbs/222.db")))

    def test_encrypted_itunes_folder_wrong_password_is_rejected(self) -> None:
        rows = ios_source_files(self.root)
        backup = self.root / "backup"
        backup.mkdir()
        write_encrypted_itunes_manifest(backup, rows, PASSWORD)
        with self.assertRaises(BackupLockedError) as caught:
            AnalysisService().run_source(
                backup, self.root / "work", backup_password="sai mật khẩu")
        self.assertIn("Mật khẩu không đúng", str(caught.exception))
        self.assertNotIn("sai mật khẩu", str(caught.exception))


class BackupPasswordProbeTests(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)

    def tearDown(self) -> None:
        self.tmp.cleanup()

    def test_android_verify_password_accepts_only_correct(self) -> None:
        db = self.root / "zalo.db"
        android_chat_db(db)
        ab = self.root / "locked.ab"
        build_encrypted_android_backup(
            ab, [("apps/com.zing.zalo/db/zalo", db.read_bytes())], PASSWORD)
        self.assertTrue(verify_android_password(ab, PASSWORD))
        self.assertFalse(verify_android_password(ab, "sai mật khẩu"))
        self.assertFalse(verify_android_password(ab, ""))

    def test_itunes_verify_password_folder_and_zip(self) -> None:
        rows = ios_source_files(self.root)
        backup = self.root / "backup"
        backup.mkdir()
        write_encrypted_itunes_manifest(backup, rows, PASSWORD)
        self.assertTrue(verify_itunes_password(backup, PASSWORD))
        self.assertFalse(verify_itunes_password(backup, "sai mật khẩu"))
        archive = self.root / "backup.zip"
        with zipfile.ZipFile(archive, "w") as zf:
            for path in backup.rglob("*"):
                if path.is_file():
                    zf.write(path, path.relative_to(backup).as_posix())
        probe = self.root / "probe"
        self.assertTrue(verify_archive_password(ArchiveReader(archive), probe, PASSWORD))
        self.assertFalse(
            verify_archive_password(ArchiveReader(archive), probe, "sai mật khẩu"))


if __name__ == "__main__":
    unittest.main()
