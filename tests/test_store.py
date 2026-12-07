import sqlite3
import tempfile
import unittest
from pathlib import Path

import pandas as pd

from zalo_analyzer.core.models import Account, AttachmentSource, Message, ParseResult
from zalo_analyzer.core.recovery.coverage import RecoveryCoverage
from zalo_analyzer.core.recovery.recover import RecoveryStats
from zalo_analyzer.core.services.dataframe import build_dataframe
from zalo_analyzer.core.store.case_store import CaseStore, Query, attachments_from_meta, update_meta, write_case

TS = 1_700_000_000_000


def sample_result(n=60) -> ParseResult:
    msgs = []
    for i in range(n):
        msgs.append(Message(
            sender_id=1 + i % 3, conversation_id=100 + i % 4, receiver_id=1, timestamp_ms=None if i == 7 else TS + i * 60_000,
            content=f"Xin chào số {i}" if i % 2 else f"Tạm biệt ĐỖ số {i}", local_path="/a/b.jpg" if i == 3 else "",
            status="Đã bị xóa" if i in (5, 9) else ("Đã bị sửa/thu hồi" if i == 11 else ""),
            note="giải thích" if i in (5, 9, 11) else "", binnet_detail="a=1" if i == 2 else "",
            binnet_raw=b"\x00\x00\x00\x01\x00\x00\x00\x00" if i == 2 else None,
            origin="WAL khung #3" if i in (5, 9, 11) else "", source_file="x/y.db"))
    return ParseResult("android", Path("/img"), [Account(1, "Chủ máy")],
                       {1: "Chủ máy", 2: "Nguyễn Văn Á", 3: "Bạn C", 100: "Nhóm A", 101: "Nhóm B"}, msgs, 4,
                       [AttachmentSource("Pictures/Zalo", archive=Path("/i.zip"), archive_prefix="a/b")],
                       phones={2: "0912 345 678"})


def result_with_web_storage() -> ParseResult:
    """Kết quả mẫu kèm hai mục LevelDB: một token còn hiệu lực, một bản ghi đã bị xoá."""
    result = sample_result(2)
    result.web_storage = [
        {"kind": "local_storage", "origin": "https://zalo.me", "key": "access_token", "value": "tok-abc",
         "category": "token", "seq": 9, "deleted": False, "source": "/x/Local Storage/leveldb/000003.log"},
        {"kind": "app_kv", "origin": "", "key": "0_140149070_129481103", "value": "", "category": "empty",
         "seq": 4, "deleted": True, "source": "/x/Documents/KVChat/ChatSeen/000003.log"},
    ]
    result.web_storage_summary = {
        "counts": {"total": 2, "token": 1, "json": 0, "text": 0, "url": 0, "empty": 1, "binary": 0, "deleted": 1},
        "kinds": {"local_storage": 1, "app_kv": 1}, "dirs": ["/x/Local Storage/leveldb"],
        "notes": ["Kho KV của ứng dụng không phải bảng tin nhắn."],
    }
    return result


