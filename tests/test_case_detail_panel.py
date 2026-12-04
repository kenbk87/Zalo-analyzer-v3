"""Kiểm tra panel chi tiết hồ sơ: cuộn, cắt tên tệp dài, vị trí hành động."""
from __future__ import annotations

import os
import unittest
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

try:  # pragma: no cover - phụ thuộc môi trường
    from PySide6.QtWidgets import QApplication
except ImportError:  # pragma: no cover
    QApplication = None  # type: ignore[assignment]


@unittest.skipUnless(QApplication is not None, "chưa cài PySide6")
class CaseDetailPanelTest(unittest.TestCase):
    """Panel không còn cắt nội dung hay chồng nút lên thông tin."""

    @classmethod
    def setUpClass(cls) -> None:
        cls.app = QApplication.instance() or QApplication([])

    def _make_panel(self, *, height: int = 500, preview: bytes = b""):
        from zalo_analyzer.qt.domain.entities import CaseSummary
        from zalo_analyzer.qt.presentation.components.case_detail import (
            CaseDetailPanel, ElidedLabel)

        case = CaseSummary(
            case_path=Path(
                r"C:\evidence\00008020-000364AC3C82002E_20261203_201122"
                r".zalocase.sqlite"),
            name="Nu Côi", platform="iOS", messages=871, recovered=125,
            conversations=110, contacts=278, calls=122,
            updated_at="2026-12-03 20:11:22",
            sha256="87408e4632916310" * 4)
        if preview:
            from dataclasses import replace
            case = replace(case, sample_images=({
                "id": 1, "name": "anh-mau.png", "sha256": "abc"},))
        panel = CaseDetailPanel()
        panel.resize(360, height)
        panel.show()
        panel.show_case(case, preview)
        self.app.processEvents()
        return panel, case, ElidedLabel

    def test_long_filename_is_elided_with_full_tooltip(self) -> None:
        panel, case, elided_cls = self._make_panel()
        try:
            labels = [w for w in panel.findChildren(elided_cls)
                      if w.toolTip() == str(case.case_path)]
            self.assertEqual(len(labels), 1)
            label = labels[0]
            self.assertNotEqual(label.text(), str(case.case_path))
            self.assertIn("\u2026", label.text())
            self.assertLessEqual(panel._content.width(),
                                 panel._scroll.viewport().width())
        finally:
            panel.close()
            panel.deleteLater()
            self.app.processEvents()

    def test_short_panel_scrolls_but_keeps_actions_visible(self) -> None:
        panel, _case, _elided_cls = self._make_panel(height=360)
        try:
            self.assertGreater(
                panel._scroll.verticalScrollBar().maximum(), 0,
                "nội dung dài phải cuộn được thay vì đè lên nút")
            self.assertTrue(panel._actions.isVisible())
            self.assertLessEqual(panel._actions.geometry().bottom(),
                                 panel.height())
            self.assertLessEqual(
                panel._btn_open.geometry().bottom(),
                panel._actions.height())
        finally:
            panel.close()
            panel.deleteLater()
            self.app.processEvents()

    def test_close_and_reopen_buttons_emit_their_signals(self) -> None:
        from dataclasses import replace
        from PySide6.QtCore import Qt
        from PySide6.QtTest import QSignalSpy, QTest
        panel, case, _elided_cls = self._make_panel()
        try:
            closed = QSignalSpy(panel.close_requested)
            self.assertEqual(panel._btn_state.text(), "Đóng hồ sơ…")
            QTest.mouseClick(panel._btn_state, Qt.LeftButton)
            self.assertEqual(closed.count(), 1)
            self.assertEqual(closed.at(0)[0], str(case.case_path))

            panel.show_case(replace(case, state="closed"))
            self.app.processEvents()
            self.assertEqual(panel._btn_state.text(), "Mở lại hồ sơ")
            reopened = QSignalSpy(panel.reopen_requested)
            QTest.mouseClick(panel._btn_state, Qt.LeftButton)
            self.assertEqual(reopened.count(), 1)
            self.assertEqual(reopened.at(0)[0], str(case.case_path))

            edited = QSignalSpy(panel.edit_requested)
            QTest.mouseClick(panel._btn_edit, Qt.LeftButton)
            self.assertEqual(edited.count(), 1)
            self.assertEqual(edited.at(0)[0], str(case.case_path))
        finally:
            panel.close()
            panel.deleteLater()
            self.app.processEvents()

    def test_large_sample_image_is_visible_without_zooming(self) -> None:
        from io import BytesIO

        from PIL import Image

        buf = BytesIO()
        Image.new("RGB", (320, 240), (40, 120, 180)).save(buf, "PNG")
        panel, _case, _elided_cls = self._make_panel(preview=buf.getvalue())
        try:
            self.assertIsNotNone(panel._preview)
            self.assertTrue(panel._preview.isVisible())
            self.assertTrue(panel._preview.has_image)
            self.assertGreaterEqual(panel._preview.width(), 280)
            self.assertGreaterEqual(panel._preview.height(), 240)
        finally:
            panel.close()
            panel.deleteLater()
            self.app.processEvents()

    def test_placeholder_hides_actions(self) -> None:
        panel, _case, _elided_cls = self._make_panel()
        try:
            panel.show_placeholder()
            self.app.processEvents()
            self.assertFalse(panel._actions.isVisible())
            self.assertFalse(panel._btn_open.isVisible())
            self.assertEqual(panel.case_path, "")
        finally:
            panel.close()
            panel.deleteLater()
            self.app.processEvents()


if __name__ == "__main__":  # pragma: no cover
    unittest.main()
