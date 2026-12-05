"""Dựng lại bộ dữ liệu mẫu "golden corpus" (chạy tay, KHÔNG do test gọi).

``tests/corpus/android`` và ``tests/corpus/ios`` là chứng cứ đã chốt, được commit vào
Git; ``tests/test_golden_corpus.py`` chỉ đọc chúng rồi so kết quả phân tích với
``tests/corpus/expected.json``. Sửa mã nguồn mà không sửa dữ liệu mẫu thì test đỏ —
đúng mục đích của golden corpus.

Chỉ chạy lại khi cố ý đổi dữ liệu mẫu::

    python tests/corpus/make_corpus.py
    python -m tests.test_golden_corpus --write     # ghi lại expected.json sau khi xem diff

Dữ liệu sinh ra là tất định: thời gian, nội dung, thứ tự cố định; plist dùng đường dẫn
POSIX nên chạy trên Windows hay Linux đều ra cùng nội dung.
"""
from __future__ import annotations

import base64
import json
import plistlib
import shutil
import sqlite3
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent
TS = 1_700_000_000_000          # 2023-11-14 22:13:20 UTC

# BinNet thật (bản ghi cuộc gọi: {"calltype":0,"duration":77}) - cùng mẫu với tests/test_core.py
SAMPLE = (b'\x00\x00\x00\x06\x00\x00\x00\x93\x00\x00\x00,\x00\x00\x00\x04\x00\x00\x00\x00\x00\x00\x00-\x00\x00\x00\x13'
          b'recommened.calltime\x00\x00\x00.\x00\x00\x005{"calltype":0,"callback":1,"reason":-1,"duration":77}'
          b'\x00\x00\x00/\x00\x00\x00\x101 ph\xc3\xbat 17 gi\xc3\xa2y\x00\x00\x000\x00\x00\x00\x0fhttps://zalo.me'
          b'\x00\x00\x00\x0f\x00\x00\x00?\x00\x00\x00\xbf\x00\x00\x00\x04\x00\x00\x00\x00\x00\x00\x00\xc0\x00\x00\x00\x02'
          b'\x00\x00\x00\x00\x00\xc3\x00\x00\x00\x01\x00\x00\x00\x00\xc6\x00\x00\x00\x02\x00\x00\x00\x00\x00\xc7'
          b'\x00\x00\x00\x02\xff\xff\x00\x00\x00\xca\x00\x00\x00\x04\x00\x00\x00\x00')

CHAT_DDL = """CREATE TABLE ChatContent (
    SenderId INTEGER, TimeStamp INTEGER, MsgContent TEXT, LocalPath TEXT, BinNet BLOB)"""

# Ảnh JPEG 1x1 hợp lệ: tệp đính kèm thật để việc phân giải đường dẫn có ý nghĩa.
JPEG_1PX = base64.b64decode(
    "/9j/4AAQSkZJRgABAQEAYABgAAD/2wBDAAgGBgcGBQgHBwcJCQgKDBQNDAsLDBkSEw8UHRofHh0a"
    "HBwgJC4nICIsIxwcKDcpLDAxNDQ0Hyc5PTgyPC4zNDL/wAALCAABAAEBAREA/8QAFAABAAAAAAAA"
    "AAAAAAAAAAAACf/EABQQAQAAAAAAAAAAAAAAAAAAAAD/2gAIAQEAAD8AKp//2Q==")


def _db(path: Path, ddl: list[str], inserts: list[tuple[str, tuple]] = ()) -> sqlite3.Connection:
    path.parent.mkdir(parents=True, exist_ok=True)
    con = sqlite3.connect(path)
    for sql in ddl:
        con.execute(sql)
    for sql, params in inserts:
        con.execute(sql, params)
    con.commit()
    return con


def _snapshot_wal(db: Path, con: sqlite3.Connection) -> None:
    """Giữ lại DB + WAL trước khi đóng: đóng kết nối sẽ checkpoint và xóa WAL."""
    tmp = db.with_name(db.name + ".snap")
    shutil.copy(db, tmp)
    shutil.copy(str(db) + "-wal", str(tmp) + "-wal")
    con.close()
    tmp.replace(db)
    tmp.with_name(tmp.name + "-wal").replace(db.with_name(db.name + "-wal"))


