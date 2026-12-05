"""Bộ lọc trạng thái phải khớp đúng nhãn mà CaseStore lưu.

Lỗi cũ: giao diện lọc bằng "Đã xóa"/"Đã sửa"/"Đã thu hồi" trong khi DB lưu
"Đã bị xóa"/"Đã bị sửa/thu hồi", nên các bộ lọc này luôn trả về 0 dòng.
"""
import tempfile
import unittest
from pathlib import Path

from tests.test_store import sample_result
from zalo_analyzer.core.recovery.labels import (
    STATUS_ATTR,
    STATUS_DELETED,
    STATUS_EDITED,
    STATUSES,
)
from zalo_analyzer.core.store.case_store import CaseStore, Query, write_case
from zalo_analyzer.qt.presentation.pages.recovery import STATUS_FILTERS
from zalo_analyzer.qt.presentation.status_filters import STATUS_CHOICES


class StatusFilterTests(unittest.TestCase):
    def test_choices_cover_every_stored_status_exactly_once(self) -> None:
        values = [value for _label, value in STATUS_CHOICES if value not in (None, "*")]
        self.assertEqual(sorted(values), sorted(STATUSES))

    def test_no_dead_short_labels_remain(self) -> None:
        labels = {label for label, _value in STATUS_CHOICES}
        self.assertIn(STATUS_DELETED, labels)
        self.assertIn(STATUS_EDITED, labels)
        self.assertNotIn("Đã xóa", labels)
        self.assertNotIn("Đã sửa", labels)

    def test_recovery_page_uses_stored_labels(self) -> None:
        values = {value for _label, value in STATUS_FILTERS if value not in (None, "*")}
        self.assertTrue({STATUS_DELETED, STATUS_EDITED, STATUS_ATTR} <= values)
        self.assertTrue(values <= set(STATUSES))

    def test_store_filters_return_rows_for_each_choice(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "c.sqlite"
            write_case(path, sample_result(30))
            store = CaseStore(path)
            try:
                self.assertGreater(store.count(Query(status=STATUS_DELETED), 0), 0)
                self.assertGreater(store.count(Query(status=STATUS_EDITED), 0), 0)
                self.assertGreater(store.count(Query(status="*"), 0), 0)
            finally:
                store.close()


if __name__ == "__main__":
    unittest.main()
