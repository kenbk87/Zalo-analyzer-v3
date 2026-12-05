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
        from zalo_analyzer.qt.context import AppContext, _paths_for
        from zalo_analyzer.qt.infrastructure.settings_store import InMemorySettingsStore
        from zalo_analyzer.qt.presentation.main_window import MainWindow

        self._tmp = tempfile.TemporaryDirectory()
        self.root = Path(self._tmp.name)
        self.ctx = AppContext(_paths_for(self.root), settings=InMemorySettingsStore())
        self.window = MainWindow(self.ctx)
        self.window.resize(1280, 800)
        self.app.processEvents()

    def tearDown(self) -> None:
        self.window.close()
        self.window.deleteLater()
        self.app.processEvents()
        self._tmp.cleanup()

    # ------------------------------------------------- hồ sơ khác phiên bản
    @staticmethod
    def _make_case(path: Path, store_schema: int) -> Path:
        """Tạo một case DB thật rồi ghi đè store_schema như bản khác tạo ra."""
        import json
        import sqlite3

        from zalo_analyzer.core.models import Account, Message, ParseResult
        from zalo_analyzer.core.store.case_store import write_case

        msg = Message(sender_id=1, conversation_id=100, receiver_id=2,
                      timestamp_ms=1_700_000_000_000, content="tin mẫu")
        write_case(path, ParseResult("android", Path("/img"), [Account(1, "Chủ máy")],
                                     {1: "Chủ máy", 2: "Bạn A", 100: "Nhóm A"}, [msg], 1))
        con = sqlite3.connect(str(path))
        try:
            con.execute("INSERT OR REPLACE INTO meta VALUES ('store_schema', ?)",
                        (json.dumps(store_schema),))
            con.commit()
        finally:
            con.close()
        return path

    def test_newer_case_is_refused_with_explanation(self):
        from PySide6.QtWidgets import QMessageBox

        from zalo_analyzer.core.evidence.manifest import CASE_SCHEMA_VERSION

        case = self._make_case(self.root / "moi.zalocase.sqlite", CASE_SCHEMA_VERSION + 1)
        shown: dict[str, str] = {}
        original = QMessageBox.warning

        def fake_warning(parent, title, text, *args, **kwargs):
            shown["title"], shown["text"] = title, text
            return QMessageBox.Ok

        QMessageBox.warning = staticmethod(fake_warning)
        try:
            self.window._open_case(str(case))
        finally:
            QMessageBox.warning = original
        self.assertIn("Cập nhật ứng dụng", shown.get("text", ""))
        # Không mở hồ sơ: vẫn ở nguyên trang cũ, không nạp dữ liệu đọc sai.
        self.assertIsNone(self.window.page_data.current_case())

    def test_older_case_opens_with_warning(self):
        from zalo_analyzer.core.evidence.manifest import CASE_SCHEMA_VERSION

        case = self._make_case(self.root / "cu.zalocase.sqlite", CASE_SCHEMA_VERSION - 1)
        self.window._open_case(str(case))
        self.assertEqual(self.window.page_data.current_case(), case.resolve())

    def test_all_pages_navigable(self) -> None:
        from zalo_analyzer.qt.presentation.main_window import NAV_ITEMS

        self.assertGreaterEqual(len(NAV_ITEMS), 8)
        for item in NAV_ITEMS:
            self.window._navigate(item.key)
            self.app.processEvents()
            self.assertIs(self.window.stack.currentWidget(),
                          self.window._pages[item.key], item.key)
        self.assertNotIn("extract", [i.key for i in NAV_ITEMS],
                         "menu Trích xuất tệp đã được bỏ")

    @unittest.skipUnless(os.name == "nt", "chỉ kiểm tra API Windows")
    def test_launcher_resolves_process_name(self) -> None:
        from main_qt import _process_name

        self.assertTrue(_process_name(os.getpid()).startswith("python"))

    def test_app_icon_is_available_on_main_and_dialog_windows(self) -> None:
        from PySide6.QtWidgets import QDialog

        from zalo_analyzer.qt.presentation.theme.icons import app_icon

        self.assertFalse(app_icon().isNull())
        self.assertFalse(self.window.windowIcon().isNull())
        dialog = QDialog(self.window)
        try:
            self.assertFalse(dialog.windowIcon().isNull())
        finally:
            dialog.close()

    def test_theme_roundtrip(self) -> None:
        for _ in range(2):
            self.window._toggle_theme()
            self.app.processEvents()
        self.assertIn(self.ctx.theme, ("light", "dark"))

    def test_sidebar_collapse(self) -> None:
        from PySide6.QtTest import QTest

        sidebar = self.window.sidebar
        sidebar.toggle()
        QTest.qWait(sidebar.ANIMATION_MS + 120)
        self.assertTrue(sidebar.is_collapsed())
        self.assertEqual(sidebar.width(), sidebar.COLLAPSED_WIDTH)
        self.assertTrue(sidebar._title_widget.isHidden())
        self.assertEqual(sidebar._buttons["dashboard"].text(), "")
        self.assertEqual(sidebar._buttons["dashboard"].toolTip(), "Tổng quan")

        sidebar.toggle()
        QTest.qWait(sidebar.ANIMATION_MS + 120)
        self.assertFalse(sidebar.is_collapsed())
        self.assertEqual(sidebar.width(), sidebar.EXPANDED_WIDTH)
        self.assertFalse(sidebar._title_widget.isHidden())
        self.assertEqual(sidebar._buttons["dashboard"].text(), "Tổng quan")

    def test_sidebar_collapse_is_remembered(self) -> None:
        from zalo_analyzer.qt.presentation.main_window import MainWindow

        sidebar = self.window.sidebar
        sidebar.set_expanded(False, animate=False)
        self.app.processEvents()
        self.assertEqual(self.ctx.settings.get("sidebar_collapsed"), "1")

        other = MainWindow(self.ctx)
        other.resize(1280, 800)
        self.app.processEvents()
        try:
            self.assertTrue(other.sidebar.is_collapsed())
            self.assertEqual(other.sidebar.width(), sidebar.COLLAPSED_WIDTH)
        finally:
            other.close()
            other.deleteLater()
            self.app.processEvents()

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


