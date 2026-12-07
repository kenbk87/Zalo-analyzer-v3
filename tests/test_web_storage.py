"""Kiểm thử bộ thu lưu trữ web (LevelDB) của Zalo trên di động."""
from __future__ import annotations

import tempfile
import unittest
from pathlib import Path

from tests.leveldb_fixture import build_log, build_table, local_storage_key, local_storage_value
from zalo_analyzer.core.evidence.fs_index import FsIndex
from zalo_analyzer.core.evidence.web_storage import (
    collect,
    decode_blob,
    discover,
    kind_of,
    origin_from_dir,
    read_file,
)

ANDROID = "/data/data/com.zing.zalo/app_webview/Default/Local Storage/leveldb/000003.log"
IOS = "/private/var/mobile/Containers/Data/Application/ABC/Library/WebKit/WebsiteData/Default/LocalStorage/x.log"
IDB = "/private/var/mobile/Containers/Data/Application/ABC/Library/WebKit/WebsiteData/IndexedDB/v0/CURRENT"


class KindTest(unittest.TestCase):
    def test_detects_storage_kinds(self) -> None:
        self.assertEqual(kind_of(ANDROID), "local_storage")
        self.assertEqual(kind_of(IOS), "local_storage")
        self.assertEqual(kind_of(IDB), "indexeddb")
        self.assertIsNone(kind_of("/data/data/com.zing.zalo/databases/1/ChatContent.db"))

    def test_origin_from_dir(self) -> None:
        self.assertEqual(origin_from_dir("https_zalo.me_0.indexeddb.leveldb"), "https://zalo.me")
        self.assertEqual(origin_from_dir("https_localhost_8080.indexeddb.leveldb"), "https://localhost:8080")
        self.assertEqual(origin_from_dir("v0"), "")


class CollectTest(unittest.TestCase):
    def setUp(self) -> None:
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.base = Path(tmp.name)
        app = self.base / "private/var/mobile/Containers/Data/Application/ABC"
        self.storage = app / "Library/WebKit/WebsiteData/Default/Local Storage/leveldb"
        self.storage.mkdir(parents=True)
        build_log(self.storage / "000003.log", [
            (5, [(local_storage_key("https://zalo.me", "access_token"), local_storage_value("token-cu")),
                 (local_storage_key("https://zalo.me", "draft"), local_storage_value('{"text":"xin chào"}'))]),
            (9, [(local_storage_key("https://zalo.me", "access_token"), local_storage_value("token-moi")),
                 (local_storage_key("https://zalo.me", "link"), local_storage_value("https://zalo.me/x"))]),
        ])
        build_table(self.storage / "000005.ldb", [
            (local_storage_key("https://zalo.me", "old"), local_storage_value("cũ")),
        ])

    def test_collect_merges_and_keeps_newest(self) -> None:
        result = collect(FsIndex(self.base))
        values = {(r.origin, r.key): r.value for r in result.records}
        self.assertEqual(values[("https://zalo.me", "access_token")], "token-moi")
        self.assertEqual(values[("https://zalo.me", "draft")], '{"text":"xin chào"}')
        self.assertEqual(values[("https://zalo.me", "old")], "cũ")
        self.assertEqual(result.counts()["token"], 1)
        self.assertEqual(result.counts()["json"], 1)
        self.assertEqual(result.counts()["url"], 1)
        self.assertEqual(result.records[0].category, "token")
        self.assertTrue(result.dirs)

    def test_discover_lists_files(self) -> None:
        files = discover(FsIndex(self.base))
        self.assertEqual(len(files), 2)
        self.assertTrue(all(item.kind == "local_storage" for item in files))

    def test_corrupt_file_is_skipped(self) -> None:
        bad = self.storage / "000007.ldb"
        bad.write_bytes(b"not a table")
        files = discover(FsIndex(self.base))
        records = read_file(next(item for item in files if item.path == bad))
        self.assertEqual(records, [])

    def test_decode_blob_extracts_utf16_text(self) -> None:
        raw = "xin chào".encode("utf-16-le") + b"\x00\x01\x02"
        self.assertIn("xin chào", decode_blob(raw))

    def test_empty_index_reports_note(self) -> None:
        empty = self.base / "empty"
        empty.mkdir()
        result = collect(FsIndex(empty))
        self.assertEqual(result.records, [])
        self.assertTrue(result.notes)

