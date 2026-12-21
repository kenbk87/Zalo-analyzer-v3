"""Test lõi bằng dữ liệu giả lập. Chạy: python -m unittest discover -s tests -v"""
import json
import plistlib
import sqlite3
import struct
import tempfile
import unittest
from pathlib import Path

from zalo_analyzer.core.parsers.binnet import BinNetError, binnet_to_dict, parse_binnet, render_binnet
from zalo_analyzer.core.recovery.journal import MAGIC, page_checksum
from zalo_analyzer.core.services.analysis_service import AnalysisService, PlatformNotFoundError
from zalo_analyzer.core.services.attachments import STEM_KEY
from zalo_analyzer.core.services.dataframe import build_dataframe
from zalo_analyzer.core.timeutil import format_ms, format_tz, parse_day_ms, parse_tz

# Mẫu BinNet thật từ bytedata.txt (đã sửa "" -> ")
SAMPLE = (b'\x00\x00\x00\x06\x00\x00\x00\x93\x00\x00\x00,\x00\x00\x00\x04\x00\x00\x00\x00\x00\x00\x00-\x00\x00\x00\x13'
          b'recommened.calltime\x00\x00\x00.\x00\x00\x005{"calltype":0,"callback":1,"reason":-1,"duration":77}'
          b'\x00\x00\x00/\x00\x00\x00\x101 ph\xc3\xbat 17 gi\xc3\xa2y\x00\x00\x000\x00\x00\x00\x0fhttps://zalo.me'
          b'\x00\x00\x00\x0f\x00\x00\x00?\x00\x00\x00\xbf\x00\x00\x00\x04\x00\x00\x00\x00\x00\x00\x00\xc0\x00\x00\x00\x02'
          b'\x00\x00\x00\x00\x00\xc3\x00\x00\x00\x01\x00\x00\x00\x00\xc6\x00\x00\x00\x02\x00\x00\x00\x00\x00\xc7'
          b'\x00\x00\x00\x02\xff\xff\x00\x00\x00\xca\x00\x00\x00\x04\x00\x00\x00\x00')
TS = 1_700_000_000_000  # 2023-11-14 22:13:20 UTC


def make_db(path: Path, ddl: list[str], inserts: list[tuple[str, tuple]] = ()):
    path.parent.mkdir(parents=True, exist_ok=True)
    con = sqlite3.connect(path)
    for s in ddl:
        con.execute(s)
    for sql, params in inserts:
        con.execute(sql, params)
    con.commit()
    con.close()


class BinNetTests(unittest.TestCase):
    def test_sample_structure(self):
        secs = parse_binnet(SAMPLE)
        self.assertEqual([s.section_id for s in secs], [6, 15])
        d = binnet_to_dict(SAMPLE)
        self.assertEqual(d[6][0x2d], "recommened.calltime")
        self.assertEqual(json.loads(d[6][0x2e])["duration"], 77)
        self.assertEqual(d[6][0x30], "https://zalo.me")
        self.assertIn("1 phút 17 giây", render_binnet(SAMPLE))

    def test_truncated_falls_back(self):
        with self.assertRaises(BinNetError):
            parse_binnet(SAMPLE[:50])
        self.assertTrue(render_binnet(SAMPLE[:50]))  # fallback ASCII, không ném lỗi

    def test_empty(self):
        self.assertEqual(render_binnet(None), "")
        self.assertEqual(render_binnet(b""), "")


class TimeTests(unittest.TestCase):
    def test_roundtrip(self):
        for h in (0, 7, -5, 5.5):
            self.assertEqual(parse_tz(format_tz(h)), h)
        with self.assertRaises(ValueError):
            parse_tz("GMT+7")

    def test_day_filter_bounds_follow_display_timezone(self):
        self.assertIsNone(parse_day_ms("", 7))
        start = parse_day_ms("2023-11-15", 7)
        end = parse_day_ms("2023-11-15", 7, end=True)
        self.assertEqual(format_ms(start, 7), "2023-11-15 00:00:00")
        self.assertEqual(format_ms(end, 7), "2023-11-15 23:59:59")
        self.assertEqual(end - start, 86_400_000 - 1)
        with self.assertRaises(ValueError):
            parse_day_ms("15/11/2023", 7)


class AndroidTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self.zalo = self.root / "data" / "data" / "com.zing.zalo"
        self.dbdir = self.zalo / "databases"

    def tearDown(self):
        self.tmp.cleanup()

    def _contacts(self):
        make_db(self.dbdir / "zalo", [
            "CREATE TABLE contact_profile_5 (uid TEXT, dpn TEXT)",
            "CREATE TABLE chat_content (senderUid TEXT, senderName TEXT, message TEXT, ownerId TEXT,"
            " timestamp INTEGER, localpath TEXT, currentUserUid TEXT)",
            "CREATE TABLE contact_profile_zalo (uid TEXT, dpn TEXT)",
            "CREATE TABLE group_info_v6 (id TEXT, name TEXT)",
        ], [("INSERT INTO contact_profile_5 VALUES ('111','Chủ máy')", ()),
            ("INSERT INTO contact_profile_5 VALUES ('222','Bạn A')", ()),
            ("INSERT INTO group_info_v6 VALUES ('900','Nhóm X')", ())])
        (self.dbdir / "phonecontactlist.bin").write_text(
            json.dumps([{"zaloUid": 333, "displayName": "Bạn B"}]), encoding="utf-8")

    def test_per_conversation(self):
        self._contacts()
        ddl = ["CREATE TABLE ChatContent (SenderId INTEGER, TimeStamp INTEGER, MsgContent TEXT, LocalPath TEXT, BinNet BLOB)"]
        make_db(self.dbdir / "111" / "222.db", ddl, [
            ("INSERT INTO ChatContent VALUES (222, ?, 'xin chào', '', ?)", (TS, SAMPLE)),
            ("INSERT INTO ChatContent VALUES (111, ?, '0912345678', '/a.jpg', NULL)", (TS + 1000,))])
        make_db(self.dbdir / "111" / "group_900.db", ddl, [
            ("INSERT INTO ChatContent VALUES (333, ?, 'chào nhóm', '', NULL)", (TS + 2000,))])
        (self.zalo.parent.parent.parent / "sdcard" / "media" / "Pictures" / "Zalo").mkdir(parents=True)

        result = AnalysisService().run(self.root)
        self.assertEqual(result.platform, "android")
        self.assertEqual([a.id for a in result.accounts], [111])
        self.assertEqual(result.conversation_count, 2)
        self.assertEqual(len(result.messages), 3)
        self.assertEqual(len(result.attachments), 1)

        df = build_dataframe(result, 7)
        self.assertIn("Thời gian (UTC+7)", df.columns)
        row = df.iloc[0]
        self.assertEqual(row["Thời gian (UTC+7)"], "2023-11-15 05:13:20")  # 22:13:20 UTC + 7h
        self.assertEqual(row["Tên người gửi"], "Bạn A")
        self.assertEqual(row["Tên người nhận"], "Chủ máy")      # đối tác gửi -> chủ máy nhận
        self.assertEqual(df.iloc[1]["Tên người nhận"], "Bạn A")  # chủ máy gửi -> đối tác nhận
        self.assertEqual(df.iloc[2]["Tên hội thoại"], "Nhóm X")
        self.assertIn("Dữ liệu BinNet", df.columns)
        self.assertEqual(build_dataframe(result, 0).iloc[0]["Thời gian (UTC)"], "2023-11-14 22:13:20")

    def test_single_db_variant(self):
        self._contacts()
        # tạo lại DB 'zalo' với schema cũ (xóa file cũ trước)
        (self.dbdir / "zalo").unlink()
        make_db(self.dbdir / "zalo", [
            "CREATE TABLE contact_profile_5 (uid TEXT, dpn TEXT)",
            "CREATE TABLE chat_content (senderUid TEXT, senderName TEXT, message TEXT, ownerId TEXT,"
            " timestamp INTEGER, localpath TEXT, currentUserUid TEXT)",
        ], [("INSERT INTO contact_profile_5 VALUES ('111','Chủ máy')", ()),
            ("INSERT INTO contact_profile_5 VALUES ('222','Bạn A')", ()),
            ("INSERT INTO chat_content VALUES ('222','Bạn A','hi','222',?, '', '111')", (TS,)),
            ("INSERT INTO chat_content VALUES ('111','Chủ máy','hello','group_900',?, '', '111')", (TS + 1,))])
        result = AnalysisService().run(self.root)
        self.assertEqual(len(result.messages), 2)
        df = build_dataframe(result, 0)
        self.assertEqual(df.iloc[0]["Tên người nhận"], "Chủ máy")
        self.assertEqual(df.iloc[1]["ID hội thoại"], "900")

    def test_original_db_not_modified(self):
        self._contacts()
        before = (self.dbdir / "zalo").read_bytes()
        AnalysisService().run(self.root)
        self.assertEqual(before, (self.dbdir / "zalo").read_bytes())

    def test_unknown_image(self):
        with self.assertRaises(PlatformNotFoundError):
            AnalysisService().run(self.root)


class IOSTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self.app = self.root / "private/var/mobile/Containers/Data/Application/UUID-1"
        fb = self.root / "private/var/mobile/Library/FrontBoard"
        blob = plistlib.dumps({"bundleIdentifier": "vn.com.vng.zingalo", "bundlePath": "/x",
                               "sandboxPath": "/private/var/mobile/Containers/Data/Application/UUID-1"},
                              fmt=plistlib.FMT_BINARY)
        make_db(fb / "applicationState.db", [
            "CREATE TABLE application_identifier_tab (id INTEGER, application_identifier TEXT)",
            "CREATE TABLE kvs (application_identifier INTEGER, key INTEGER, value BLOB)",
        ], [("INSERT INTO application_identifier_tab VALUES (5, 'vn.com.vng.zingalo')", ()),
            ("INSERT INTO kvs VALUES (5, 1, ?)", (blob,))])
        make_db(self.app / "Documents/profile.sqlite", [
            "CREATE TABLE BuddyEntity (zaloid INTEGER, displayname TEXT)",
            "CREATE TABLE ExtFriendRequestEntity (zaloid INTEGER, displayname TEXT)",
            "CREATE TABLE ProfileEntity (userid INTEGER, displayname TEXT)",
        ], [("INSERT INTO BuddyEntity VALUES (222, 'Bạn A')", ()),
            ("INSERT INTO ProfileEntity VALUES (111, 'Chủ máy')", ())])

    def tearDown(self):
        self.tmp.cleanup()

    def test_phone_numbers_from_profile_entities(self):
        (self.app / "Documents/profile.sqlite").unlink()
        make_db(self.app / "Documents/profile.sqlite", [
            "CREATE TABLE BuddyEntity (zaloid INTEGER, displayname TEXT, phoneNumber TEXT)",
            "CREATE TABLE ExtFriendRequestEntity (zaloid INTEGER, displayname TEXT)",
            "CREATE TABLE ProfileEntity (userid INTEGER, displayname TEXT, phone TEXT)",
        ], [("INSERT INTO BuddyEntity VALUES (222, 'Bạn A', '+84912223344')", ()),
            ("INSERT INTO ProfileEntity VALUES (111, 'Chủ máy', '0901111222')", ())])
        make_db(self.app / "Documents/chat_dbs/222.db", [
            "CREATE TABLE ChatContent (SenderId INTEGER, TimeStamp INTEGER, MsgContent TEXT, LocalPath TEXT, BinNet BLOB)"],
            [("INSERT INTO ChatContent VALUES (222, ?, 'iOS', '', NULL)", (TS,))])

        result = AnalysisService().run(self.root)
        self.assertEqual(result.phones, {222: "+84912223344", 111: "0901111222"})

    def test_phone_numbers_from_secondary_contact_sqlite(self):
        make_db(self.app / "Documents/contact.sqlite", [
            "CREATE TABLE ContactEntity (uid INTEGER, fullname TEXT, mobile TEXT)",
        ], [("INSERT INTO ContactEntity VALUES (333, 'Bạn C', '0933333444')", ())])
        make_db(self.app / "Documents/chat_dbs/222.db", [
            "CREATE TABLE ChatContent (SenderId INTEGER, TimeStamp INTEGER, MsgContent TEXT, LocalPath TEXT, BinNet BLOB)"],
            [("INSERT INTO ChatContent VALUES (222, ?, 'iOS', '', NULL)", (TS,))])

        result = AnalysisService().run(self.root)
        self.assertEqual(result.phones[333], "0933333444")

    def test_loose_conversation_db_in_chat_dbs(self):
        # Bản sao lưu mất thư mục tài khoản: DB hội thoại nằm ngay trong Documents/chat_dbs
        make_db(self.app / "Documents/chat_dbs/222.db", [
            "CREATE TABLE ChatContent (SenderId INTEGER, TimeStamp INTEGER, MsgContent TEXT, LocalPath TEXT, BinNet BLOB)"],
            [("INSERT INTO ChatContent VALUES (222, ?, 'iOS rời', '', NULL)", (TS,))])
        result = AnalysisService().run(self.root)
        self.assertEqual(result.platform, "ios")
        self.assertEqual([m.content for m in result.messages], ["iOS rời"])

    def test_own_media_folder_is_an_attachment_source(self):
        """Zalo iOS chép ảnh/video/tệp nhận được vào Documents/<uid>/image|video|file: phải lấy làm nguồn đính kèm."""
        media = self.app / "Documents/111/image"
        media.mkdir(parents=True)
        (media / "photo.jpg").write_bytes(b"anh")
        make_db(self.app / "Documents/chat_dbs/222.db", [
            "CREATE TABLE ChatContent (SenderId INTEGER, TimeStamp INTEGER, MsgContent TEXT, LocalPath TEXT, BinNet BLOB)"],
            [("INSERT INTO ChatContent VALUES (222, ?, 'co anh', ?, NULL)",
              (TS, "/var/mobile/Containers/Data/Application/UUID-1/Documents/111/image/photo.jpg"))])
        result = AnalysisService().run(self.root)
        self.assertIn("Documents/111/image", [s.label for s in result.attachments])
        self.assertIn("photo.jpg", build_dataframe(result, 0).iloc[0]["File đính kèm"])
        self.assertNotIn("không có trong ảnh", build_dataframe(result, 0).iloc[0]["File đính kèm"])
    def test_chat_dbs_variant(self):
        make_db(self.app / "Documents/chat_dbs/111/222.db", [
            "CREATE TABLE ChatContent (SenderId INTEGER, TimeStamp INTEGER, MsgContent TEXT, LocalPath TEXT, BinNet BLOB)"],
            [("INSERT INTO ChatContent VALUES (222, ?, 'iOS hi', '', NULL)", (TS,))])
        result = AnalysisService().run(self.root)
        self.assertEqual(result.platform, "ios")
        self.assertEqual([a.id for a in result.accounts], [111])
        self.assertEqual(build_dataframe(result, 0).iloc[0]["Tên người nhận"], "Chủ máy")

    def test_app_dir_found_when_kvs_blob_is_missing(self):
        # applicationState.db không có blob kvs (bản sao lưu bị cắt / iOS đổi schema):
        # trước đây parser báo lỗi và dừng, nay phải tìm được thư mục Zalo theo chính dữ liệu.
        fb = self.root / "private/var/mobile/Library/FrontBoard"
        (fb / "applicationState.db").unlink()
        make_db(fb / "applicationState.db", [
            "CREATE TABLE application_identifier_tab (id INTEGER, application_identifier TEXT)",
            "CREATE TABLE kvs (application_identifier INTEGER, key INTEGER, value BLOB)"], [])
        make_db(self.app / "Documents/chat.sqlite", [
            "CREATE TABLE ChatEntity (userid INTEGER, fuid INTEGER, tuid INTEGER, message TEXT, ts INTEGER,"
            " metadata BLOB)"],
            [("INSERT INTO ChatEntity VALUES (111, 222, 111, 'a', ?, NULL)", (TS,))])
        result = AnalysisService().run(self.root)
        self.assertEqual(result.platform, "ios")
        self.assertEqual(len(result.messages), 1)

    def test_chat_sqlite_variant(self):
        make_db(self.app / "Documents/chat.sqlite", [
            "CREATE TABLE ChatEntity (userid INTEGER, fuid INTEGER, tuid INTEGER, message TEXT, ts INTEGER, metadata BLOB)"],
            [("INSERT INTO ChatEntity VALUES (111, 222, 111, 'a', ?, NULL)", (TS,)),
             ("INSERT INTO ChatEntity VALUES (111, 111, 222, 'b', ?, NULL)", (TS + 1,))])
        make_db(self.app / "Documents/chatgroup.sqlite", [
            "CREATE TABLE ChatGroupEntity (fuid INTEGER, tuid INTEGER, message TEXT, ts INTEGER, metadata BLOB)",
            "CREATE TABLE GroupEntity (groupid INTEGER, name TEXT)"],
            [("INSERT INTO ChatGroupEntity VALUES (222, 900, 'g', ?, NULL)", (TS + 2,)),
             ("INSERT INTO GroupEntity VALUES (900, 'Nhóm X')", ())])
        result = AnalysisService().run(self.root)
        self.assertEqual(len(result.messages), 3)
        self.assertEqual(result.conversation_count, 2)
        df = build_dataframe(result, 0)
        self.assertEqual(df.iloc[2]["Tên hội thoại"], "Nhóm X")


