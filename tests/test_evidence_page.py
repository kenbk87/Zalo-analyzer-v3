"""Kiểm tra sổ vật chứng: chọn nguồn, băm SHA-256 và chuyển sang phân tích."""
from __future__ import annotations

import hashlib
import os
import tempfile
import unittest
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

try:  # pragma: no cover - phụ thuộc môi trường
    from PySide6.QtCore import Qt
    from PySide6.QtTest import QSignalSpy, QTest
    from PySide6.QtWidgets import QApplication
except ImportError:  # pragma: no cover
    QApplication = None  # type: ignore[assignment]


@unittest.skipUnless(QApplication is not None, "chưa cài PySide6")
class EvidencePageWorkflowTest(unittest.TestCase):
    """Vật chứng gốc phải nối được sang Phân tích / Dữ liệu."""

    @classmethod
    def setUpClass(cls) -> None:
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self) -> None:
        from zalo_analyzer.qt.domain.entities import Evidence
        from zalo_analyzer.qt.infrastructure.evidence_repository import (
            JsonEvidenceRepository)
        from zalo_analyzer.qt.presentation.pages.evidence import EvidencePage

        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self.archive = self.root / "phone.zip"
        self.archive.write_bytes(b"evidence")
        self.case_db = self.root / "old.zalocase.sqlite"
        self.case_db.write_bytes(b"")

        self.repo = JsonEvidenceRepository(self.root / "evidence.json")
        self.repo.add_evidence(Evidence(
            path=self.archive, kind="archive",
            sha256=hashlib.sha256(b"evidence").hexdigest(),
            size_bytes=8, added_at="2026-12-03T20:00:00"))
        self.repo.add_evidence(Evidence(
            path=self.case_db, kind="case_db", sha256="a" * 64,
            size_bytes=0, added_at="2026-12-03T20:01:00"))

        class Ctx:
            evidence_repo = self.repo

        self.page = EvidencePage(Ctx())
        self.page.resize(1000, 600)
        self.page.show()
        self.app.processEvents()

    def tearDown(self) -> None:
        self.page.close()
        self.page.deleteLater()
        self.app.processEvents()
        self.tmp.cleanup()

    def _click_row(self, row: int) -> None:
        table = self.page.table.table
        rect = table.visualRect(table.model().index(row, 0))
        self.assertTrue(rect.isValid())
        QTest.mouseClick(table.viewport(), Qt.LeftButton, pos=rect.center())
        self.app.processEvents()

    def test_archive_selection_routes_to_analysis(self) -> None:
        spy = QSignalSpy(self.page.analyze_requested)
        self._click_row(0)

        self.assertTrue(self.page.btn_next.isEnabled())
        self.assertEqual(self.page.btn_next.text(), "Phân tích bằng chứng…")
        self.page.btn_next.click()
        self.app.processEvents()

        self.assertEqual(spy.count(), 1)
        self.assertEqual(spy.at(0)[0], str(self.archive))

    def test_case_db_selection_routes_to_data_page(self) -> None:
        spy = QSignalSpy(self.page.case_open_requested)
        self._click_row(1)

        self.assertEqual(self.page.btn_next.text(),
                         "Mở hồ sơ trong Dữ liệu")
        self.page.btn_next.click()
        self.app.processEvents()

        self.assertEqual(spy.count(), 1)
        self.assertEqual(spy.at(0)[0], str(self.case_db))

    def test_added_source_is_hashed_then_ready(self) -> None:
        new_file = self.root / "new.zip"
        new_file.write_bytes(b"new-evidence")

        self.page.add_path(new_file)
        for _ in range(100):
            self.page._check_pending()
            self.app.processEvents()
            evidence = self.page._selected_evidence()
            if evidence is not None and evidence.sha256:
                break
            QTest.qWait(10)

        evidence = self.page._selected_evidence()
        self.assertIsNotNone(evidence)
        self.assertEqual(evidence.sha256,
                         hashlib.sha256(b"new-evidence").hexdigest())
        self.assertTrue(self.page.btn_next.isEnabled())
        self.assertGreaterEqual(self.page.table.row_count(), 3)


if __name__ == "__main__":  # pragma: no cover
    unittest.main()
