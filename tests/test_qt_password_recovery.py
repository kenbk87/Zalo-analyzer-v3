"""Điều khiển độ dài trong hộp thoại dò mật khẩu."""
from __future__ import annotations

import os
import tempfile
import unittest
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

try:  # pragma: no cover - phụ thuộc môi trường
    from PySide6.QtWidgets import QApplication, QHBoxLayout
except ImportError:  # pragma: no cover
    QApplication = None  # type: ignore[assignment]


@unittest.skipUnless(QApplication is not None, "chưa cài PySide6")
class PasswordRecoveryLengthTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.app = QApplication.instance() or QApplication([])

    def _dialog(self):
        from zalo_analyzer.qt.presentation.dialogs.password_recovery import (
            PasswordRecoveryDialog,
        )
        return PasswordRecoveryDialog(lambda options, progress, stop, gpu: None)

    def test_dialog_uses_two_columns(self) -> None:
        dialog = self._dialog()
        try:
            self.assertGreaterEqual(dialog.minimumWidth(), 900)
            host = dialog.scroll.widget()
            self.assertIsInstance(host.layout(), QHBoxLayout)
            self.assertEqual(host.layout().count(), 2)
        finally:
            dialog.close()

    def test_length_presets_and_summary(self) -> None:
        dialog = self._dialog()
        try:
            self.assertTrue(dialog.length_panel.isEnabled())
            self.assertEqual(dialog.length_summary.text(), "Chưa dùng")
            dialog.charset_edit.setText("abc123")
            self.assertNotEqual(dialog.length_summary.text(), "Chưa dùng")
            dialog._length_group.button(1).click()
            self.assertEqual((dialog.len_min.value(), dialog.len_max.value()), (4, 6))
            self.assertTrue(dialog._length_group.button(1).isChecked())
            self.assertIn("55.7 nghìn", dialog.length_summary.text())
        finally:
            dialog.close()

    def test_length_range_stays_valid(self) -> None:
        dialog = self._dialog()
        try:
            dialog.charset_edit.setText("abc")
            dialog.len_min.setValue(9)
            self.assertEqual(dialog.len_max.value(), 9)
            self.assertFalse(any(b.isChecked() for b in dialog._length_group.buttons()))
            dialog.len_max.setValue(3)
            self.assertEqual(dialog.len_min.value(), 3)
        finally:
            dialog.close()

    def test_gpu_metrics_are_rendered(self) -> None:
        from zalo_analyzer.core.evidence.gpu_search import GpuSnapshot
        dialog = self._dialog()
        try:
            dialog._on_gpu(GpuSnapshot(
                backend="GPU", device="NVIDIA GeForce RTX 3060", utilization=99,
                temperature=52, fan=77, memory_used=2048, memory_total=12288,
                core_clock=1965, power=78.0, speed=1_389_915))
            self.assertIn("RTX 3060", dialog.gpu_backend_lbl.text())
            detail = dialog.gpu_metrics_lbl.text()
            self.assertIn("99%", detail)
            self.assertIn("52°C", detail)
            self.assertIn("2.0/12.0 GB", detail)
            self.assertIn("1.39 MH/s", detail)
        finally:
            dialog.close()

    def test_busy_disables_length_panel(self) -> None:
        dialog = self._dialog()
        try:
            dialog._set_busy(True)
            self.assertFalse(dialog.length_panel.isEnabled())
            dialog._set_busy(False)
            self.assertTrue(dialog.length_panel.isEnabled())
        finally:
            dialog.close()

    def test_scope_and_global_limit_are_explained(self) -> None:
        from zalo_analyzer.core.evidence.password_search import COMMON_PASSWORDS

        dialog = self._dialog()
        try:
            dialog.cb_pin.setChecked(False)
            dialog._refresh_estimate()
            self.assertIn("1 nguồn", dialog.scope_total_lbl.text())
            self.assertIn(f"{len(COMMON_PASSWORDS)} mật khẩu", dialog.common_count_lbl.text())
            self.assertIn("≤", dialog.limit_summary_lbl.text())

            dialog.max_edit.setValue(10)
            dialog._refresh_estimate()
            self.assertIn(">", dialog.limit_summary_lbl.text())
            self.assertIn("10", dialog.limit_summary_lbl.text())

            dialog.btn_match_scope.click()
            self.assertEqual(dialog.max_edit.value(), len(COMMON_PASSWORDS))
            self.assertIn("≤", dialog.limit_summary_lbl.text())
        finally:
            dialog.close()

    def test_limit_reached_message_is_distinct_from_exhausted(self) -> None:
        from zalo_analyzer.core.evidence.password_search import PasswordSearchResult

        dialog = self._dialog()
        try:
            dialog._max_attempts = 10
            dialog._on_finished(PasswordSearchResult(attempts=10), None)
            self.assertIn("giới hạn 10", dialog.status_lbl.text())
            self.assertIn("Theo phạm vi", dialog.status_lbl.text())
        finally:
            dialog.close()

    def test_wordlist_estimate_and_variants(self) -> None:
        dialog = self._dialog()
        try:
            dialog.cb_common.setChecked(False)
            dialog.cb_pin.setChecked(False)
            dialog.cb_variants.setChecked(False)
            with tempfile.TemporaryDirectory() as tmp:
                path = Path(tmp) / "words.txt"
                path.write_text("mot\nhai\n", encoding="utf-8")
                dialog.wordlist_edit.setText(str(path))
                dialog._refresh_estimate()
                self.assertEqual(dialog._estimate_total, 2)
                self.assertIn("2 dòng", dialog.wordlist_hint.text())

                dialog.cb_variants.setChecked(True)
                dialog._refresh_estimate()
                self.assertEqual(dialog._estimate_total, 120)
                self.assertIn("120", dialog.wordlist_hint.text())

                dialog.wordlist_edit.setText(str(Path(tmp) / "missing.txt"))
                dialog._refresh_estimate()
                self.assertIn("Không đọc được", dialog.wordlist_hint.text())
        finally:
            dialog.close()


if __name__ == "__main__":
    unittest.main()
