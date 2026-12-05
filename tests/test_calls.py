import sqlite3
import tempfile
import unittest
from pathlib import Path

from tests.test_core import SAMPLE
from zalo_analyzer.core.models import Account, Message, ParseResult
from zalo_analyzer.core.services.calls import call_type_label, format_duration, outcome_label, parse_call
from zalo_analyzer.core.store.case_store import CaseStore, write_case

TS = 1_700_000_000_000


class CallInfoTests(unittest.TestCase):
    def test_reads_completed_call_fields(self):
        info = parse_call("[recommened.calltime] calltype=0; reason=0; duration=210")
        self.assertEqual((info.kind, info.call_type, info.duration, info.reason),
                         ("call", 0, 210, 0))
        self.assertEqual(call_type_label(info), "Thoại")
        self.assertEqual(outcome_label(info), "Đã kết nối")
        self.assertEqual(format_duration(210), "3:30")

    def test_reads_missed_video_call(self):
        info = parse_call("[recommened.misscall] reason=2; calltype=1; duration=0")
        self.assertEqual((info.kind, info.call_type), ("missed", 1))
        self.assertEqual((call_type_label(info), outcome_label(info), format_duration(0)),
                         ("Video", "Nhỡ", "—"))

    def test_group_call_is_labelled_as_group(self):
        info = parse_call("[recommened.groupcall] calltype=1; duration=60")
        self.assertEqual(call_type_label(info), "Video nhóm")

    def test_falls_back_to_raw_binnet_when_detail_is_missing(self):
        info = parse_call("", SAMPLE)
        self.assertEqual((info.kind, info.call_type, info.duration), ("call", 0, 77))
        self.assertEqual(format_duration(3671), "1:01:11")

    def test_non_call_binnet_is_ignored(self):
        self.assertIsNone(parse_call("[recommened.link] fileExt=doc; fileSize=10"))
        self.assertEqual(format_duration(0), "—")


def call_result() -> ParseResult:
    msgs = [
        Message(sender_id=1, conversation_id=2, receiver_id=2, timestamp_ms=TS, account_id=1,
                binnet_detail="[recommened.calltime] calltype=0; reason=0; duration=210"),
        Message(sender_id=2, conversation_id=2, receiver_id=1, timestamp_ms=TS + 60_000, account_id=1,
                binnet_detail="[recommened.misscall] calltype=1; reason=2; duration=0"),
    ]
    return ParseResult("ios", Path("/img"), [Account(1, "Chủ máy")], {1: "Chủ máy", 2: "Bạn A"}, msgs, 1)


class CallHistoryStoreTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.path = Path(self.tmp.name) / "c.sqlite"
        self.meta = write_case(self.path, call_result())
        self.store = CaseStore(self.path)

    def tearDown(self):
        self.store.close()
        self.tmp.cleanup()

    def test_calls_are_persisted_with_direction_and_labels(self):
        rows = self.store.calls(7)
        self.assertEqual(self.store.call_count(), 2)
        self.assertEqual((self.meta["call_total"], self.meta["call_outgoing"], self.meta["call_missed"]), (2, 1, 1))
        self.assertEqual(len(rows), 2)
        latest, first = rows
        self.assertEqual(latest[2:8], ("Gọi đến", "Bạn A", "2", "Video", "—", "Nhỡ"))
        self.assertEqual(first[2:8], ("Gọi đi", "Bạn A", "2", "Thoại", "3:30", "Đã kết nối"))

    def test_search_matches_type_and_name(self):
        self.assertEqual([r[0] for r in self.store.calls(7, "video")], ["2"])
        self.assertEqual([r[0] for r in self.store.calls(7, "bạn a")], ["2", "1"])
        self.assertEqual([r[0] for r in self.store.calls(7, "Đã kết nối")], ["1"])   # chữ Đ phải khớp
        self.assertEqual(self.store.calls(7, "không có ai"), [])

    def test_case_without_calls_table_still_reads_messages(self):
        """Case DB cũ chưa có bảng calls vẫn phải hiện lịch sử, không bắt người dùng phân tích lại."""
        from zalo_analyzer.core.store.case_store import CaseStore as Store
        path = Path(self.tmp.name) / "old.sqlite"
        write_case(path, call_result())
        con = sqlite3.connect(path)
        con.execute("DROP TABLE calls")
        con.commit()
        con.close()
        old = Store(path)
        try:
            self.assertFalse(old._has_calls())
            self.assertEqual(old.call_count(), 2)
            self.assertEqual([r[2] for r in old.calls(7)], ["Gọi đến", "Gọi đi"])
        finally:
            old.close()


if __name__ == "__main__":
    unittest.main()