@unittest.skipUnless(QApplication is not None, "chưa cài PySide6")
class DatasetTabTest(unittest.TestCase):
    """Bảng dữ liệu: cột nội dung rộng nhất, sắp xếp được, cột kéo giãn được."""

    @classmethod
    def setUpClass(cls) -> None:
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self) -> None:
        from zalo_analyzer.qt.presentation.pages.explorer import MESSAGE_COLUMNS, DatasetTab, message_cells
        self.cells = message_cells
        self.tab = DatasetTab(MESSAGE_COLUMNS, with_status=True)
        self.tab.resize(1000, 420)
        self.tab.show()
        self.app.processEvents()
        self.tab.append_rows(self._rows(), message_cells)
        self.app.processEvents()

    def tearDown(self) -> None:
        self.tab.close()
        self.tab.deleteLater()
        self.app.processEvents()

    @staticmethod
    def _rows() -> list[tuple]:
        return [
            (1, "2023-01-02 10:00:00", "Gửi", "", "An", "Bình", "nội dung ngắn",
             "", "ghi chú", "conv A", "uid-an", ""),
            (2, "2024-05-06 11:30:00", "Nhận", "Đã xóa", "Bình", "An",
             "một đoạn nội dung dài hơn hẳn để kiểm tra cột co giãn",
             "ảnh.jpg", "", "conv A", "uid-binh", "WAL"),
            (3, "2022-12-31 23:59:59", "Gửi", "", "Chi", "An", "0344662137",
             "", "", "conv B", "uid-chi", ""),
            (4, "2025-02-01 08:00:00", "Nhận", "Đã sửa", "Dũng", "An", "a",
             "", "", "conv B", "uid-dung", ""),
        ]

    def test_content_column_is_widest(self) -> None:
        head = self.tab.table.horizontalHeader()
        sizes = [head.sectionSize(c) for c in range(self.tab.table.columnCount())]
        self.assertEqual(len(sizes), len(self.tab._columns))
        content = head.sectionSize(self.tab._content_col)
        self.assertGreaterEqual(content, self.tab.MIN_CONTENT_WIDTH)
        self.assertEqual(content, max(sizes), "cột Nội dung phải rộng nhất")

    def test_columns_resize_interactively(self) -> None:
        from PySide6.QtWidgets import QHeaderView

        head = self.tab.table.horizontalHeader()
        for col in range(self.tab.table.columnCount()):
            self.assertEqual(head.sectionResizeMode(col), QHeaderView.Interactive)
        head.resizeSection(1, 230)
        self.app.processEvents()
        self.assertEqual(head.sectionSize(1), 230)

    def test_manual_content_width_survives_resize(self) -> None:
        head = self.tab.table.horizontalHeader()
        head.resizeSection(self.tab._content_col, 420)
        self.app.processEvents()
        self.assertTrue(self.tab._content_manual)
        self.tab.resize(760, 420)
        self.app.processEvents()
        self.assertEqual(head.sectionSize(self.tab._content_col), 420)

    def test_sorts_by_clicking_header(self) -> None:
        head = self.tab.table.horizontalHeader()
        head.sectionClicked.emit(1)
        self.app.processEvents()
        self.assertEqual(self.tab.rows[0][1], "2022-12-31 23:59:59")
        self.assertIn("▲", self.tab.table.horizontalHeaderItem(1).text())
        head.sectionClicked.emit(1)
        self.app.processEvents()
        self.assertEqual(self.tab.rows[0][1], "2025-02-01 08:00:00")
        self.assertIn("▼", self.tab.table.horizontalHeaderItem(1).text())
        self.assertNotIn("▲", self.tab.table.horizontalHeaderItem(6).text())

    def test_rows_follow_sorted_order(self) -> None:
        self.tab.table.horizontalHeader().sectionClicked.emit(6)
        self.app.processEvents()
        self.assertEqual(len(self.tab.rows), self.tab.table.rowCount())
        for r in range(self.tab.table.rowCount()):
            self.assertEqual(self.tab.table.item(r, 6).text(),
                             self.cells(self.tab.rows[r])[6])

if __name__ == "__main__":  # pragma: no cover
    unittest.main()
