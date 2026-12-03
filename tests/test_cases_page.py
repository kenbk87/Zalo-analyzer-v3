"""Kiểm tra trang Hồ sơ vụ việc cập nhật panel chi tiết khi chọn dòng."""
from __future__ import annotations

import os
import unittest
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

try:  # pragma: no cover - phụ thuộc môi trường
    from PySide6.QtCore import Qt
    from PySide6.QtTest import QSignalSpy, QTest
    from PySide6.QtWidgets import QApplication, QLabel
except ImportError:  # pragma: no cover
    QApplication = None  # type: ignore[assignment]


@unittest.skipUnless(QApplication is not None, "chưa cài PySide6")
class CasesPageSelectionTest(unittest.TestCase):
    """Click một dòng phải đổi ngay nội dung "Chi tiết hồ sơ"."""

    @classmethod
    def setUpClass(cls) -> None:
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self) -> None:
        from zalo_analyzer.qt.domain.entities import CaseSummary
        from zalo_analyzer.qt.presentation.pages.cases import CasesPage

        self.cases = [
            CaseSummary(
                case_path=Path(r"C:\cases\alpha.zalocase.sqlite"),
                name="Alpha", platform="iOS", messages=10, recovered=2),
            CaseSummary(
                case_path=Path(r"C:\cases\beta.zalocase.sqlite"),
                name="Beta", platform="Android", messages=20, recovered=3),
        ]

        class Repo:
            def __init__(self, rows):
                self.rows = rows

            def list_cases(self):
                return list(self.rows)

        class Ctx:
            case_repo = Repo(self.cases)

        self.page = CasesPage(Ctx())
        self.page.resize(900, 600)
        self.page.show()
        self.app.processEvents()

    def tearDown(self) -> None:
        self.page.close()
        self.page.deleteLater()
        self.app.processEvents()

    def test_clicking_row_updates_detail_panel(self) -> None:
        table = self.page.table.table
        index = table.model().index(1, 0)
        rect = table.visualRect(index)
        self.assertTrue(rect.isValid())

        QTest.mouseClick(table.viewport(), Qt.LeftButton, pos=rect.center())
        self.app.processEvents()

        self.assertEqual(
            self.page.detail_panel.case_path,
            str(self.cases[1].case_path))
        texts = [lbl.text() for lbl in
                 self.page.detail_panel.findChildren(QLabel)]
        self.assertIn("Beta", texts)

    def test_single_click_only_previews_and_double_click_opens(self) -> None:
        table = self.page.table.table
        rect = table.visualRect(table.model().index(0, 0))
        opened = QSignalSpy(self.page.case_open_requested)

        QTest.mouseClick(table.viewport(), Qt.LeftButton, pos=rect.center())
        self.app.processEvents()
        self.assertEqual(opened.count(), 0)
        self.assertEqual(
            self.page.detail_panel.case_path,
            str(self.cases[0].case_path))

        QTest.mouseDClick(table.viewport(), Qt.LeftButton, pos=rect.center())
        self.app.processEvents()
        self.assertEqual(opened.count(), 1)


if __name__ == "__main__":  # pragma: no cover
    unittest.main()
