"""Test trích xuất tin nhắn Zalo từ ảnh sao lưu Android Backup và iTunes/Finder."""
import hashlib
import io
import plistlib
import shutil
import sqlite3
import tarfile
import tempfile
import unittest
import zipfile
import zlib
from pathlib import Path

from zalo_analyzer.core.evidence.android_backup import (
    AndroidBackupError, AndroidBackupLockedError,
)
from zalo_analyzer.core.evidence.itunes_backup import BackupError, BackupLockedError
from zalo_analyzer.core.services.analysis_service import AnalysisService

TS = 1_700_000_000_000


def make_db(path: Path, ddl: list[str], inserts: list[tuple[str, tuple]] = ()) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    con = sqlite3.connect(path)
    for statement in ddl:
        con.execute(statement)
    for sql, params in inserts:
        con.execute(sql, params)
    con.commit()
    con.close()


def android_chat_db(path: Path, text: str = "xin chào") -> None:
    make_db(path, [
        "CREATE TABLE chat_content (senderUid TEXT, senderName TEXT, message TEXT,"
        " ownerId TEXT, timestamp INTEGER, localpath TEXT, currentUserUid TEXT)",
        "CREATE TABLE contact_profile_5 (uid TEXT, dpn TEXT)",
    ], [
        ("INSERT INTO contact_profile_5 VALUES ('111', 'Chủ máy')", ()),
        ("INSERT INTO contact_profile_5 VALUES ('222', 'Bạn A')", ()),
        ("INSERT INTO chat_content VALUES ('222', 'Bạn A', ?, '222', ?, '', '111')",
         (text, TS)),
    ])


def build_android_backup(path: Path, files: list[tuple[str, bytes]],
                         compressed: bool = True, encryption: str = "none") -> None:
    buf = io.BytesIO()
    with tarfile.open(fileobj=buf, mode="w") as tf:
        for name, payload in files:
            info = tarfile.TarInfo(name)
            info.size = len(payload)
            info.mtime = 0
            tf.addfile(info, io.BytesIO(payload))
    data = zlib.compress(buf.getvalue()) if compressed else buf.getvalue()
    header = ("ANDROID BACKUP\n1\n" + ("1" if compressed else "0") + "\n" + encryption + "\n").encode()
    path.write_bytes(header + data)


class AndroidBackupTests(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)

    def tearDown(self) -> None:
        self.tmp.cleanup()

    def test_extracts_zalo_from_compressed_backup(self) -> None:
        db = self.root / "zalo.db"
        android_chat_db(db)
        ab = self.root / "phone.ab"
        build_android_backup(ab, [
            ("apps/com.zing.zalo/db/zalo", db.read_bytes()),
            ("apps/com.zing.zalo/db/zalo-wal", b""),
            ("apps/com.zing.zalo/f/media/a.jpg", b"JPEGDATA"),
            ("apps/com.zing.zalo/ef/cache/pic.jpg", b"EXTERNAL"),
            ("apps/other.app/db/secret.db", b"not zalo"),
            ("apps/com.zing.zalo/db/../../../evil.db", b"bad"),
        ])
        result, work = AnalysisService().run_source(ab, self.root / "work")
        self.assertEqual(result.platform, "android")
        self.assertEqual(result.message_count, 1)
        self.assertEqual(result.contacts.get(222), "Bạn A")
        self.assertTrue((work / "data/data/com.zing.zalo/databases/zalo").is_file())
        self.assertTrue((work / "data/data/com.zing.zalo/files/media/a.jpg").is_file())
        self.assertTrue((work / "sdcard/Android/data/com.zing.zalo/files/cache/pic.jpg").is_file())
        self.assertFalse((self.root / "evil.db").exists())
        self.assertFalse(list(work.rglob("secret.db")))

    def test_uncompressed_backup(self) -> None:
        db = self.root / "zalo.db"
        android_chat_db(db, "không nén")
        ab = self.root / "phone.ab"
        build_android_backup(ab, [("apps/com.zing.zalo/db/zalo", db.read_bytes())],
                             compressed=False)
        result, _work = AnalysisService().run_source(ab, self.root / "work")
        self.assertEqual([m.content for m in result.messages], ["không nén"])

    def test_encrypted_backup_is_rejected(self) -> None:
        ab = self.root / "locked.ab"
        build_android_backup(ab, [], encryption="AES-256")
        with self.assertRaises(AndroidBackupLockedError):
            AnalysisService().run_source(ab, self.root / "work")

    def test_backup_without_zalo_is_rejected(self) -> None:
        ab = self.root / "other.ab"
        build_android_backup(ab, [("apps/other.app/db/secret.db", b"x")])
        with self.assertRaises(AndroidBackupError):
            AnalysisService().run_source(ab, self.root / "work")


def ios_app_state(path: Path, sandbox: str = "UUID-1") -> None:
    blob = plistlib.dumps({
        "bundleIdentifier": "vn.com.vng.zingalo", "bundlePath": "/x",
        "sandboxPath": "/private/var/mobile/Containers/Data/Application/" + sandbox,
    }, fmt=plistlib.FMT_BINARY)
    make_db(path, [
        "CREATE TABLE application_identifier_tab (id INTEGER, application_identifier TEXT)",
        "CREATE TABLE kvs (application_identifier INTEGER, key INTEGER, value BLOB)",
    ], [
        ("INSERT INTO application_identifier_tab VALUES (5, 'vn.com.vng.zingalo')", ()),
        ("INSERT INTO kvs VALUES (5, 1, ?)", (blob,)),
    ])