class WebStorageStoreTests(unittest.TestCase):
    """Bảng `web_storage` của case DB cùng truy vấn qua CaseRepository."""

    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        self.path = self.root / "web.zalocase.sqlite"
        self.meta = write_case(self.path, result_with_web_storage())

    def test_meta_counts_and_rows(self) -> None:
        self.assertEqual(self.meta["web_storage_total"], 2)
        self.assertEqual(self.meta["web_storage"]["counts"]["token"], 1)
        store = CaseStore(self.path)
        try:
            rows = store.con.execute(
                "SELECT kind, origin, key, category, seq, deleted, source FROM web_storage ORDER BY id").fetchall()
        finally:
            store.close()
        self.assertEqual(rows[0][:4], ("local_storage", "https://zalo.me", "access_token", "token"))
        self.assertEqual(rows[0][5], 0)
        self.assertEqual(rows[1][5], 1)                       # cờ đã xoá được giữ nguyên
        self.assertEqual(rows[1][3], "empty")

    def test_repository_filters(self) -> None:
        from zalo_analyzer.qt.infrastructure.case_repository import CaseRepository

        repo = CaseRepository(self.root)
        page = repo.web_storage_page(self.path, 0, 50)
        self.assertEqual((page.total, len(page.rows)), (2, 2))
        self.assertEqual(page.rows[0][2], "access_token")     # token xếp trước
        self.assertEqual(repo.web_storage_page(self.path, 0, 50, flag="deleted").total, 1)
        self.assertEqual(repo.web_storage_page(self.path, 0, 50, flag="token").total, 1)
        self.assertEqual(repo.web_storage_page(self.path, 0, 50, kind="app_kv").total, 1)
        found = repo.web_storage_page(self.path, 0, 50, text="access_token")
        self.assertEqual((found.total, found.rows[0][1]), (1, "https://zalo.me"))

    def test_old_case_without_table_returns_empty_page(self) -> None:
        from zalo_analyzer.qt.infrastructure.case_repository import CaseRepository

        con = sqlite3.connect(str(self.path))
        con.execute("DROP TABLE web_storage")
        con.commit()
        con.close()
        page = CaseRepository(self.root).web_storage_page(self.path, 0, 10)
        self.assertEqual((page.total, page.rows), (0, []))

class CaseStoreTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.path = Path(self.tmp.name) / "c.sqlite"
        self.result = sample_result()
        self.meta = write_case(self.path, self.result)
        self.store = CaseStore(self.path)

    def tearDown(self):
        self.store.close()
        self.tmp.cleanup()

    def test_meta_and_visible_columns(self):
        m = self.store.meta()
        self.assertEqual((m["message_count"], m["recovered_total"], m["recovered_deleted"], m["recovered_edited"],
                          m["recovered_changed"]), (60, 3, 2, 1, 0))
        # Bộ nhãn cũ ("Đã gửi"/"Đã xem") đã bỏ hẳn khỏi hồ sơ mới.
        self.assertNotIn("recovered_sent", m)
        self.assertNotIn("recovered_seen", m)
        self.assertEqual(m["accounts"], [{"id": 1, "name": "Chủ máy"}])
        self.assertIn("status", m["visible"])
        self.assertNotIn("metadata", m["visible"])           # cột rỗng bị ẩn
        self.assertEqual(sum(r[2] for r in m["summary"]), 60)
        att = attachments_from_meta(m)[0]
        self.assertEqual((att.archive, att.archive_prefix), (Path("/i.zip"), "a/b"))

    def test_recovery_manifest_is_persisted(self):
        cov = RecoveryCoverage()
        cov.scanned('a.db')
        cov.add(RecoveryStats(db_pages_scanned=12, wal_frames=3, deleted=2, modified=1), 'a.db')
        with tempfile.TemporaryDirectory() as d:
            path = Path(d) / 'r.sqlite'
            result = sample_result(5)
            result.recovery = cov.to_meta()
            write_case(path, result)
            store = CaseStore(path)
            try:
                back = RecoveryCoverage.from_meta(store.meta().get('recovery'))
            finally:
                store.close()
        self.assertEqual((back.databases, back.db_pages_scanned, back.wal_frames, back.recovered),
                         (1, 12, 3, 3))
        self.assertIn('2 bản ghi đã xóa', back.summary_line())

    def test_contacts_are_persisted(self):
        rows = self.store.contacts(7)
        ids = [r[0] for r in rows]
        self.assertNotIn("1", ids)                            # chủ máy không phải liên hệ
        self.assertEqual(set(ids), {"2", "3", "100", "101", "102", "103"})
        by_id = {r[0]: r for r in rows}
        self.assertEqual(by_id["2"][1], "Nguyễn Văn Á")
        self.assertEqual(by_id["2"][2], "0912 345 678")                       # số điện thoại từ danh bạ máy
        self.assertEqual((by_id["2"][3], by_id["2"][6]), ("0", "Danh bạ"))   # có tên nhưng chưa chat 1-1
        self.assertEqual(by_id["102"][2], "")                                 # chỉ biết qua tin nhắn: chưa có số
        self.assertEqual((by_id["102"][3], by_id["102"][6]), ("15", "Tin nhắn"))  # chỉ biết qua tin nhắn
        self.assertEqual([r[3] for r in rows], sorted((r[3] for r in rows), key=int, reverse=True))
        self.assertEqual(self.store.contact_count(), len(rows))
        self.assertEqual(self.store.contacts(7, text="nguyễn")[0][0], "2")   # không phân biệt hoa/thường
        self.assertEqual(self.store.contacts(7, text="bạn c")[0][1], "Bạn C")
        self.assertEqual(self.store.contacts(7, text="0912")[0][0], "2")      # tìm được theo số điện thoại
        self.assertEqual(self.store.contacts(7, text="không có ai"), [])

    def test_group_is_not_listed_as_a_contact(self):
        result = sample_result(4)
        result.group_ids.add(100)
        path = Path(self.tmp.name) / "g.sqlite"
        meta = write_case(path, result)
        store = CaseStore(path)
        try:
            self.assertNotIn("100", [r[0] for r in store.contacts(7)])
            self.assertEqual(meta["contacts_total"], len(store.contacts(7)))
        finally:
            store.close()

    def test_page_matches_dataframe_builder(self):
        """case DB phải cho kết quả giống hệt build_dataframe (so sánh toàn bộ)."""
        for tz in (0, 7, 5.5):
            expected = build_dataframe(self.result, tz)
            got = self.store.to_dataframe(tz)
            pd.testing.assert_frame_equal(got.astype(str), expected.astype(str), check_dtype=False)

    def test_paging_and_count(self):
        q = Query()
        self.assertEqual(self.store.count(q, 7), 60)
        p1 = self.store.page(q, 0, 25, 7)
        p3 = self.store.page(q, 50, 25, 7)
        self.assertEqual((len(p1), len(p3)), (25, 10))
        self.assertEqual(p1[0][0], 1)
        times = [r[1][1] for r in p1 if r[1][1]]
        self.assertEqual(times, sorted(times))                # mặc định theo thời gian
        self.assertEqual(self.store.page(q, 0, 100, 7)[-1][1][1], "")   # tin không có thời gian xếp cuối

    def test_timezone_is_a_display_only_change(self):
        a = self.store.page(Query(), 0, 1, 0)[0][1][1]
        b = self.store.page(Query(), 0, 1, 7)[0][1][1]
        self.assertEqual((a, b), ("2023-11-14 22:13:20", "2023-11-15 05:13:20"))

    def test_search_is_case_insensitive_including_vietnamese(self):
        def count(**kw):
            return self.store.count(Query(**kw), 7)
        self.assertEqual(count(text="đỗ", column="content"), 30)      # 'ĐỖ' viết hoa trong dữ liệu
        self.assertEqual(count(text="nguyễn văn á", column="sender_name"), 20)
        self.assertEqual(count(text="XIN CHÀO"), 30)                   # mọi cột
        self.assertEqual(count(text="nhóm a"), 15)                    # tìm trong tên hội thoại
        self.assertEqual(count(text="2023-11-15 05:13"), 1)            # tìm theo thời gian đang hiển thị (UTC+7)
        self.assertEqual(count(text="2023-11-14 22:13", column="time"), 0)
        self.assertEqual(count(text="x", column="content", status="*"), 3)
        self.assertEqual(count(status="*"), 3)
        self.assertEqual(count(status="Đã bị xóa"), 2)
        self.assertEqual(count(status="Đã bị sửa/thu hồi"), 1)
        self.assertEqual(count(status="Đã xem"), 0)

    def test_exact_jump_and_sort(self):
        self.assertEqual(self.store.count(Query(text="101", column="conversation_id", exact=True), 7), 15)
        rows = self.store.page(Query(sort_key="content", ascending=False), 0, 3, 7)
        contents = [r[1][4] for r in rows]                         # cột Nội dung là cột thứ 4 trong dữ liệu hiển thị
        self.assertEqual(contents, sorted(contents, key=str.lower, reverse=True))
        asc = self.store.page(Query(sort_key="time", ascending=False), 0, 1, 7)
        self.assertNotEqual(asc[0][1][1], "")                       # NULL vẫn xếp cuối khi sắp xếp giảm dần

    def test_row_detail_and_rows(self):
        row = self.store.row(6, 7)
        self.assertEqual(row["STT"], "6")
        self.assertEqual(row["Trạng thái"], "Đã bị xóa")
        self.assertEqual(row["Giải thích phục hồi"], "giải thích")
        self.assertIn("Cấu trúc TLV", self.store.row(3, 7)["BinNet gốc (cấu trúc và hex)"])   # id 3 = i 2
        self.assertNotIn("BinNet gốc (cấu trúc và hex)", self.store.row(4, 7))
        self.assertTrue(row["Thời gian (UTC+7)"])
        self.assertEqual([r["STT"] for r in self.store.rows([3, 1, 2], 7)], ["1", "2", "3"])
        self.assertEqual(self.store.row(9999, 7), {})

    def test_update_meta_and_readonly(self):
        update_meta(self.path, {"sha256": "abc"})
        fresh = CaseStore(self.path)
        self.assertEqual(fresh.meta()["sha256"], "abc")
        with self.assertRaises(sqlite3.OperationalError):
            fresh.con.execute("DELETE FROM messages")
        fresh.close()

    def test_rejects_non_case_file_and_bad_columns(self):
        other = Path(self.tmp.name) / "other.sqlite"
        sqlite3.connect(other).close()
        leaked = CaseStore(other)
        with self.assertRaises(ValueError):
            leaked.meta()
        leaked.close()          # Windows: không đóng thì TemporaryDirectory không xóa được file
        with self.assertRaises(ValueError):
            self.store.count(Query(text="x", column="id; DROP TABLE messages"), 0)   # chống SQL injection

    def test_summary_matches_sql_and_messages_are_released(self):
        """Tổng hợp tính trong lúc ghi phải khớp SQL; free_messages=True phải giải phóng danh sách tin nhắn."""
        path = Path(self.tmp.name) / "s.sqlite"
        result = sample_result()
        meta = write_case(path, result, free_messages=True)
        self.assertEqual(result.messages, [])                      # đã bỏ tham chiếu -> trả RAM
        con = sqlite3.connect(path)
        rows = con.execute("SELECT conversation_id, COUNT(*), MIN(ts), MAX(ts) FROM messages "
                           "GROUP BY conversation_id").fetchall()
        first_last = con.execute("SELECT MIN(ts), MAX(ts) FROM messages").fetchone()
        con.close()
        got = {r[0]: (r[2], r[3], r[4]) for r in meta["summary"]}
        # cột conversation_id là TEXT nên SQL trả chuỗi; meta trả số nguyên (như khi mở lại case đã lưu)
        self.assertEqual(got, {int(r[0]): (r[1], r[2], r[3]) for r in rows})
        self.assertEqual((meta["first_ts"], meta["last_ts"]), first_last)
        self.assertEqual(meta["message_count"], 60)

    def test_empty_result(self):
        path = Path(self.tmp.name) / "e.sqlite"
        write_case(path, ParseResult("ios", Path("/x")))
        s = CaseStore(path)
        self.assertEqual((s.count(Query(), 0), s.page(Query(), 0, 10, 0)), (0, []))
        self.assertEqual(len(s.to_dataframe(0)), 0)
        s.close()


