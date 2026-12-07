"""Bộ lọc và từ vựng trạng thái phải khớp đúng dữ liệu CaseStore lưu.

Hồ sơ cũ (schema <= 3) còn nhãn "Đã gửi"/"Đã xem" - hai nhãn này từng được suy ra từ TÊN CỘT nên không
kiểm chứng được: khi đọc phải quy về "Đổi thuộc tính", và bộ lọc "Đổi thuộc tính" phải tìm được chúng.
"""
import sqlite3
import tempfile
import unittest
from pathlib import Path

from tests.test_store import sample_result
from zalo_analyzer.core.recovery.labels import (
    CHANGED,
    LABELS,
    STATUS_ATTR,
    STATUS_DELETED,
    STATUS_EDITED,
    STATUSES,
    matches,
    normalize,
    status_of,
)
from zalo_analyzer.core.store.case_store import CaseStore, Query, write_case
from zalo_analyzer.qt.presentation.pages.recovery import STATUS_FILTERS
from zalo_analyzer.qt.presentation.status_filters import (
    DIRECTION_RECEIVED,
    DIRECTION_SENT,
    STATUS_CHOICES,
    split_filter,
)


class StatusVocabularyTests(unittest.TestCase):
    """Từ vựng đóng: mỗi trạng thái có khoá/nhãn riêng, thêm trạng thái mới không phải sửa bộ lọc."""

    def test_registry_is_unique(self) -> None:
        self.assertEqual(len({s.key for s in STATUSES}), len(STATUSES))
        self.assertEqual(len({s.label for s in STATUSES}), len(STATUSES))
        self.assertEqual(LABELS, tuple(s.label for s in STATUSES))

    def test_legacy_labels_map_to_changed(self) -> None:
        self.assertEqual(normalize("Đã gửi"), STATUS_ATTR)
        self.assertEqual(normalize("Đã xem"), STATUS_ATTR)
        self.assertEqual(normalize(STATUS_DELETED), STATUS_DELETED)
        self.assertIs(status_of("Đã xem"), CHANGED)
        self.assertIsNone(status_of("Nhãn lạ"))

    def test_matches_include_legacy_labels(self) -> None:
        self.assertIn("Đã gửi", matches(STATUS_ATTR))
        self.assertIn("Đã xem", matches(STATUS_ATTR))
        self.assertEqual(matches(STATUS_DELETED), (STATUS_DELETED,))


class StatusFilterTests(unittest.TestCase):
    def test_every_status_has_exactly_one_choice(self) -> None:
        values = [value for _label, value in STATUS_CHOICES if value in set(LABELS)]
        self.assertEqual(sorted(values), sorted(LABELS))

    def test_sent_and_seen_are_replaced_by_direction(self) -> None:
        values = [value for _label, value in STATUS_CHOICES]
        self.assertNotIn("Đã gửi", values)
        self.assertNotIn("Đã xem", values)
        self.assertEqual(values.count(DIRECTION_SENT), 1)
        self.assertEqual(values.count(DIRECTION_RECEIVED), 1)

    def test_split_filter_separates_direction(self) -> None:
        self.assertEqual(split_filter(None), (None, None))
        self.assertEqual(split_filter(""), (None, None))
        self.assertEqual(split_filter(DIRECTION_SENT), (None, "Gửi"))
        self.assertEqual(split_filter(DIRECTION_RECEIVED), (None, "Nhận"))
        self.assertEqual(split_filter(STATUS_DELETED), (STATUS_DELETED, None))
        self.assertEqual(split_filter("*"), ("*", None))

    def test_no_dead_short_labels_remain(self) -> None:
        labels = {label for label, _value in STATUS_CHOICES}
        self.assertIn(STATUS_DELETED, labels)
        self.assertIn(STATUS_EDITED, labels)
        self.assertNotIn("Đã xóa", labels)
        self.assertNotIn("Đã sửa", labels)

    def test_recovery_page_uses_stored_labels(self) -> None:
        values = {value for _label, value in STATUS_FILTERS if value not in (None, "*")}
        self.assertEqual(values, set(LABELS))

    def test_store_filters_return_rows_for_each_choice(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "c.sqlite"
            result = sample_result(30)
            for message in result.messages:      # chủ máy = id 1 để có chiều Gửi/Nhận
                message.account_id = 1
            write_case(path, result)
            # Một dòng mang nhãn cũ như hồ sơ schema <= 3.
            con = sqlite3.connect(path)
            con.execute("UPDATE messages SET status = ? WHERE id = ?", ("Đã gửi", 5))
            con.commit()
            con.close()
            store = CaseStore(path)
            try:
                self.assertGreater(store.count(Query(status=STATUS_DELETED), 0), 0)
                self.assertGreater(store.count(Query(status=STATUS_EDITED), 0), 0)
                # Dòng "Đã gửi" cũ phải nằm trong nhóm "Đổi thuộc tính".
                self.assertEqual(store.count(Query(status=STATUS_ATTR), 0), 1)
                self.assertGreater(store.count(Query(status="*"), 0), 0)
                page = store.page(Query(status=STATUS_ATTR), 0, 10, 0)
                self.assertEqual(len(page), 1)
                keys = store.visible_keys()
                self.assertEqual(dict(zip(keys, page[0][1][1:], strict=False))["status"], STATUS_ATTR)
                # 30 tin của chủ máy (id 1) xen kẽ: 10 gửi, 20 nhận.
                sent = store.count(Query(direction="Gửi"), 0)
                received = store.count(Query(direction="Nhận"), 0)
                self.assertEqual((sent, received), (10, 20))
                self.assertEqual(sent + received, store.count(Query(), 0))
            finally:
                store.close()


if __name__ == "__main__":
    unittest.main()
