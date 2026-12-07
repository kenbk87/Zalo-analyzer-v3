"""Kiểm thử parser Zalo Desktop trên cây thư mục tổng hợp (DB SQLite thường).

DB của Zalo PC thật là SQLCipher; ở đây dùng DB thường để kiểm tra phần chọn cột,
giải XOR, xác định chiều tin nhắn và nhóm. Phần giải mã được kiểm ở test_sqlcipher.
"""
from __future__ import annotations

import json
import shutil
import sqlite3
import tempfile
import unittest
from pathlib import Path

from tests.ntfs_fixture import build_ntfs_image
from zalo_analyzer.core.evidence.fs_index import FsIndex
from zalo_analyzer.core.evidence.selection import is_zalo_relevant
from zalo_analyzer.core.evidence.sqlcipher import encrypt_file
from zalo_analyzer.core.platforms.base import ParserError
from zalo_analyzer.core.platforms.desktop import (
    DesktopParser,
    decode_content,
    desktop_root,
    local_desktop_root,
    xor_with_key,
)
from zalo_analyzer.core.platforms.detector import detect_platform
from zalo_analyzer.core.services.analysis_service import AnalysisService, PlatformNotFoundError

KEY = "0123456789abcdef0123456789abcdef"
ACCOUNT = "1506458438436634547"


def build_tree(base: Path) -> Path:
    """Dựng ZaloData giả: 1 chat riêng + 1 nhóm, nội dung đã XOR bằng UIN."""
    root = base / "ZaloData"
    folder = root / "Database" / "_production" / ACCOUNT / "Core" / "Message"
    folder.mkdir(parents=True)

    chat = folder / "111.db"
    con = sqlite3.connect(str(chat))
    con.execute("CREATE TABLE message (msgId TEXT, message TEXT, ts INTEGER, fromUid TEXT, toUid TEXT)")
    con.executemany("INSERT INTO message VALUES (?,?,?,?,?)", [
        ("1", xor_with_key("Chào anh", KEY), 1_700_000_000_000, ACCOUNT, "111"),
        ("2", xor_with_key("Dạ vâng", KEY), 1_700_000_060, "111", ACCOUNT),
    ])
    con.commit()
    con.close()

    group = folder / "g222.db"
    con = sqlite3.connect(str(group))
    con.execute("CREATE TABLE msg (id INTEGER, content TEXT, timestamp INTEGER, senderId TEXT, direction TEXT)")
    con.executemany("INSERT INTO msg VALUES (?,?,?,?,?)", [
        (1, xor_with_key("Nhóm họp 9h", KEY), 1_700_000_100, "", "out"),
        (2, xor_with_key("Ok bạn", KEY), 1_700_000_200, "222", "in"),
    ])
    con.commit()
    con.close()
    return root


