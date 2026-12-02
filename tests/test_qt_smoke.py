"""Smoke test cho lớp giao diện PySide6 (dựng cửa sổ, điều hướng, đổi theme).

Chạy được không cần màn hình: QT_QPA_PLATFORM=offscreen. Nếu máy chưa cài
PySide6, toàn bộ lớp test này được bỏ qua để bộ test cũ vẫn chạy.
"""
from __future__ import annotations

import os
import tempfile
import unittest
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

try:  # pragma: no cover - phụ thuộc môi trường
    from PySide6.QtWidgets import QApplication
except ImportError:  # pragma: no cover
    QApplication = None  # type: ignore[assignment]


@unittest.skipUnless(QApplication is not None, "chưa cài PySide6")
class QtShellTest(unittest.TestCase):
    """Cửa sổ chính dựng được và mọi trang điều hướng được."""

    @classmethod
    def setUpClass(cls) -> None:
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self) -> None:
        from zalo_analyzer.qt.presentation.app_context import AppContext, _paths_for
        from zalo_analyzer.qt.presentation.main_window import MainWindow

        self._tmp = tempfile.TemporaryDirectory()
        self.root = Path(self._tmp.name)
        self.ctx = AppContext(_paths_for(self.root))
        self.window = MainWindow(self.ctx)
        self.window.resize(1280, 800)
        self.app.processEvents()

    def tearDown(self) -> None:
        self.window.close()
        self.window.deleteLater()
        self.app.processEvents()
        self._tmp.cleanup()

    def test_all_pages_navigable(self) -> None:
        from zalo_analyzer.qt.presentation.main_window import NAV_ITEMS

        self.assertGreaterEqual(len(NAV_ITEMS), 9)
        for item in NAV_ITEMS:
            self.window._navigate(item.key)
            self.app.processEvents()
            self.assertIs(self.window.stack.currentWidget(),
                          self.window._pages[item.key], item.key)

    def test_theme_roundtrip(self) -> None:
        for _ in range(2):
            self.window._toggle_theme()
            self.app.processEvents()
        self.assertIn(self.ctx.theme, ("light", "dark"))

    def test_sidebar_collapse(self) -> None:
        sidebar = self.window.sidebar
        sidebar.toggle()
        self.app.processEvents()
        self.assertTrue(sidebar.is_collapsed())
        sidebar.toggle()
        self.assertFalse(sidebar.is_collapsed())

    def test_toast_host_does_not_swallow_clicks(self) -> None:
        """Lỗi cũ: ToastHost phủ kín cửa sổ nên mọi cú click đều rơi vào nó."""
        from PySide6.QtCore import QPoint, Qt
        from PySide6.QtWidgets import QApplication

        self.window.show()
        self.app.processEvents()
        self.assertFalse(self.window.toast.isVisible(),
                         "lớp phủ toast không được hiện khi chưa có thông báo")

        self.window.notify("Kiểm tra thông báo", "info")
        self.app.processEvents()
        for toast in self.window.toast._toasts:
            self.assertTrue(toast.testAttribute(Qt.WA_TransparentForMouseEvents))
            self.assertTrue(toast.windowFlags() & Qt.WindowTransparentForInput)

        hit = QApplication.widgetAt(self.window.mapToGlobal(QPoint(120, 240)))
        if hit is None:  # nền tảng offscreen có thể không hỗ trợ hit-test
            self.skipTest("widgetAt không dùng được ở nền tảng này")
        chain = []
        cur = hit
        while cur is not None:
            chain.append(type(cur).__name__)
            cur = cur.parentWidget()
        self.assertNotIn("ToastHost", chain)


if __name__ == "__main__":  # pragma: no cover
    unittest.main()
