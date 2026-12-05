"""Nút mở tệp đính kèm trong hộp thoại chi tiết tin nhắn."""
from __future__ import annotations

import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

try:  # pragma: no cover - phụ thuộc môi trường
    from PySide6.QtGui import QDesktopServices
    from PySide6.QtWidgets import QApplication
except ImportError:  # pragma: no cover
    QApplication = None  # type: ignore[assignment]


@unittest.skipUnless(QApplication is not None, "chưa cài PySide6")
class AttachmentDialogTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.app = QApplication.instance() or QApplication([])

    def test_button_extracts_and_opens_file(self) -> None:
        from zalo_analyzer.qt.presentation.dialogs.detail import RecordDetailDialog

        with tempfile.TemporaryDirectory() as tmp:
            file = Path(tmp) / "IMG1.jpg"
            file.write_bytes(b"jpg-main")
            dlg = RecordDetailDialog(
                "Chi tiết tin nhắn", [("Đính kèm", "IMG1.jpg")], "nội dung",
                on_open_attachment=lambda: file)
            opened: list[str] = []
            with patch.object(QDesktopServices, "openUrl",
                              side_effect=lambda url: opened.append(url.toLocalFile())):
                dlg.btn_open_attachment.click()
            self.assertEqual(len(opened), 1)
            self.assertEqual(Path(opened[0]), file)
            dlg.close()

    def test_no_button_without_attachment(self) -> None:
        from zalo_analyzer.qt.presentation.dialogs.detail import RecordDetailDialog

        dlg = RecordDetailDialog("Chi tiết", [])
        self.assertIsNone(dlg.btn_open_attachment)
        dlg.close()


if __name__ == "__main__":
    unittest.main()