class DesktopParserTest(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.base = Path(self._tmp.name)
        self.root = build_tree(self.base)
        self.index = FsIndex(self.base)

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def _parse(self, secret: str = KEY) -> object:
        return DesktopParser(self.index, self.base, secret=secret).parse()

    def test_messages_content_and_direction(self):
        result = self._parse()
        self.assertEqual(result.platform, "desktop")
        self.assertEqual([a.id for a in result.accounts], [int(ACCOUNT)])
        self.assertEqual(result.group_ids, {222})
        self.assertEqual(result.conversation_count, 2)
        contents = {(m.conversation_id, m.content, m.sender_id, m.receiver_id) for m in result.messages}
        self.assertIn((111, "Chào anh", int(ACCOUNT), 111), contents)
        self.assertIn((111, "Dạ vâng", 111, int(ACCOUNT)), contents)
        self.assertIn((222, "Nhóm họp 9h", int(ACCOUNT), 222), contents)   # direction=out
        self.assertIn((222, "Ok bạn", 222, int(ACCOUNT)), contents)       # direction=in

    def test_timestamps_seconds_are_converted(self):
        result = self._parse()
        by_content = {m.content: m.timestamp_ms for m in result.messages}
        self.assertEqual(by_content["Chào anh"], 1_700_000_000_000)
        self.assertEqual(by_content["Dạ vâng"], 1_700_000_060_000)

    def test_source_file_is_relative_to_root(self):
        result = self._parse()
        self.assertTrue(all(m.source_file.endswith("Core/Message/111.db")
                            or m.source_file.endswith("Core/Message/g222.db")
                            for m in result.messages))

    def test_missing_key_is_explained(self):
        with self.assertRaises(ParserError) as ctx:
            DesktopParser(self.index, self.base).parse()
        self.assertIn("UIN", str(ctx.exception))

    def test_wrong_key_on_encrypted_db_is_explained(self):
        chat = self.root / "Database" / "_production" / ACCOUNT / "Core" / "Message" / "111.db"
        enc = chat.with_suffix(".enc")
        encrypt_file(chat, enc, KEY)
        chat.unlink()
        enc.rename(chat.with_suffix(".db"))
        fresh = FsIndex(self.base)
        with self.assertRaises(ParserError) as ctx:
            DesktopParser(fresh, self.base, secret="f" * 32).parse()
        self.assertIn("Không giải mã được", str(ctx.exception))

    def test_sink_receives_messages(self):
        seen: list = []
        DesktopParser(self.index, self.base, sink=seen.extend, secret=KEY).parse()
        self.assertEqual(len(seen), 4)


class DesktopRealSchemaTest(unittest.TestCase):
    """Schema thật của Zalo PC: cột sendDttm/fromUid/toUid, nội dung escape JSON + XOR."""

    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.base = Path(self._tmp.name)
        folder = self.base / "ZaloData" / "Database" / "_production" / ACCOUNT / "Core" / "Message"
        folder.mkdir(parents=True)
        con = sqlite3.connect(str(folder / "333.db"))
        con.execute("CREATE TABLE message (msgId TEXT, toUid TEXT, msgType INTEGER, sendDttm TEXT,"
                    " message TEXT, src INTEGER, fromUid TEXT, dName TEXT)")
        con.executemany("INSERT INTO message VALUES (?,?,?,?,?,?,?,?)", [
            ("1", "333", 1, "1700000300000", json.dumps(xor_with_key("Tin của chủ máy", KEY)), 10, "0", "Ken"),
            ("2", "333", 1, "1700000301000", json.dumps(xor_with_key("Trả lời", KEY)), 7, "333", "Nguyễn Văn A"),
        ])
        con.commit()
        con.close()

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def test_real_schema_messages(self):
        result = DesktopParser(FsIndex(self.base), self.base, secret=KEY).parse()
        by_content = {m.content: m for m in result.messages}
        self.assertIn("Tin của chủ máy", by_content)
        self.assertIn("Trả lời", by_content)
        sent = by_content["Tin của chủ máy"]
        self.assertEqual((sent.sender_id, sent.receiver_id), (int(ACCOUNT), 333))
        self.assertEqual(sent.timestamp_ms, 1_700_000_300_000)      # sendDttm tính bằng mili-giây
        received = by_content["Trả lời"]
        self.assertEqual((received.sender_id, received.receiver_id), (333, int(ACCOUNT)))


class DesktopNoFalseLabelsTest(unittest.TestCase):
    """Không gắn nhãn "đã bị xóa" cho dòng chỉ có status/cmd lạ.

    Dữ liệu thật cho thấy status = 3 / src = 13 / cmd = 12500 là tin vẫn hiển thị bình thường trong ứng dụng
    (ĐÃ TỪNG gắn nhầm nhãn "Đã bị xóa" cho các dòng này). Chỉ dòng thông báo "[Tin nhắn đã được thu hồi]" mới là
    dấu vết của tin bị thu hồi, và nội dung gốc của tin đó đã bị Zalo xóa khỏi CSDL.
    """

    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.base = Path(self._tmp.name)
        folder = self.base / "ZaloData" / "Database" / "_production" / ACCOUNT / "Core" / "Message"
        folder.mkdir(parents=True)
        con = sqlite3.connect(str(folder / "g444.db"))
        con.execute("CREATE TABLE message (msgId TEXT, toUid TEXT, msgType INTEGER, sendDttm TEXT,"
                    " message TEXT, src INTEGER, fromUid TEXT, status INTEGER, cmd INTEGER)")
        con.executemany("INSERT INTO message VALUES (?,?,?,?,?,?,?,?,?)", [
            ("1", "g444", 1, "1700000400000", json.dumps(xor_with_key("Tin thường", KEY)), 10, "444", 1, 511),
            ("2", "g444", 1, "1700000401000", json.dumps(xor_with_key("Tin lịch sử", KEY)), 13, "444", 3, 12500),
            ("3", "g444", 20, "1700000402000",
             json.dumps(xor_with_key("[Tin nhắn đã được thu hồi]", KEY)), 10, "444", 1, 511),
        ])
        con.commit()
        con.close()

    def test_status_and_cmd_do_not_mean_deleted(self):
        result = DesktopParser(FsIndex(self.base), self.base, secret=KEY).parse()
        by_content = {m.content: m for m in result.messages}
        self.assertEqual(by_content["Tin thường"].status, "")
        self.assertEqual(by_content["Tin lịch sử"].status, "")
        self.assertEqual(by_content["Tin lịch sử"].origin, "")
        # Thông báo thu hồi vẫn là một tin bình thường, chỉ để đối chiếu thời điểm thu hồi.
        self.assertEqual(by_content["[Tin nhắn đã được thu hồi]"].status, "")


class DesktopCatalogTest(unittest.TestCase):
    """Danh bạ (Index.db), nhóm và cách đọc tin dạng JSON (nhãn dán, cuộc gọi)."""

    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.base = Path(self._tmp.name)
        root = self.base / "ZaloData" / "Database" / "_production" / ACCOUNT
        folder = root / "Core" / "Message"
        folder.mkdir(parents=True)
        con = sqlite3.connect(str(root / "Core" / "Index.db"))
        con.execute("CREATE TABLE friend (userId TEXT, displayName TEXT, zaloName TEXT, username TEXT,"
                    " phoneNumber TEXT)")
        con.executemany("INSERT INTO friend VALUES (?,?,?,?,?)", [
            (ACCOUNT, "Ken", "Ken", "ken", ""),
            ("555", "Nguyễn Văn A", "A", "a", "84913291786"),
        ])
        con.execute('CREATE TABLE "group" (userId TEXT, displayName TEXT, memberIds TEXT)')
        con.execute('INSERT INTO "group" VALUES (?,?,?)',
                    ("g777", "Nhóm dự án", json.dumps([ACCOUNT, "555"])))
        # Một nhóm khác lưu memberIds kèm tên: phải học được tên thành viên từ đây.
        con.execute('INSERT INTO "group" VALUES (?,?,?)',
                    ("g778", "Nhóm khác", json.dumps([{"id": "999", "dName": "Trần B"}],
                                                    ensure_ascii=False)))
        con.commit()
        con.close()

        sticker = json.dumps({"id": 29557, "catId": 10882, "type": 7}, ensure_ascii=False)
        call = json.dumps({"action": "recommened.calltime", "description": "Cuộc gọi",
                           "params": json.dumps({"duration": 48, "calltype": 0})}, ensure_ascii=False)
        chat = folder / "555.db"
        con = sqlite3.connect(str(chat))
        con.execute("CREATE TABLE message (msgId TEXT, toUid TEXT, msgType INTEGER, sendDttm TEXT,"
                    " message TEXT, fromUid TEXT, dName TEXT)")
        con.executemany("INSERT INTO message VALUES (?,?,?,?,?,?,?)", [
            ("1", "555", 7, "1700000000000", xor_with_key(sticker, KEY), "555", "Nguyễn Văn A"),
            ("2", "555", 6, "1700000001000", xor_with_key(call, KEY), ACCOUNT, "Ken"),
            ("3", "555", 1, "1700000002000", xor_with_key("Tin nhắn mới", KEY), "123", "Lê Văn C"),
        ])
        con.commit()
        con.close()

        group = folder / "g777.db"
        con = sqlite3.connect(str(group))
        con.execute("CREATE TABLE message (msgId TEXT, message TEXT, sendDttm TEXT, fromUid TEXT,"
                    " dName TEXT)")
        con.execute("INSERT INTO message VALUES (?,?,?,?,?)",
                    ("1", xor_with_key("Chào cả nhóm", KEY), "1700000003000", "555", "Nguyễn Văn A"))
        con.commit()
        con.close()
        self.index = FsIndex(self.base)

    def test_emoji_survives_xor_round_trip(self):
        text = "Chào em 😍 và 😙 nhé"
        self.assertEqual(xor_with_key(xor_with_key(text, KEY), KEY), text)

    def test_contacts_learn_sender_name_from_message(self):
        result = DesktopParser(self.index, self.base, secret=KEY).parse()
        # 123 không có trong `friend` nhưng tin nhắn mang dName của người gửi.
        self.assertEqual(result.contacts.get(123), "Lê Văn C")
        self.assertEqual(result.contacts.get(555), "Nguyễn Văn A")   # danh bạ vẫn ưu tiên

    def test_group_message_receiver_is_the_group(self):
        result = DesktopParser(self.index, self.base, secret=KEY).parse()
        msg = next(m for m in result.messages if m.content == "Chào cả nhóm")
        self.assertEqual((msg.sender_id, msg.receiver_id), (555, 777))

    def test_catalog_names_phones_and_groups(self):
        result = DesktopParser(self.index, self.base, secret=KEY).parse()
        self.assertEqual(result.contacts.get(555), "Nguyễn Văn A")
        self.assertEqual(result.phones.get(555), "+84913291786")
        self.assertEqual(result.contacts.get(777), "Nhóm dự án")
        self.assertEqual(result.contacts.get(999), "Trần B")              # tên trong memberIds
        self.assertIn(777, result.group_ids)
        self.assertEqual(result.accounts[0].name, "Ken")

    def test_json_payloads_are_readable_and_calls_are_kept(self):
        from zalo_analyzer.core.services.calls import parse_call

        result = DesktopParser(self.index, self.base, secret=KEY).parse()
        by_content = {m.content: m for m in result.messages}
        self.assertIn("[Nhãn dán (sticker)]", by_content)
        call = by_content["Cuộc gọi thoại · 0:48"]
        info = parse_call(call.binnet_detail)
        self.assertIsNotNone(info)
        self.assertEqual((info.kind, info.call_type, info.duration), ("call", 0, 48))
        self.assertEqual((call.sender_id, call.receiver_id), (int(ACCOUNT), 555))
        self.assertIn('"catId"', by_content["[Nhãn dán (sticker)]"].metadata)   # JSON gốc còn nguyên


class DesktopRecoveryTest(unittest.TestCase):
    """Phục hồi tin nhắn đã xóa từ `-wal`/`-journal` của Zalo Desktop (DB ở đây là SQLite thường)."""

    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.base = Path(self._tmp.name)
        self.root = build_tree(self.base)
        self.chat = self.root / "Database" / "_production" / ACCOUNT / "Core" / "Message" / "111.db"

    def _copy_chat(self) -> Path:
        """Bản sao DB hội thoại trong một cây ZaloData mới, để tạo WAL/journal riêng."""
        target = self.base / "snap" / self.chat.relative_to(self.root.parent)
        target.parent.mkdir(parents=True)
        shutil.copyfile(self.chat, target)
        return target

    def test_recover_reads_deleted_row_from_wal(self) -> None:
        db = self._copy_chat()
        con = sqlite3.connect(str(db))
        try:
            con.execute("PRAGMA journal_mode=WAL")
            con.execute("PRAGMA wal_autocheckpoint=0")
            con.execute("DELETE FROM message WHERE msgId = '1'")
            con.commit()
            self.assertTrue(Path(str(db) + "-wal").is_file())      # chưa checkpoint: dòng cũ chỉ còn trong WAL
            snap = self.base / "wal_snap"
            shutil.copytree(self.base / "snap" / "ZaloData", snap / "ZaloData")
        finally:
            con.close()

        result = DesktopParser(FsIndex(snap), snap, secret=KEY, recover=True).parse()
        contents = [m.content for m in result.messages]
        self.assertIn("Dạ vâng", contents)
        self.assertNotIn("Chào anh", [m.content for m in result.messages if not m.status])
        recovered = next(m for m in result.messages if m.content == 'Chào anh')
        self.assertEqual(recovered.status, "Đã bị xóa")
        self.assertTrue(recovered.origin)
        self.assertIn("không còn", recovered.note)
        self.assertGreater(result.recovery["wal_frames"], 0)
        self.assertGreaterEqual(result.recovery["deleted"], 1)

    def test_recover_reads_deleted_row_from_journal(self) -> None:
        db = self._copy_chat()
        con = sqlite3.connect(str(db))
        try:
            con.execute("PRAGMA journal_mode=DELETE")
            con.execute("PRAGMA secure_delete=OFF")
            con.execute("BEGIN")
            con.execute("DELETE FROM message WHERE msgId = '1'")
            journal = Path(str(db) + "-journal")
            saved = self.base / "saved.journal"
            shutil.copyfile(journal, saved)      # journal đang giữ ảnh trang TRƯỚC khi xóa
            con.commit()
        finally:
            con.close()
        shutil.copyfile(saved, Path(str(db) + "-journal"))

        snap = self.base / "snap"
        result = DesktopParser(FsIndex(snap), snap, secret=KEY, recover=True).parse()
        recovered = next(m for m in result.messages if m.content == 'Chào anh')
        self.assertEqual(recovered.status, "Đã bị xóa")
        self.assertGreaterEqual(result.recovery["journal_pages"], 1)

    def test_recover_off_keeps_previous_behaviour(self) -> None:
        db = self._copy_chat()
        con = sqlite3.connect(str(db))
        con.execute("PRAGMA journal_mode=WAL")
        con.execute("PRAGMA wal_autocheckpoint=0")
        con.execute("DELETE FROM message WHERE msgId = '1'")
        con.commit()
        self.assertTrue(Path(str(db) + "-wal").is_file())
        con.close()

        snap = self.base / "snap"
        result = DesktopParser(FsIndex(snap), snap, secret=KEY).parse()
        self.assertEqual([m.content for m in result.messages], ["Dạ vâng"])
        self.assertEqual(result.recovery, {})


class DesktopDetectTest(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.base = Path(self._tmp.name)
        self.root = build_tree(self.base)

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def test_detect_returns_desktop_parser(self):
        info = detect_platform(FsIndex(self.base), self.base)
        self.assertIsNotNone(info)
        assert info is not None
        self.assertEqual(info.name, "desktop")
        self.assertIs(info.parser_cls, DesktopParser)

    def test_local_root_near_database_subfolder(self):
        self.assertEqual(local_desktop_root(self.root / "Database"), self.root)
        self.assertEqual(local_desktop_root(self.base), self.root)
        self.assertIsNone(local_desktop_root(self._tmp.name + "/khong_co"))

    def test_desktop_root_from_deep_image(self):
        deep = self.root / "Database" / "_production" / ACCOUNT
        self.assertEqual(desktop_root(FsIndex(self.base), deep), self.root)

    def test_selection_accepts_desktop_database(self):
        key = "users/x/appdata/roaming/zalodata/database/_production/1/core/message/1.db"
        self.assertTrue(is_zalo_relevant(key))
        self.assertFalse(is_zalo_relevant("users/x/other/msg.db"))


class DesktopPipelineTest(unittest.TestCase):
    """Chạy pipeline đầy đủ từ nguồn bằng chứng: thư mục và ảnh ổ cứng NTFS thô."""

    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.base = Path(self._tmp.name)
        self.root = build_tree(self.base)

    def _image(self, tree: dict[str, bytes] | None = None) -> Path:
        if tree is None:
            tree = {db.relative_to(self.base).as_posix(): db.read_bytes()
                    for db in sorted(self.root.rglob("*.db"))}
        return build_ntfs_image(self.base / "disk.raw", tree)

    def test_run_source_on_extracted_folder(self):
        service = AnalysisService()
        result, folder = service.run_source(self.root, self.base / "work", secret=KEY)
        self.assertEqual(service.last_source_kind, "folder")
        self.assertEqual(len(result.messages), 4)
        self.assertEqual(folder, self.root)

    def test_run_source_on_ntfs_image_backs_up_databases(self):
        image = self._image()
        service = AnalysisService()
        result, work = service.run_source(image, self.base / "work", secret=KEY)
        self.assertEqual(service.last_source_kind, "desktop_image")
        self.assertEqual(sorted(m.content for m in result.messages),
                         sorted(["Chào anh", "Dạ vâng", "Nhóm họp 9h", "Ok bạn"]))
        copied = work / "ZaloData" / "Database" / "_production" / ACCOUNT / "Core" / "Message"
        self.assertEqual(sorted(p.name for p in copied.glob("*.db")), ["111.db", "g222.db"])
        self.assertEqual(image.read_bytes()[3:11], b"NTFS    ")      # ảnh gốc không bị sửa

    def test_ntfs_image_without_zalo_data_is_reported(self):
        image = self._image({"Windows/System32/ntdll.dll": b"MZ" + b"\x00" * 200})
        with self.assertRaises(PlatformNotFoundError) as ctx:
            AnalysisService().run_source(image, self.base / "work")
        self.assertIn("ZaloData", str(ctx.exception))


class DecodeTest(unittest.TestCase):
    def test_xor_roundtrip(self):
        self.assertEqual(xor_with_key(xor_with_key("Tin nhắn tiếng Việt", KEY), KEY), "Tin nhắn tiếng Việt")

    def test_json_escaped_zalo_content_is_decoded(self):
        # Zalo PC lưu cột `message` dạng chuỗi JSON đã escape: bỏ escape rồi mới XOR được.
        escaped = json.dumps(xor_with_key("Xin chào anh", KEY))
        self.assertEqual(decode_content(escaped, KEY), "Xin chào anh")
        sticker = json.dumps(xor_with_key('{"id":29557,"catId":10882}', KEY))
        self.assertEqual(decode_content(sticker, KEY), '{"id":29557,"catId":10882}')

    def test_short_message_with_printable_ciphertext_is_decoded(self):
        # Bản mã của tin rất ngắn có thể toàn ký tự in được: tỉ lệ in được bằng nhau nên phải
        # dựa vào việc bản giải mở đầu bằng `"` (JSON chuỗi) chứ không giữ nguyên bản mã.
        for text in ("Chày cối", "Nôta", "ừ"):
            cipher = xor_with_key(json.dumps(text, ensure_ascii=False), KEY)
            self.assertEqual(decode_content(json.dumps(cipher), KEY), text)

    def test_decode_content_keeps_plain_text(self):
        self.assertEqual(decode_content("không mã hóa", KEY), "không mã hóa")
        self.assertEqual(decode_content(xor_with_key("bí mật", KEY), KEY), "bí mật")
        self.assertEqual(decode_content("", KEY), "")


if __name__ == "__main__":
    unittest.main()
