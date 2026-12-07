"""Tương thích phiên bản tệp hồ sơ (store_schema).

Hồ sơ tạo bởi bản cũ phải đọc được kèm cảnh báo; hồ sơ tạo bởi bản mới hơn
phải bị từ chối thay vì đọc ra dữ liệu sai (cột/bảng khác nhau).
"""
import json
import sqlite3
import tempfile
import unittest
from pathlib import Path

from zalo_analyzer.core.evidence.manifest import CASE_SCHEMA_VERSION
from zalo_analyzer.core.models import Account, Message, ParseResult
from zalo_analyzer.core.store.case_store import (
    CaseSchemaError,
    CaseStore,
    add_sample_images,
    check_case_schema,
    write_case,
)
from zalo_analyzer.qt.infrastructure.case_repository import CaseRepository

TS = 1_700_000_000_000


def sample_result(count: int = 5) -> ParseResult:
    msgs = [Message(sender_id=1, conversation_id=100, receiver_id=2,
                    timestamp_ms=TS + i * 60_000, content=f"tin {i}")
            for i in range(count)]
    return ParseResult("android", Path("/img"), [Account(1, "Chủ máy")],
                       {1: "Chủ máy", 2: "Bạn A", 100: "Nhóm A"}, msgs, 1)


def set_store_schema(path: Path, value) -> None:
    """Ghi đè store_schema như thể tệp do một bản khác tạo ra."""
    con = sqlite3.connect(str(path))
    try:
        if value is None:
            con.execute("DELETE FROM meta WHERE key = 'store_schema'")
        else:
            con.execute("INSERT OR REPLACE INTO meta VALUES ('store_schema', ?)",
                        (json.dumps(value),))
        con.commit()
    finally:
        con.close()


class CaseSchemaTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self.path = self.root / "v1.zalocase.sqlite"
        self.meta = write_case(self.path, sample_result())

    def tearDown(self):
        self.tmp.cleanup()

    def test_new_case_records_current_version(self):
        self.assertEqual(self.meta["store_schema"], CASE_SCHEMA_VERSION)
        store = CaseStore(self.path)
        try:
            self.assertEqual(store.schema.state, "ok")
            self.assertFalse(store.schema.blocking)
            self.assertFalse(store.schema.needs_upgrade)
            self.assertEqual(store.schema.summary, "")
        finally:
            store.close()
        self.assertEqual(check_case_schema(self.path).state, "ok")

    def test_older_case_is_readable_with_warning(self):
        set_store_schema(self.path, CASE_SCHEMA_VERSION - 1)
        store = CaseStore(self.path)
        try:
            self.assertEqual(store.schema.state, "older")
            self.assertFalse(store.schema.blocking)
            self.assertTrue(store.schema.needs_upgrade)
            self.assertIn("bản Zalo Analyzer cũ hơn", store.schema.message)
            self.assertIn(f"{CASE_SCHEMA_VERSION - 1}/{CASE_SCHEMA_VERSION}",
                          store.schema.summary)
            self.assertEqual(store.meta()["message_count"], 5)  # vẫn đọc được
        finally:
            store.close()

    def test_case_without_version_is_readable_with_warning(self):
        set_store_schema(self.path, None)
        check = check_case_schema(self.path)
        self.assertEqual(check.state, "missing")
        self.assertIsNone(check.found)
        self.assertFalse(check.blocking)
        self.assertIn("không ghi phiên bản", check.summary.lower())

    def test_newer_case_is_refused(self):
        set_store_schema(self.path, CASE_SCHEMA_VERSION + 1)
        check = check_case_schema(self.path)
        self.assertTrue(check.blocking)
        self.assertEqual(check.state, "newer")
        with self.assertRaises(CaseSchemaError) as ctx:
            CaseStore(self.path)
        self.assertEqual(ctx.exception.check.state, "newer")
        self.assertIn("Cập nhật ứng dụng", str(ctx.exception))

    def test_repository_refuses_newer_case(self):
        set_store_schema(self.path, CASE_SCHEMA_VERSION + 1)
        repo = CaseRepository(self.root)
        with self.assertRaises(CaseSchemaError):
            repo.open_case(self.path)
        with self.assertRaises(CaseSchemaError):
            repo.register_case(self.path)

    def test_list_cases_still_shows_newer_case(self):
        newer = self.root / "v2.zalocase.sqlite"
        write_case(newer, sample_result())
        set_store_schema(newer, CASE_SCHEMA_VERSION + 1)
        repo = CaseRepository(self.root)
        cases = {c.case_path.name: c for c in repo.list_cases()}
        self.assertEqual(set(cases), {self.path.name, newer.name})
        self.assertEqual(cases[self.path.name].schema_state, "ok")
        self.assertEqual(cases[self.path.name].schema_warning, "")
        self.assertEqual(cases[newer.name].schema_state, "newer")
        self.assertIn("bản mới hơn", cases[newer.name].schema_warning)
        self.assertEqual(cases[newer.name].messages, 0)

    def test_older_case_warning_reaches_summary(self):
        set_store_schema(self.path, CASE_SCHEMA_VERSION - 1)
        summary = CaseRepository(self.root).open_case(self.path)
        self.assertIsNotNone(summary)
        self.assertTrue(summary.schema_warning)
        self.assertIn("Tương thích tệp", dict(summary.info_rows))

    def test_writing_images_migrates_legacy_status_labels(self):
        # Hồ sơ schema 3 có thể còn nhãn suy đoán "Đã gửi"/"Đã xem": khi mở để ghi phải quy về nhãn mới.
        con = sqlite3.connect(str(self.path))
        con.execute("UPDATE messages SET status = ? WHERE id = 1", ("Đã gửi",))
        con.execute("UPDATE messages SET status = ? WHERE id = 2", ("Đã xem",))
        con.commit()
        con.close()
        set_store_schema(self.path, 3)
        image = self.root / "mau.png"
        image.write_bytes(b"\x89PNG\r\n\x1a\n" + b"0" * 32)
        add_sample_images(self.path, [image], added_at="2024-01-01T00:00:00+00:00")
        store = CaseStore(self.path)
        try:
            statuses = [r[0] for r in store.con.execute("SELECT status FROM messages ORDER BY id")]
            self.assertEqual(statuses, ["Đổi thuộc tính", "Đổi thuộc tính", "", "", ""])
            meta = store.meta()
            self.assertEqual(meta["recovered_changed"], 2)
            self.assertNotIn("recovered_sent", meta)
        finally:
            store.close()

    def test_writing_images_upgrades_older_case(self):
        set_store_schema(self.path, CASE_SCHEMA_VERSION - 1)
        image = self.root / "mau.png"
        image.write_bytes(b"\x89PNG\r\n\x1a\n" + b"0" * 32)  # đủ để lưu, không cần ảnh thật
        add_sample_images(self.path, [image], added_at="2024-01-01T00:00:00+00:00")
        store = CaseStore(self.path)
        try:
            self.assertEqual(store.schema.state, "ok")
            self.assertEqual(store.meta()["store_schema"], CASE_SCHEMA_VERSION)
            self.assertEqual(len(store.meta()["sample_images"]), 1)
        finally:
            store.close()

    def test_writing_images_adds_web_storage_table(self):
        # Hồ sơ schema 4 chưa có bảng kho LevelDB: mở để ghi phải tạo bảng, không đụng dữ liệu cũ.
        con = sqlite3.connect(str(self.path))
        con.execute("DROP TABLE IF EXISTS web_storage")
        con.commit()
        con.close()
        set_store_schema(self.path, 4)
        image = self.root / "mau.png"
        image.write_bytes(b"\x89PNG\r\n\x1a\n" + b"0" * 32)
        add_sample_images(self.path, [image], added_at="2024-01-01T00:00:00+00:00")
        store = CaseStore(self.path)
        try:
            tables = {row[0] for row in store.con.execute(
                "SELECT name FROM sqlite_master WHERE type = 'table'")}
            self.assertIn("web_storage", tables)
            self.assertEqual(store.meta()["store_schema"], CASE_SCHEMA_VERSION)
        finally:
            store.close()


if __name__ == "__main__":
    unittest.main()
