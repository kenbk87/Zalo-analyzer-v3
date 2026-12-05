"""Test trích xuất tin nhắn Zalo từ ảnh sao lưu Android Backup và iTunes/Finder."""
import hashlib
import io
import os
import plistlib
import shutil
import sqlite3
import struct
import tarfile
import tempfile
import unittest
import zipfile
import zlib
from pathlib import Path

from cryptography.hazmat.primitives import hashes, keywrap
from cryptography.hazmat.primitives.ciphers import Cipher, algorithms, modes
from cryptography.hazmat.primitives.kdf.pbkdf2 import PBKDF2HMAC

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





def _pbkdf2(hash_name: str, password: bytes, salt: bytes, rounds: int) -> bytes:
    algorithm = hashes.SHA256() if hash_name == "sha256" else hashes.SHA1()
    return PBKDF2HMAC(algorithm=algorithm, length=32, salt=salt,
                      iterations=rounds).derive(password)


def _pad(data: bytes) -> bytes:
    n = 16 - len(data) % 16
    return data + bytes([n]) * n


def _encrypt(data: bytes, key: bytes, iv: bytes = b"\x00" * 16) -> bytes:
    encryptor = Cipher(algorithms.AES(key), modes.CBC(iv)).encryptor()
    return encryptor.update(_pad(data)) + encryptor.finalize()


def _tlv(tag: bytes, data: bytes) -> bytes:
    return tag + struct.pack(">I", len(data)) + data


def _java_char_bytes(value: bytes) -> bytes:
    signed = [byte if byte < 128 else byte - 256 for byte in value]
    raw = struct.pack(">" + "H" * len(signed), *[item & 0xFFFF for item in signed])
    return raw.decode("utf-16-be", "surrogatepass").encode("utf-8", "surrogatepass")


def _file_plist(file_key: bytes, class_key: bytes) -> bytes:
    value = {
        "$version": 100000, "$archiver": "NSKeyedArchiver",
        "$top": {"root": plistlib.UID(1)},
        "$objects": [
            "$null",
            {"ProtectionClass": 3, "EncryptionKey": plistlib.UID(2)},
            {"NS.data": struct.pack("<I", 3) + keywrap.aes_key_wrap(class_key, file_key)},
        ],
    }
    return plistlib.dumps(value, fmt=plistlib.FMT_BINARY)


def write_encrypted_itunes_manifest(root: Path, rows: list[tuple[str, str, Path]],
                                   password: str) -> None:
    salt = os.urandom(20)
    dp_salt = os.urandom(20)
    rounds = 1000
    password_key = _pbkdf2("sha1", _pbkdf2("sha256", password.encode("utf-8"),
                                            dp_salt, rounds), salt, rounds)
    class_key = os.urandom(32)
    manifest_key = os.urandom(32)
    keybag = b"".join([
        _tlv(b"VERS", struct.pack(">I", 4)),
        _tlv(b"TYPE", struct.pack(">I", 1)),
        _tlv(b"UUID", os.urandom(16)),
        _tlv(b"SALT", salt),
        _tlv(b"ITER", struct.pack(">I", rounds)),
        _tlv(b"DPIC", struct.pack(">I", rounds)),
        _tlv(b"DPSL", dp_salt),
        _tlv(b"UUID", os.urandom(16)),
        _tlv(b"CLAS", struct.pack(">I", 3)),
        _tlv(b"WRAP", struct.pack(">I", 2)),
        _tlv(b"KTYP", struct.pack(">I", 0)),
        _tlv(b"WPKY", keywrap.aes_key_wrap(password_key, class_key)),
        _tlv(b"PBKY", b""),
    ])
    con = sqlite3.connect(root / "Manifest.db")
    con.execute("CREATE TABLE Files (fileID TEXT, domain TEXT, relativePath TEXT,"
                " flags INTEGER, file BLOB)")
    for domain, rel, source in rows:
        fid = hashlib.sha1(f"{domain}-{rel}".encode()).hexdigest()
        file_key = os.urandom(32)
        target = root / fid[:2] / fid
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(_encrypt(source.read_bytes(), file_key))
        con.execute("INSERT INTO Files VALUES (?,?,?,?,?)",
                    (fid, domain, rel, 1, _file_plist(file_key, class_key)))
    con.commit()
    con.close()
    manifest = root / "Manifest.db"
    manifest.write_bytes(_encrypt(manifest.read_bytes(), manifest_key))
    with open(root / "Manifest.plist", "wb") as fh:
        plistlib.dump({
            "IsEncrypted": True, "Version": "10.0", "BackupKeyBag": keybag,
            "ManifestKey": struct.pack("<i", 3) + keywrap.aes_key_wrap(class_key, manifest_key),
        }, fh, fmt=plistlib.FMT_BINARY)


def build_encrypted_android_backup(path: Path, files: list[tuple[str, bytes]],
                                   password: str, rounds: int = 50) -> None:
    buf = io.BytesIO()
    with tarfile.open(fileobj=buf, mode="w") as tf:
        for name, payload in files:
            info = tarfile.TarInfo(name)
            info.size = len(payload)
            info.mtime = 0
            tf.addfile(info, io.BytesIO(payload))
    master_key = os.urandom(32)
    master_iv = os.urandom(16)
    user_salt = os.urandom(64)
    checksum_salt = os.urandom(64)
    user_iv = os.urandom(16)
    checksum = _pbkdf2("sha1", _java_char_bytes(master_key), checksum_salt, rounds)
    master_blob = bytes([16]) + master_iv + bytes([32]) + master_key + bytes([32]) + checksum
    user_key = _pbkdf2("sha1", password.encode("utf-8"), user_salt, rounds)
    encrypted_master = _encrypt(master_blob, user_key, user_iv)
    payload = _encrypt(zlib.compress(buf.getvalue()), master_key, master_iv)
    header = ("ANDROID BACKUP\n5\n1\nAES-256\n" + user_salt.hex() + "\n"
              + checksum_salt.hex() + f"\n{rounds}\n" + user_iv.hex() + "\n"
              + encrypted_master.hex() + "\n").encode()
    path.write_bytes(header + payload)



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