class AppKvTest(unittest.TestCase):
    """Kho KV riêng của Zalo iOS: nhận qua tệp CURRENT, không phải lưu trữ web."""

    def setUp(self) -> None:
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.base = Path(tmp.name)
        self.app = self.base / "private/var/mobile/Containers/Data/Application/ABC-DEF-0001"
        self.kv = self.app / "Documents/KVChat/ChatSeen/129481103"
        self.kv.mkdir(parents=True)
        (self.kv / "CURRENT").write_text("MANIFEST-000002\n", encoding="utf-8")
        build_log(self.kv / "000003.log", [
            (3, [(b"Settings.129481103_s_cleanSession", b"bplist00 {\"cleanTs\":1709653259499}")]),
            (4, [(b"0_140149070_129481103", b"\x08\x01\x12\x03abc")]),
        ])

    def test_current_marker_marks_app_kv(self) -> None:
        files = discover(FsIndex(self.base), self.base)
        self.assertEqual([item.kind for item in files], ["app_kv"])
        record = read_file(files[0])[0]
        self.assertEqual(record.key, "Settings.129481103_s_cleanSession")
        self.assertIn("cleanTs", record.value)

    def test_collect_notes_app_kv_is_supplementary(self) -> None:
        result = collect(FsIndex(self.base), self.base)
        self.assertEqual(len(result.records), 2)
        self.assertTrue(any("Kho KV của ứng dụng" in note for note in result.notes))


class TombstoneTest(unittest.TestCase):
    """Bản ghi xoá trong .log phải thắng giá trị cũ cùng khoá, nhưng không được xoá giá trị ghi sau đó."""

    def setUp(self) -> None:
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.base = Path(tmp.name)
        self.kv = self.base / "com.zing.zalo/app_webview/Default/Local Storage/leveldb"
        self.kv.mkdir(parents=True)
        (self.kv / "CURRENT").write_text("MANIFEST-000002\n", encoding="utf-8")

    def _state(self) -> tuple[bool, str]:
        record = collect(FsIndex(self.base), self.base).records[0]
        return record.deleted, record.value

    def test_delete_after_put_wins(self) -> None:
        key = local_storage_key("https://zalo.me", "draft")
        build_log(self.kv / "000003.log", [(10, [(key, local_storage_value("xin chao"))])])
        build_log(self.kv / "000004.log", [(12, [(key, None)])])
        self.assertEqual(self._state(), (True, ""))

    def test_put_after_delete_restores_value(self) -> None:
        key = local_storage_key("https://zalo.me", "draft")
        build_log(self.kv / "000003.log", [(10, [(key, None)])])
        build_log(self.kv / "000004.log", [(12, [(key, local_storage_value("viet lai"))])])
        self.assertEqual(self._state(), (False, "viet lai"))


class DecodeBlobTest(unittest.TestCase):
    def test_ascii_inside_binary_is_not_mojibake(self) -> None:
        # Protobuf của Zalo: chuỗi ASCII nằm xen giữa các trường nhị phân.
        raw = b"\x0a\x08bplist00\x12\x14{\"seen_time\":1709653259499}\x18\x80\x01\x32\x02\xff\xfe"
        text = decode_blob(raw)
        self.assertIn("seen_time", text)
        self.assertNotIn("\u7041", text)

    def test_utf16_value_still_decodes(self) -> None:
        self.assertIn("xin chào", decode_blob("xin chào".encode("utf-16-le")))

if __name__ == "__main__":
    unittest.main()