def build_android(stage: Path) -> None:
    """Cây Android đã trích xuất: 1-1 + nhóm, danh bạ, cuộc gọi, ảnh có/không có, tin xóa/sửa."""
    dbdir = stage / "data/data/com.zing.zalo/databases"
    _db(dbdir / "zalo", [
        "CREATE TABLE contact_profile_5 (uid TEXT, dpn TEXT)",
        "CREATE TABLE contact_profile_zalo (uid TEXT, dpn TEXT)",
        "CREATE TABLE group_info_v6 (id TEXT, name TEXT)",
    ], [
        ("INSERT INTO contact_profile_5 VALUES (?, ?)", ("111", "Chủ máy")),
        ("INSERT INTO contact_profile_5 VALUES (?, ?)", ("222", "Bạn A")),
        ("INSERT INTO contact_profile_5 VALUES (?, ?)", ("333", "Bạn B")),
        ("INSERT INTO group_info_v6 VALUES (?, ?)", ("900", "Nhóm X")),
    ]).close()
    (dbdir / "phonecontactlist.bin").write_text(
        json.dumps([{"zaloUid": 444, "displayName": "Chị C"}], ensure_ascii=False), encoding="utf-8")

    # Hội thoại 1-1: 8 tin, trong đó tin 8 bị xóa và tin 3 bị sửa SAU khi đã ghi vào DB.
    conv = dbdir / "111/222.db"
    con = _db(conv, [CHAT_DDL], [
        ("INSERT INTO ChatContent VALUES (222, ?, ?, ?, ?)",
         (TS + 1_000, "Chào bạn, hẹn gặp lúc 9 giờ", "", SAMPLE)),
        ("INSERT INTO ChatContent VALUES (111, ?, ?, ?, ?)",
         (TS + 2_000, "Ok bạn, mình tới đúng giờ", "", None)),
        ("INSERT INTO ChatContent VALUES (222, ?, ?, ?, ?)",
         (TS + 3_000, "Nội dung gốc của tin số 3", "", None)),
        ("INSERT INTO ChatContent VALUES (111, ?, ?, ?, ?)",
         (TS + 4_000, "Ảnh này gửi bạn",
          "/sdcard/Android/media/com.zing.zalo/Pictures/Zalo/IMG1.jpg", None)),
        ("INSERT INTO ChatContent VALUES (222, ?, ?, ?, ?)",
         (TS + 5_000, "Tệp này đã mất khỏi máy",
          "/sdcard/Android/media/com.zing.zalo/Pictures/Zalo/GONE.jpg", None)),
        ("INSERT INTO ChatContent VALUES (111, ?, ?, ?, ?)",
         (TS + 6_000, "Danh bạ: 0912345678", "", None)),
        ("INSERT INTO ChatContent VALUES (222, ?, ?, ?, ?)",
         (TS + 7_000, "Tin nhắn thứ bảy", "", None)),
        ("INSERT INTO ChatContent VALUES (111, ?, ?, ?, ?)",
         (TS + 8_000, "Tin nhắn đã bị xóa khỏi máy", "", None)),
    ])
    con.execute("PRAGMA journal_mode=WAL")
    con.execute("PRAGMA wal_autocheckpoint=0")
    con.execute("DELETE FROM ChatContent WHERE rowid = 8")
    con.execute("UPDATE ChatContent SET MsgContent = ? WHERE rowid = 3",
                ("Nội dung đã bị sửa (bản đang thấy)",))
    con.commit()
    _snapshot_wal(conv, con)

    # Hội thoại nhóm: người gửi 333, tên nhóm lấy từ group_info_v6
    _db(dbdir / "111/group_900.db", [CHAT_DDL], [
        ("INSERT INTO ChatContent VALUES (333, ?, ?, ?, ?)", (TS + 9_000, "Chào cả nhóm", "", None)),
        ("INSERT INTO ChatContent VALUES (111, ?, ?, ?, ?)", (TS + 10_000, "Chào Bạn B", "", None)),
    ]).close()

    media = stage / "sdcard/Android/media/com.zing.zalo/Pictures/Zalo"
    media.mkdir(parents=True, exist_ok=True)
    (media / "IMG1.jpg").write_bytes(JPEG_1PX)
    # ảnh không được tin nhắn nào nhắc tới: nguồn đính kèm phải bị loại khỏi hồ sơ
    (media / "khong_dung.jpg").write_bytes(JPEG_1PX)
    junk = stage / "sdcard/Download/random.bin"
    junk.parent.mkdir(parents=True, exist_ok=True)
    junk.write_bytes(b"x" * 4096)