def ios_source_files(root: Path, text: str = "iOS backup") -> list[tuple[str, str, Path]]:
    src = root / "_src"
    app_state = src / "applicationState.db"
    ios_app_state(app_state)
    chat = src / "222.db"
    make_db(chat, [
        "CREATE TABLE ChatContent (SenderId INTEGER, TimeStamp INTEGER, MsgContent TEXT,"
        " LocalPath TEXT, BinNet BLOB)"
    ], [("INSERT INTO ChatContent VALUES (222, ?, ?, '', NULL)", (TS, text))])
    profile = src / "profile.sqlite"
    make_db(profile, [
        "CREATE TABLE BuddyEntity (zaloid INTEGER, displayname TEXT)",
        "CREATE TABLE ExtFriendRequestEntity (zaloid INTEGER, displayname TEXT)",
        "CREATE TABLE ProfileEntity (userid INTEGER, displayname TEXT)",
    ], [
        ("INSERT INTO BuddyEntity VALUES (222, 'Bạn A')", ()),
        ("INSERT INTO ProfileEntity VALUES (111, 'Chủ máy')", ()),
    ])
    return [
        ("HomeDomain", "Library/FrontBoard/applicationState.db", app_state),
        ("AppDomain-vn.com.vng.zingalo", "Documents/chat_dbs/222.db", chat),
        ("AppDomain-vn.com.vng.zingalo", "Documents/profile.sqlite", profile),
    ]


def write_itunes_manifest(root: Path, rows: list[tuple[str, str, Path]],
                          encrypted: bool = False) -> None:
    con = sqlite3.connect(root / "Manifest.db")
    con.execute("CREATE TABLE Files (fileID TEXT, domain TEXT, relativePath TEXT,"
                " flags INTEGER, file BLOB)")
    for domain, rel, source in rows:
        fid = hashlib.sha1(f"{domain}-{rel}".encode()).hexdigest()
        target = root / fid[:2] / fid
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(source, target)
        con.execute("INSERT INTO Files VALUES (?,?,?,?,NULL)", (fid, domain, rel, 1))
    con.commit()
    con.close()
    with open(root / "Manifest.plist", "wb") as fh:
        plistlib.dump({"IsEncrypted": bool(encrypted), "Version": "10.0"}, fh)


class ITunesBackupTests(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)

    def tearDown(self) -> None:
        self.tmp.cleanup()

    def test_folder_backup_finds_zalo_messages(self) -> None:
        rows = ios_source_files(self.root)
        backup = self.root / "backup"
        backup.mkdir()
        write_itunes_manifest(backup, rows)
        result, work = AnalysisService().run_source(backup, self.root / "work")
        self.assertEqual(result.platform, "ios")
        self.assertEqual([m.content for m in result.messages], ["iOS backup"])
        self.assertEqual(result.contacts.get(222), "Bạn A")
        self.assertTrue((work / "private/var/mobile/Library/FrontBoard/applicationState.db").is_file())
        self.assertTrue(list(work.rglob("Documents/chat_dbs/222.db")))

    def test_folder_backup_without_frontboard_still_parses(self) -> None:
        rows = [r for r in ios_source_files(self.root, "không có FrontBoard")
                if "FrontBoard" not in r[1]]
        backup = self.root / "backup"
        backup.mkdir()
        write_itunes_manifest(backup, rows)
        result, work = AnalysisService().run_source(backup, self.root / "work")
        self.assertEqual(result.platform, "ios")
        self.assertEqual([m.content for m in result.messages], ["không có FrontBoard"])
        self.assertTrue(list(work.rglob("Documents/chat_dbs/222.db")))
    def test_zip_backup_finds_zalo_messages(self) -> None:
        rows = ios_source_files(self.root, "trong zip")
        backup = self.root / "backup"
        backup.mkdir()
        write_itunes_manifest(backup, rows)
        archive = self.root / "backup.zip"
        with zipfile.ZipFile(archive, "w") as zf:
            for path in backup.rglob("*"):
                if path.is_file():
                    zf.write(path, path.relative_to(backup).as_posix())
        result, work = AnalysisService().run_source(archive, self.root / "work")
        self.assertEqual([m.content for m in result.messages], ["trong zip"])
        self.assertTrue(list(work.rglob("Documents/chat_dbs/222.db")))

    def test_encrypted_manifest_is_rejected(self) -> None:
        rows = ios_source_files(self.root)
        backup = self.root / "backup"
        backup.mkdir()
        write_itunes_manifest(backup, rows, encrypted=True)
        with self.assertRaises(BackupLockedError):
            AnalysisService().run_source(backup, self.root / "work")

    def test_manifest_without_zalo_is_rejected(self) -> None:
        source = self.root / "other.db"
        make_db(source, ["CREATE TABLE t (x INTEGER)"], [("INSERT INTO t VALUES (1)", ())])
        backup = self.root / "backup"
        backup.mkdir()
        write_itunes_manifest(backup, [("CameraRollDomain", "Media/DCIM/a.jpg", source)])
        with self.assertRaises(BackupError):
            AnalysisService().run_source(backup, self.root / "work")


if __name__ == "__main__":
    unittest.main()