class AndroidSourcesTests(unittest.TestCase):
    """Ảnh có nhiều nơi chứa dữ liệu: phải đọc hết tin nhắn và chỉ xuất thư mục đính kèm thật sự dùng tới."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self.zalo = self.root / "data/data/com.zing.zalo"
        self.dbs = self.zalo / "databases"

    def tearDown(self):
        self.tmp.cleanup()

    def _main_db(self, name="zalo", with_chat_content=False):
        ddl = ["CREATE TABLE contact_profile_5 (uid TEXT, dpn TEXT)",
               "CREATE TABLE group_info_v6 (id TEXT, name TEXT)"]
        rows = [("INSERT INTO contact_profile_5 VALUES ('111','Chủ máy')", ()),
                ("INSERT INTO contact_profile_5 VALUES ('222','Bạn A')", ()),
                ("INSERT INTO group_info_v6 VALUES ('900','Nhóm X')", ())]
        if with_chat_content:
            ddl.append("CREATE TABLE chat_content (senderUid TEXT, senderName TEXT, message TEXT, ownerId TEXT,"
                       " timestamp INTEGER, localpath TEXT, currentUserUid TEXT)")
            rows.append(("INSERT INTO chat_content VALUES ('222','Bạn A','từ DB chính','222',?, NULL, '111')", (TS,)))
        make_db(self.dbs / name, ddl, rows)

    @staticmethod
    def _conv(path: Path, rows: list[tuple[str, tuple]]) -> None:
        make_db(path, ["CREATE TABLE ChatContent (SenderId INTEGER, TimeStamp INTEGER, MsgContent TEXT, LocalPath TEXT,"
                       " BinNet BLOB)"], rows)

    def test_reads_every_message_source_and_keeps_only_used_media(self):
        self._main_db(with_chat_content=True)
        self._conv(self.dbs / "111" / "222.db", [
            ("INSERT INTO ChatContent VALUES (222, ?, 'ảnh', '/sdcard/Pictures/Zalo/IMG1.JPG', NULL)", (TS + 1,)),
            ("INSERT INTO ChatContent VALUES (111, ?, 'trả lời', '', NULL)", (TS + 2,))])
        # Dữ liệu nằm rời ngay trong thư mục databases (không có thư mục tài khoản cho nó)
        self._conv(self.dbs / "333.db", [
            ("INSERT INTO ChatContent VALUES (333, ?, 'tin rời', '', NULL)", (TS + 3,))])
        (self.root / "sdcard/media/Pictures/Zalo").mkdir(parents=True)
        (self.root / "sdcard/media/Pictures/Zalo/IMG1.JPG").write_bytes(b"a")
        (self.root / "sdcard/Zalo/Pictures").mkdir(parents=True)
        (self.root / "sdcard/Zalo/Pictures/OTHER.JPG").write_bytes(b"b")

        result = AnalysisService().run(self.root)
        self.assertEqual(sorted(m.content for m in result.messages), ["tin rời", "trả lời", "ảnh"])
        self.assertNotIn("từ DB chính", [m.content for m in result.messages])   # không nhân đôi dữ liệu
        self.assertEqual(result.group_ids, {900})
        self.assertEqual(result.referenced_names, {"img1.jpg"})
        self.assertEqual([a.label for a in result.attachments], ["Pictures/Zalo"])
        # Chỉ mục có cả khóa theo phần gốc tên (STEM_KEY): DB ghi "anh.jpg" còn trên đĩa có thể là "anh.jxl".
        self.assertEqual({k: v for k, v in result.attachment_files.items() if not k.startswith(STEM_KEY)},
                         {"img1.jpg": (0, "IMG1.JPG")})
        self.assertEqual(result.attachment_files[STEM_KEY + "img1"], (0, "IMG1.JPG"))

    def test_keeps_all_media_when_no_message_points_at_a_file(self):
        self._main_db()
        self._conv(self.dbs / "111" / "222.db", [
            ("INSERT INTO ChatContent VALUES (222, ?, 'không đính kèm', '', NULL)", (TS,))])
        (self.root / "sdcard/media/Pictures/Zalo").mkdir(parents=True)
        (self.root / "sdcard/media/Pictures/Zalo/IMG1.JPG").write_bytes(b"a")
        (self.root / "sdcard/Zalo/Pictures").mkdir(parents=True)
        (self.root / "sdcard/Zalo/Pictures/OTHER.JPG").write_bytes(b"b")

        result = AnalysisService().run(self.root)
        self.assertEqual(sorted(a.label for a in result.attachments), ["Pictures/Zalo", "Zalo/Pictures"])

    def test_falls_back_to_single_db_when_conversation_dbs_have_no_messages(self):
        self._main_db(with_chat_content=True)
        self._conv(self.dbs / "111" / "222.db", [])                       # DB hội thoại rỗng (đã xóa hết)
        result = AnalysisService().run(self.root)
        self.assertEqual([m.content for m in result.messages], ["từ DB chính"])

    def test_phone_numbers_from_contacts_bin_and_profile_table(self):
        make_db(self.dbs / "zalo", [
            "CREATE TABLE contact_profile_5 (uid TEXT, dpn TEXT, phone TEXT)",
            "CREATE TABLE group_info_v6 (id TEXT, name TEXT)",
        ], [("INSERT INTO contact_profile_5 VALUES ('111','Chủ máy','0901111222')", ()),
            ("INSERT INTO contact_profile_5 VALUES ('222','Bạn A','')", ()),
            ("INSERT INTO contact_profile_5 VALUES ('333','Bạn C','0913333444')", ())])
        (self.dbs / "phonecontactlist.bin").write_text(json.dumps([
            {"zaloUid": 222, "displayName": "Bạn A", "phoneNumber": "+84912223344"},
            {"zaloUid": 444, "displayName": "Bạn D", "phoneNumbers": ["+84955556666"]},
        ]), encoding="utf-8")
        self._conv(self.dbs / "111" / "222.db", [
            ("INSERT INTO ChatContent VALUES (222, ?, 'hi', '', NULL)", (TS,))])

        result = AnalysisService().run(self.root)
        self.assertEqual(result.phones[222], "+84912223344")      # .bin đọc trước nên thắng bảng hồ sơ
        self.assertEqual(result.phones[333], "0913333444")
        self.assertEqual(result.phones[444], "+84955556666")      # giá trị dạng danh sách

    def test_phone_numbers_from_unknown_columns_and_bin_wrappers(self):
        # Bảng/cột do bản Zalo khác đặt tên: friend_list.sdt, contact_extra.note (số nằm trong cột tên lạ)
        make_db(self.dbs / "zalo", [
            "CREATE TABLE contact_profile_5 (uid TEXT, dpn TEXT, phone TEXT)",
            "CREATE TABLE friend_list (friendId TEXT, friendName TEXT, sdt TEXT)",
            "CREATE TABLE contact_extra (zaloid INTEGER, nickname TEXT, note TEXT)",
            "CREATE TABLE contact_meta (zaloid INTEGER, payload TEXT)",
            "CREATE TABLE group_info_v6 (id TEXT, name TEXT)",
        ], [("INSERT INTO contact_profile_5 VALUES ('111','Chủ máy','')", ()),
            ("INSERT INTO friend_list VALUES ('555','Bạn E','0987 654 321')", ()),
            ("INSERT INTO contact_extra VALUES (666,'Bạn F','+84917778888')", ()),
            ("INSERT INTO contact_meta VALUES (999, ?)", (json.dumps({"phoneNumber": "+84918889999", "id": 123}),))])
        # Tệp .bin không có trong danh sách cố định, lại bọc {"data": [...]} và số nằm trong dict con
        (self.dbs / "contact_backup.bin").write_text(json.dumps({"data": [
            {"zaloUid": 444, "displayName": "Bạn D", "phone": {"number": "+84955556666"}},
            {"zaloUid": 777, "displayName": "Bạn G", "phoneNumbers": [{"number": "0907777666"}]},
        ]}), encoding="utf-8")
        self._conv(self.dbs / "111" / "222.db", [
            ("INSERT INTO ChatContent VALUES (222, ?, 'hi', '', NULL)", (TS,))])

        result = AnalysisService().run(self.root)
        self.assertEqual(result.phones[555], "0987 654 321")       # cột sdt có tên gợi ý
        self.assertEqual(result.phones[666], "+84917778888")       # số trong cột 'note' của bảng danh bạ
        self.assertEqual(result.phones[444], "+84955556666")       # .bin bọc data + dict con
        self.assertEqual(result.phones[777], "0907777666")         # danh sách dict con
        self.assertEqual(result.phones[999], "+84918889999")       # số nằm trong JSON của cột metadata

    def test_negative_integer_binnet_does_not_break_analysis(self):
        # Cột BinNet bị ghi sai kiểu (INTEGER -1) từng làm binnet_views gọi bytes(-1) -> "negative count".
        self._main_db()
        self._conv(self.dbs / "111" / "222.db", [
            ("INSERT INTO ChatContent VALUES (222, ?, 'hi', '', -1)", (TS,))])

        result = AnalysisService().run(self.root)
        self.assertEqual(result.messages[0].binnet, "")
        self.assertEqual(result.messages[0].binnet_detail, "BinNet kiểu số: -1")

    def test_phone_numbers_from_secondary_contact_db(self):
        self._main_db()
        make_db(self.dbs / "contact_backup.db", [
            "CREATE TABLE Friend (friendId TEXT, friendName TEXT, mobile TEXT)",
        ], [("INSERT INTO Friend VALUES ('888','Bạn H','0938888999')", ())])
        self._conv(self.dbs / "111" / "222.db", [
            ("INSERT INTO ChatContent VALUES (222, ?, 'hi', '', NULL)", (TS,))])

        result = AnalysisService().run(self.root)
        self.assertEqual(result.phones[888], "0938888999")

    def test_deleted_contact_phone_recovered_from_journal(self):
        main = self.dbs / "zalo"
        make_db(main, [
            "CREATE TABLE contact_profile_5 (uid TEXT, dpn TEXT, phone TEXT)",
            "CREATE TABLE group_info_v6 (id TEXT, name TEXT)",
        ], [(f"INSERT INTO contact_profile_5 VALUES ('{1000 + i}','Bạn {i}','0900{i:06d}')", ())
            for i in range(1, 31)] + [("INSERT INTO group_info_v6 VALUES ('900','Nhóm X')", ())])
        c = sqlite3.connect(main)
        page_size = c.execute("PRAGMA page_size").fetchone()[0]
        pages = c.execute("PRAGMA page_count").fetchone()[0]
        page2 = main.read_bytes()[page_size:2 * page_size]
        c.execute("PRAGMA secure_delete=OFF")
        c.execute("DELETE FROM contact_profile_5 WHERE uid='1010'")
        c.commit()
        c.close()

        header = struct.pack(">8sIIIII", MAGIC, 1, 0, pages, 512, page_size) + b"\x00" * (512 - 28)
        record = struct.pack(">I", 2) + page2 + struct.pack(">I", page_checksum(page2, 0))
        Path(str(main) + "-journal").write_bytes(header + record)
        self._conv(self.dbs / "111" / "222.db", [
            ("INSERT INTO ChatContent VALUES (222, ?, 'hi', '', NULL)", (TS,))])

        result = AnalysisService().run(self.root, recover=True)
        self.assertEqual(result.phones[1010], "0900000010")          # số của liên hệ đã xóa, chỉ còn trong journal
        self.assertEqual(result.phones[1001], "0900000001")          # dòng còn sống vẫn đọc bình thường

    def test_main_db_can_be_named_zalo_db(self):
        self._main_db(name="zalo.db")
        self._conv(self.dbs / "111" / "222.db", [
            ("INSERT INTO ChatContent VALUES (222, ?, 'hi', '', NULL)", (TS,))])
        result = AnalysisService().run(self.root)
        self.assertEqual([m.content for m in result.messages], ["hi"])


if __name__ == "__main__":
    unittest.main()