class ContactProfileTests(unittest.TestCase):
    """Hồ sơ 360°: đếm đúng tin/cuộc gọi, không lặp bản ghi cuộc gọi, lọc được theo loại và ngày."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.path = Path(self.tmp.name) / "profile.sqlite"
        msgs = [
            Message(sender_id=1, conversation_id=2, receiver_id=2, timestamp_ms=TS + 1_000,
                    content="xin chào", local_path="/a/b.jpg", account_id=1),
            Message(sender_id=2, conversation_id=2, receiver_id=1, timestamp_ms=TS + 2_000,
                    content="trả lời", account_id=1),
            Message(sender_id=1, conversation_id=2, receiver_id=2, timestamp_ms=TS + 3_000,
                    content="", binnet_detail="[recommened.calltime] calltype=0; duration=90",
                    account_id=1),
        ]
        result = ParseResult("android", Path("/img"), [Account(1, "Chủ máy")],
                             {2: "Bạn A", 3: "Chỉ trong danh bạ"}, msgs, 1,
                             phones={2: "0912 345 678", 3: "0999 000 111"})
        write_case(self.path, result)
        self.store = CaseStore(self.path)

    def tearDown(self):
        self.store.close()
        self.tmp.cleanup()

    def test_profile_counts_and_first_last(self):
        p = self.store.contact_profile("2", 7)
        self.assertIsNotNone(p)
        self.assertEqual((p["name"], p["phone"]), ("Bạn A", "0912 345 678"))
        self.assertEqual((p["messages"], p["sent"], p["received"]), (2, 1, 1))
        self.assertEqual((p["attachments"], p["calls"], p["calls_out"], p["calls_missed"]), (1, 1, 1, 0))
        self.assertEqual((p["first_ts"], p["last_ts"]), (TS + 1_000, TS + 3_000))
        self.assertIsNone(self.store.contact_profile("không có", 7))

    def test_address_book_contact_without_messages_degrades_gracefully(self):
        p = self.store.contact_profile("3", 7)
        self.assertIsNotNone(p)
        self.assertEqual((p["name"], p["phone"]), ("Chỉ trong danh bạ", "0999 000 111"))
        self.assertEqual((p["messages"], p["calls"], p["attachments"]), (0, 0, 0))
        self.assertEqual((p["first_ts"], p["last_ts"], p["first"], p["last"]), (None, None, "", ""))
        self.assertEqual(self.store.contact_timeline("3", 7, limit=None), [])

    def test_timeline_merges_messages_and_calls_once(self):
        events = self.store.contact_timeline("2", 7, limit=None)
        self.assertEqual(len(events), 3)
        self.assertEqual([e["kind"] for e in events].count("call"), 1)
        self.assertEqual([e["kind"] for e in events].count("message"), 2)
        self.assertEqual(events[0]["kind"], "call")                  # mới nhất trước
        self.assertEqual(events[0]["title"], "Thoại • Đã kết nối")
        self.assertEqual(len(self.store.contact_timeline("2", 7, "message", limit=None)), 2)
        self.assertEqual(len(self.store.contact_timeline("2", 7, "attachment", limit=None)), 1)
        self.assertEqual(len(self.store.contact_timeline("2", 7, "call", limit=None)), 1)
        with self.assertRaises(ValueError):
            self.store.contact_timeline("2", 7, "không hợp lệ")

    def test_timeline_date_filter_and_limit(self):
        events = self.store.contact_timeline("2", 7, from_ts=TS + 1_500, to_ts=TS + 2_500, limit=None)
        self.assertEqual([e["title"] for e in events], ["trả lời"])
        self.assertEqual(len(self.store.contact_timeline("2", 7, limit=1)), 1)
        self.assertEqual(self.store.contact_timeline("2", 7, limit=1)[0]["kind"], "call")

    def test_old_case_without_calls_table_falls_back_to_binnet(self):
        self.store.close()
        con = sqlite3.connect(self.path)
        con.execute("DROP TABLE calls")
        con.commit()
        con.close()
        self.store = CaseStore(self.path)
        p = self.store.contact_profile("2", 7)
        self.assertEqual(p["calls"], 1)
        events = self.store.contact_timeline("2", 7, limit=None)
        self.assertEqual([e["kind"] for e in events].count("call"), 1)


if __name__ == "__main__":
    unittest.main()