def build_ios(stage: Path) -> None:
    """Cây iOS: FrontBoard + Documents/chat_dbs, danh bạ và số điện thoại."""
    sandbox = "/private/var/mobile/Containers/Data/Application/UUID-1"
    app = stage / sandbox.lstrip("/")
    frontboard = stage / "private/var/mobile/Library/FrontBoard"
    # plist dùng đường dẫn POSIX cố định để tệp mẫu giống nhau trên mọi hệ điều hành
    blob = plistlib.dumps({"bundleIdentifier": "vn.com.vng.zingalo", "bundlePath": "/x",
                           "sandboxPath": sandbox}, fmt=plistlib.FMT_BINARY)
    _db(frontboard / "applicationState.db", [
        "CREATE TABLE application_identifier_tab (id INTEGER, application_identifier TEXT)",
        "CREATE TABLE kvs (application_identifier INTEGER, key INTEGER, value BLOB)",
    ], [
        ("INSERT INTO application_identifier_tab VALUES (5, ?)", ("vn.com.vng.zingalo",)),
        ("INSERT INTO kvs VALUES (5, 1, ?)", (blob,)),
    ]).close()

    docs = app / "Documents"
    _db(docs / "profile.sqlite", [
        "CREATE TABLE BuddyEntity (zaloid INTEGER, displayname TEXT, phoneNumber TEXT)",
        "CREATE TABLE ExtFriendRequestEntity (zaloid INTEGER, displayname TEXT)",
        "CREATE TABLE ProfileEntity (userid INTEGER, displayname TEXT, phone TEXT)",
    ], [
        ("INSERT INTO BuddyEntity VALUES (222, ?, ?)", ("Bạn A", "+84912223344")),
        ("INSERT INTO ExtFriendRequestEntity VALUES (?, ?)", (333, "Bạn C")),
        ("INSERT INTO ProfileEntity VALUES (111, ?, ?)", ("Chủ máy", "0901111222")),
    ]).close()
    _db(docs / "contact.sqlite", [
        "CREATE TABLE ContactEntity (uid INTEGER, fullname TEXT, mobile TEXT)",
    ], [
        ("INSERT INTO ContactEntity VALUES (333, ?, ?)", ("Bạn C", "0933333444")),
    ]).close()
    _db(docs / "chat_dbs/222.db", [CHAT_DDL], [
        ("INSERT INTO ChatContent VALUES (222, ?, ?, ?, ?)", (TS + 11_000, "Tin nhắn iOS", "", None)),
        ("INSERT INTO ChatContent VALUES (111, ?, ?, ?, ?)", (TS + 12_000, "Trả lời từ máy", "", None)),
    ]).close()


def main() -> None:
    staging = Path(tempfile.mkdtemp(prefix="golden_corpus_"))
    try:
        build_android(staging / "android")
        build_ios(staging / "ios")
        for name in ("android", "ios"):
            dest = ROOT / name
            shutil.rmtree(dest, ignore_errors=True)
            shutil.copytree(staging / name, dest)
    finally:
        shutil.rmtree(staging, ignore_errors=True)
    files = sorted((p for p in ROOT.rglob("*") if p.is_file()), key=lambda p: p.as_posix())
    print(f"Đã dựng {len(files)} tệp mẫu trong {ROOT}:")
    for path in files:
        print(f"  {path.relative_to(ROOT).as_posix():<62} {path.stat().st_size:>6} byte")


if __name__ == "__main__":
    main()
