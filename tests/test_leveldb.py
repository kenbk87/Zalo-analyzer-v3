"""Kiểm thử bộ đọc LevelDB dùng cho lưu trữ web của Zalo trên di động."""
from __future__ import annotations

import tempfile
import unittest
from pathlib import Path

from tests.leveldb_fixture import (
    build_log,
    build_table,
    local_storage_key,
    local_storage_value,
    varint,
)
from zalo_analyzer.core.evidence.leveldb import (
    LevelDbError,
    block_entries,
    classify,
    decode_value,
    iter_records,
    log_records,
    snappy_decompress,
    split_local_storage_key,
    table_items,
)
from zalo_analyzer.core.evidence.leveldb import (
    varint as read_varint,
)


class PrimitiveTests(unittest.TestCase):
    def test_varint_rejects_truncated_data(self) -> None:
        with self.assertRaises(LevelDbError):
            read_varint(b"\x80", 0)

    def test_snappy_literal_and_copy(self) -> None:
        # 9 byte: literal "abc" rồi copy 6 byte từ offset 3
        data = varint(9) + bytes([8]) + b"abc" + bytes([9, 3])
        self.assertEqual(snappy_decompress(data), b"abcabcabc")

    def test_snappy_rejects_wrong_length(self) -> None:
        data = varint(5) + bytes([12]) + b"abc"
        with self.assertRaises(LevelDbError):
            snappy_decompress(data)

    def test_block_entries_reads_restart_table(self) -> None:
        from tests.leveldb_fixture import block

        raw = block([(b"a", b"1"), (b"b", b"2")])[:-5]
        self.assertEqual(list(block_entries(raw)), [(b"a", b"1"), (b"b", b"2")])


class TableTest(unittest.TestCase):
    def setUp(self) -> None:
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.base = Path(tmp.name)

    def test_reads_snappy_compressed_table(self) -> None:
        items = [(b"key1", b"value1"), (b"key2", b"value2"), (b"key3", b"value3")]
        path = build_table(self.base / "000001.ldb", items)
        self.assertEqual(list(table_items(path)), items)

    def test_records_keep_source_and_kind(self) -> None:
        path = build_table(self.base / "000002.ldb", [(b"k", b"v")])
        records = list(iter_records(path))
        self.assertEqual(len(records), 1)
        self.assertEqual(records[0].kind, "table")
        self.assertEqual(records[0].source, str(path))
        self.assertFalse(records[0].deleted)

    def test_rejects_file_without_magic(self) -> None:
        path = self.base / "bad.ldb"
        path.write_bytes(b"x" * 100)
        with self.assertRaises(LevelDbError):
            list(table_items(path))


class LogTest(unittest.TestCase):
    def setUp(self) -> None:
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.base = Path(tmp.name)

    def test_put_and_delete_batches(self) -> None:
        path = build_log(self.base / "000001.log", [
            (10, [(b"a", b"1"), (b"b", b"2")]),
            (12, [(b"a", None)]),
        ])
        self.assertEqual(list(log_records(path)), [(10, b"a", b"1"), (11, b"b", b"2"), (12, b"a", None)])
        records = list(iter_records(path))
        self.assertTrue(records[-1].deleted)
        self.assertEqual(records[-1].seq, 12)

    def test_tolerates_transient_final_record(self) -> None:
        path = build_log(self.base / "000002.log", [(1, [(b"k", b"v")])])
        path.write_bytes(path.read_bytes()[:-1])
        self.assertEqual(len(list(iter_records(path))), 0)


class LocalStorageTest(unittest.TestCase):
    def test_split_key(self) -> None:
        raw = local_storage_key("https://zalo.me", "access_token")
        self.assertEqual(split_local_storage_key(raw), ("https://zalo.me", "access_token"))
        self.assertEqual(split_local_storage_key(b"binary\xff"), ("", "binary\xff"))

    def test_decode_value_utf16_and_utf8(self) -> None:
        self.assertEqual(decode_value(local_storage_value("Xin chào")), "Xin chào")
        self.assertEqual(decode_value(b"\x01plain"), "plain")
        self.assertEqual(decode_value(b"plain"), "plain")
        self.assertEqual(decode_value(None), "")

    def test_classify(self) -> None:
        self.assertEqual(classify("access_token", "abc123ABC123"), "token")
        # Tên khoá na ná token nhưng giá trị là mốc thời gian: không phải thông tin xác thực.
        self.assertEqual(classify("Settings.cleanSession", "bplist00 {...}"), "text")
        self.assertEqual(classify("access_token", "mô tả có khoảng trắng"), "text")
        self.assertEqual(classify("draft", "{\"a\":1}"), "json")
        self.assertEqual(classify("link", "https://zalo.me/x"), "url")
        self.assertEqual(classify("x", ""), "empty")


if __name__ == "__main__":
    unittest.main()
