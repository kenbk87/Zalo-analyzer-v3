"""Kiểm thử trang Zalo Desktop: dò ảnh, khóa UIN, tái dựng tiến trình RAM và liên hệ dữ liệu Zalo."""
from __future__ import annotations

import os
import sqlite3
import tempfile
import time
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

try:  # pragma: no cover - phụ thuộc môi trường
    from PySide6.QtWidgets import QApplication
except ImportError:  # pragma: no cover
    QApplication = None  # type: ignore[assignment]

from tests.ram_fixture import build_ram_image
from zalo_analyzer.core.evidence.ram_processes import FILETIME_EPOCH

KEY = "0123456789abcdef0123456789abcdef"
CREATED = 1_700_000_000_000 * 10_000 + FILETIME_EPOCH
ZALO_PROCESSES = [
    (4, 0, "System", CREATED),
    (812, 612, "Zalo.exe", CREATED + 5_000_000),
    (1204, 812, "ZaloHelper.exe", CREATED + 6_000_000),
]


@unittest.skipUnless(QApplication is not None, "chưa cài PySide6")
class DesktopPageTest(unittest.TestCase):
    """Trang Zalo Desktop phải nối ảnh RAM với dữ liệu Zalo trên ổ cứng (khóa UIN, tài khoản)."""

    @classmethod
    def setUpClass(cls) -> None:
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self) -> None:
        from zalo_analyzer.qt.presentation.pages.desktop import DesktopPage

        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.base = Path(self._tmp.name)
        self.requests: list[object] = []

        work, cases = self.base / "work", self.base / "cases"
        work.mkdir()
        cases.mkdir()
        ctx = SimpleNamespace(
            paths=SimpleNamespace(work_dir=work, case_dir=cases),
            tz_hours=7.0,
            use_analyze=SimpleNamespace(execute=self._execute),
            job_runner=SimpleNamespace(cancel=lambda job_id: None),
        )
        self.ctx = ctx
        self.page = DesktopPage(ctx)
        self.page.resize(900, 700)
        self.page.show()
        self.app.processEvents()
        self.addCleanup(self._close_page)

    def _execute(self, request, listener) -> None:
        self.requests.append(request)
        return None

    def _close_page(self) -> None:
        self.page._stop_find = True
        self.page.close()
        self.page.deleteLater()
        self.app.processEvents()

    def _wait(self, cond, timeout: float = 10.0) -> bool:
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            self.app.processEvents()
            if cond():
                return True
            time.sleep(0.01)
        return False

    # ------------------------------------------------------------ dựng dữ liệu
    def _zalo_tree(self) -> Path:
        """ZaloData trên ổ cứng: một tài khoản UID 1 với DB hội thoại không mã hóa."""
        root = self.base / "ZaloData"
        db = root / "Database" / "_production" / "1" / "Core" / "Message" / "1.db"
        db.parent.mkdir(parents=True)
        con = sqlite3.connect(str(db))
        con.execute("CREATE TABLE message (msgId TEXT, message TEXT)")
        con.commit()
        con.close()
        return root

    def _ram_image(self, processes=None) -> Path:
        return build_ram_image(self.base / "mem.raw", processes or ZALO_PROCESSES)

    def _set_ram(self, path: Path) -> None:
        self.page.ram_edit.setText(str(path))
        self.app.processEvents()

    def _inspect_disk(self, root: Path) -> None:
        self.page.disk_edit.setText(str(root))
        self.app.processEvents()
        self.assertTrue(self._wait(lambda: self.page._disk_ok), self.page.disk_lbl.text())

    # ------------------------------------------------------------------- UI
    def test_page_exposes_ram_process_and_key_controls(self) -> None:
        self.assertEqual(self.page.btn_ram_procs.text(), "Tái dựng tiến trình…")
        self.assertEqual(self.page.btn_view_procs.text(), "Xem bảng tiến trình…")
        self.assertFalse(self.page.btn_ram_procs.isEnabled())
        self.assertIn("Chưa chọn ảnh RAM", self.page.ram_lbl.text())
        self.assertTrue(self.page.proc_progress.isHidden())
        from PySide6.QtWidgets import QLineEdit

        self.assertEqual(self.page.uin_edit.echoMode(), QLineEdit.EchoMode.Password)

    def test_progress_helpers_clamp_large_offsets(self) -> None:
        from zalo_analyzer.qt.presentation.pages.desktop import _percent, _progress_text

        self.assertEqual(_percent(5_000_000_000, 16_000_000_000), 31)
        self.assertEqual(_percent(10, 0), 0)
        self.assertIn("GB", _progress_text(8_000_000_000, 16_000_000_000, "byte"))
        self.assertIn("5/10 ứng viên", _progress_text(5, 10, "ứng viên"))

    # -------------------------------------------------------- ảnh ổ cứng
    def test_disk_image_detection_records_zalo_accounts(self) -> None:
        self._inspect_disk(self._zalo_tree())
        self.assertEqual(self.page._accounts, ["1"])
        self.assertTrue(self.page.btn_check.isEnabled())
        self.assertIn("tài khoản", self.page.disk_lbl.text())

    def test_disk_inspection_has_its_own_progress_bar(self) -> None:
        """Mỗi lúc một thanh: mở ảnh ở thanh của mục 1, thanh phân tích chỉ chạy khi bấm nút."""
        self.page.disk_edit.setText(str(self._zalo_tree()))
        self.app.processEvents()
        self.assertTrue(self.page.disk_progress.isVisible())
        self.assertEqual(self.page.progress.value(), 0)
        self.assertEqual((self.page.progress.minimum(), self.page.progress.maximum()), (0, 100))
        self.assertTrue(self._wait(lambda: self.page._disk_ok))
        self.assertTrue(self.page.disk_progress.isHidden())
        self.assertEqual(self.page.progress.value(), 0)

    def test_find_buttons_disabled_while_analyzing(self) -> None:
        self._inspect_disk(self._zalo_tree())
        self.page._busy = True
        self.page._update_buttons()
        self.assertFalse(self.page.btn_find_disk.isEnabled())
        self.assertFalse(self.page.btn_check.isEnabled())
        self.assertFalse(self.page.btn_stop_find.isEnabled())
        self.page._busy = False
        self.page._update_buttons()
        self.assertTrue(self.page.btn_find_disk.isEnabled())

    def test_disk_inspection_error_is_reported(self) -> None:
        self.page._accounts = ["9"]
        self.page._on_inspected(self.page._inspect_token, None, "hỏng ảnh")
        self.assertIn("Không đọc được ảnh", self.page.disk_lbl.text())
        self.assertEqual(self.page._accounts, [])
        self.page.disk_edit.setText(str(self.base / "missing.raw"))
        self.app.processEvents()
        self.assertIn("Không tìm thấy", self.page.disk_lbl.text())

    def test_disk_picker_offers_encase_images_and_accepts_e01(self) -> None:
        """Hộp thoại phải lọc được ảnh EnCase và mở trực tiếp ảnh .E01 (E01/E02…)."""
        from tests.ewf_fixture import build_ewf_image
        from tests.ntfs_fixture import build_ntfs_image
        from zalo_analyzer.qt.presentation.pages import desktop as desktop_mod

        db = self.base / "ZaloData" / "Database" / "_production" / "1" / "Core" / "Message" / "1.db"
        db.parent.mkdir(parents=True)
        con = sqlite3.connect(str(db))
        con.execute("CREATE TABLE message (msgId TEXT, message TEXT)")
        con.commit()
        con.close()
        raw = build_ntfs_image(self.base / "disk.raw", {
            "ZaloData/Database/_production/1/Core/Message/1.db": db.read_bytes()})
        segments = build_ewf_image(self.base / "disk.E01", raw.read_bytes(), segments=2)
        for pattern in ("*.E01", "*.e01", "*.Ex01", "*.L01"):
            self.assertIn(pattern, desktop_mod.DISK_FILTER)
        with patch.object(desktop_mod.QFileDialog, "getOpenFileName",
                          return_value=(str(segments[0]), "Ảnh EnCase")) as picker:
            self.page.btn_disk_file.click()
        self.assertTrue(picker.called)
        self.assertEqual(picker.call_args.args[3], desktop_mod.DISK_FILTER)
        self.assertEqual(self.page.disk_edit.text(), str(segments[0]))
        self.assertTrue(self._wait(lambda: self.page._disk_ok), self.page.disk_lbl.text())
        self.assertEqual(self.page._accounts, ["1"])

    # ------------------------------------------------------------- khóa UIN
    def test_key_check_marks_key_verified_for_correlation(self) -> None:
        self._inspect_disk(self._zalo_tree())
        self.page.uin_edit.setText(KEY)
        self.page._check_key()
        self.assertTrue(self._wait(lambda: self.page._uin_key == KEY), self.page.key_lbl.text())
        self.assertTrue(self.page._key_ok)
        self.assertFalse(self.page._uin_from_ram)
        self.assertTrue(self.page.btn_analyze.isEnabled())

    def test_key_check_failure_keeps_key_unverified(self) -> None:
        self.page._on_checked(self.page._key_token, "wrong", None)
        self.assertFalse(self.page._key_ok)
        self.assertEqual(self.page._uin_key, "")
        self.assertIn("không đúng", self.page.key_lbl.text())
        self.page._on_checked(self.page._key_token, "", "lỗi đọc")
        self.assertIn("Không kiểm tra được khóa", self.page.key_lbl.text())

    def test_find_from_ram_marks_uin_source(self) -> None:
        from zalo_analyzer.core.evidence.desktop_key import KeySearchResult

        self._set_ram(self._ram_image())
        calls: list[Path] = []

        def fake(ram, page=None, **kwargs):
            calls.append(Path(ram))
            return KeySearchResult(key=KEY, tried=2, candidates=5)

        with patch("zalo_analyzer.core.evidence.desktop_key.find_uin_in_memory", fake):
            self.page._find_from_ram()
            self.assertTrue(self._wait(lambda: self.page.uin_edit.text() == KEY), self.page.key_lbl.text())
        self.assertEqual(calls, [self.base / "mem.raw"])
        self.assertTrue(self.page._uin_from_ram)
        self.assertTrue(self.page._key_ok)
        # Sửa tay khóa thì không còn coi là "tìm từ RAM" nữa.
        self.page.uin_edit.setText("f" * 32)
        self.assertFalse(self.page._uin_from_ram)
        self.assertEqual(self.page._uin_key, "")

    def test_find_progress_bar_accepts_large_ram_offsets(self) -> None:
        token = self.page._begin_find("Đang dò khóa…")
        self.assertIsNotNone(token)
        self.assertFalse(self.page.find_progress.isHidden())
        # Ảnh RAM 16 GB: offset vượt int 32 bit, Qt cũ gây OverflowError và làm hỏng lần dò.
        self.page._signals.progress.emit(token, 5_000_000_000, 16_000_000_000)
        self.assertTrue(self._wait(lambda: self.page.find_progress.value() == 31),
                        str(self.page.find_progress.value()))
        self.assertIn("GB", self.page.key_lbl.text())
        self.page._on_found(token, None, "lỗi thử")
        self.assertTrue(self.page.find_progress.isHidden())

    def test_find_scan_progress_shows_bytes_then_eta(self) -> None:
        token = self.page._begin_find("Đang quét toàn bộ ảnh ổ cứng…")
        self.assertIsNotNone(token)
        assert token is not None
        # Chưa biết tổng số khóa: thanh chạy (0..0) thay vì đứng ở 0% như trước.
        self.assertEqual(self.page.find_progress.maximum(), 0)
        self.page._signals.scan_progress.emit(token, 12 * 1024 ** 3, 5857, "C:/pagefile.sys")
        self.assertTrue(self._wait(lambda: "5,857 ứng viên" in self.page.key_lbl.text()),
                        self.page.key_lbl.text())
        self.assertIn("12.00 GB", self.page.key_lbl.text())
        self.assertIn("pagefile.sys", self.page.key_lbl.text())
        self.page._find_started = time.monotonic() - 10
        self.page._signals.progress.emit(token, 1000, 5857)
        self.assertTrue(self._wait(lambda: self.page.find_progress.maximum() == 100))
        self.assertTrue(self._wait(lambda: "còn" in self.page.key_lbl.text()), self.page.key_lbl.text())
        self.assertEqual(self.page.find_progress.value(), 17)
        self.page._on_found(token, None, "lỗi thử")

    def test_all_candidates_tried_message_points_to_ram_scan(self) -> None:
        from zalo_analyzer.core.evidence.desktop_key import KeySearchResult

        token = self.page._begin_find("Đang quét toàn bộ ảnh ổ cứng…")
        assert token is not None
        self.page._on_found(token, KeySearchResult(tried=5857, candidates=5857), None)
        self.assertIn("5857/5857", self.page.key_lbl.text())
        self.assertIn("ảnh RAM", self.page.key_lbl.text())

    # -------------------------------------------------- tái dựng tiến trình
    def test_ram_scan_progress_bar_tracks_bytes(self) -> None:
        from zalo_analyzer.core.evidence.ram_processes import ProcessScan

        token = self.page._ram_proc_token
        self.page._on_proc_progress(token + 1, 5_000_000_000, 16_000_000_000)  # token cũ: bỏ qua
        self.assertEqual(self.page.proc_progress.value(), 0)
        self.page._on_proc_progress(token, 8_000_000_000, 16_000_000_000)
        self.assertEqual(self.page.proc_progress.value(), 50)
        self.assertIn("GB", self.page.proc_progress.format())
        self.page._on_ram_processes(token, ProcessScan(notes=["không thấy"]), None)
        self.assertTrue(self.page.proc_progress.isHidden())
        self.assertFalse(self.page.btn_view_procs.isEnabled())
        self.assertIn("không thấy", self.page.ram_lbl.text())

    def test_ram_scan_errors_and_empty_results_are_explained(self) -> None:
        from zalo_analyzer.core.evidence.ram_processes import ProcessScan

        token = self.page._ram_proc_token
        self.page._on_ram_processes(token, None, "lỗi đọc ảnh")
        self.assertIn("Dựng lại tiến trình lỗi", self.page.ram_lbl.text())
        self.page._on_ram_processes(token, None, None)
        self.assertIn("Không có kết quả", self.page.ram_lbl.text())
        scan = ProcessScan(notes=["Đã thấy 0 chuỗi 'Proc' trong ảnh"])
        self.page._on_ram_processes(token, scan, None)
        self.assertIn("Đã thấy 0 chuỗi", self.page.ram_lbl.text())
        self.assertFalse(self.page.btn_view_procs.isEnabled())
        # Bấm xem bảng khi chưa có kết quả thì phải hướng dẫn lại.
        self.page._open_process_dialog()
        self.assertIn("Chưa có bảng tiến trình", self.page.ram_lbl.text())

    def test_rebuild_ram_processes_opens_table(self) -> None:
        from zalo_analyzer.qt.presentation.dialogs import ram_processes as dialog_mod

        self._inspect_disk(self._zalo_tree())
        self._set_ram(self._ram_image())
        seen: dict[str, object] = {}

        class FakeDialog:
            def __init__(self, scan, image_name="", parent=None, tz_hours=7.0, **kwargs) -> None:
                seen["scan"] = scan
                seen["name"] = image_name
                seen["tz"] = tz_hours
                seen["context"] = kwargs.get("context")
                seen["find_key"] = kwargs.get("on_find_key")

            def exec(self) -> int:
                return 0

        with patch.object(dialog_mod, "RamProcessDialog", FakeDialog):
            self.page._scan_ram_processes()
            self.assertTrue(self._wait(lambda: "scan" in seen), self.page.ram_lbl.text())
        self.assertEqual(seen["name"], "mem.raw")
        self.assertEqual(seen["tz"], float(self.ctx.tz_hours))
        self.assertEqual([(p.pid, p.name) for p in seen["scan"].processes],
                         [(4, "System"), (812, "Zalo.exe"), (1204, "ZaloHelper.exe")])
        self.assertIn("3 tiến trình", self.page.ram_lbl.text())
        self.assertIn("liên hệ dữ liệu Zalo", self.page.ram_lbl.text())
        self.assertTrue(self.page.btn_ram_procs.isEnabled())
        # Bảng tiến trình phải mang theo bối cảnh Zalo trên ổ cứng để đối chiếu (mục đích điều tra).
        context = seen["context"]
        self.assertEqual(context.accounts, ("1",))
        self.assertEqual(context.disk_label, "ZaloData")
        self.assertIsNotNone(seen["find_key"])

    def test_view_process_button_reopens_results(self) -> None:
        from zalo_analyzer.qt.presentation.dialogs import ram_processes as dialog_mod

        self._set_ram(self._ram_image())
        self.assertTrue(self.page.btn_view_procs.isEnabled() is False)
        opened: list[object] = []

        class FakeDialog:
            def __init__(self, scan, image_name="", parent=None, tz_hours=7.0, **kwargs) -> None:
                opened.append(scan)

            def exec(self) -> int:
                return 0

        with patch.object(dialog_mod, "RamProcessDialog", FakeDialog):
            self.page._scan_ram_processes()
            self.assertTrue(self._wait(lambda: len(opened) == 1), self.page.ram_lbl.text())
            self.assertTrue(self.page.btn_view_procs.isEnabled())
            self.assertFalse(self.page.proc_progress.isVisibleTo(self.page))
            self.page._open_process_dialog()
        self.assertEqual(len(opened), 2)
        self.assertEqual(len(opened[1].processes), 3)
        # Đổi ảnh RAM khác thì kết quả cũ không còn dùng được.
        self._set_ram(self.base / "other.raw")
        self.assertFalse(self.page.btn_view_procs.isEnabled())
        self.assertIsNone(self.page._last_scan)

    # --------------------------------------------------------- bảng tiến trình
    def test_ram_process_dialog_lists_rows(self) -> None:
        from zalo_analyzer.core.evidence.ram_processes import ProcessScan, scan_processes
        from zalo_analyzer.qt.presentation.dialogs.ram_processes import RamProcessDialog

        scan = scan_processes(self._ram_image())
        dialog = RamProcessDialog(scan, "mem.raw")
        try:
            self.assertEqual(dialog.table.rowCount(), 3)
            self.assertEqual(dialog.table.item(1, 0).text(), "812")
            self.assertEqual(dialog.table.item(1, 1).text(), "612")
            self.assertEqual(dialog.table.item(1, 2).text(), "Zalo.exe")
            self.assertIn("0x", dialog.table.item(1, 4).text())
            self.assertIn("Khởi tạo (", dialog.table.horizontalHeaderItem(3).text())
            self.assertIn("Zalo.exe", dialog._payload())
            self.assertIn("2 tiến trình Zalo", dialog.link_lbl.text())
        finally:
            dialog.close()
            dialog.deleteLater()
            self.app.processEvents()

        empty = RamProcessDialog(ProcessScan(), "")
        try:
            self.assertEqual(empty.table.rowCount(), 0)
            self.assertFalse(empty.chk_zalo.isEnabled())
        finally:
            empty.close()
            empty.deleteLater()
            self.app.processEvents()

    def test_ram_dialog_links_zalo_processes_to_disk_evidence(self) -> None:
        from zalo_analyzer.core.evidence.ram_processes import scan_processes
        from zalo_analyzer.qt.presentation.dialogs.ram_processes import RamProcessDialog, ZaloContext

        scan = scan_processes(self._ram_image())
        calls: list[str] = []
        dialog = RamProcessDialog(
            scan, "mem.raw",
            context=ZaloContext(accounts=("1", "2"), uin=KEY, uin_from_ram=True, disk_label="disk.E01"),
            on_find_key=lambda: calls.append("find"))
        try:
            text = dialog.link_lbl.text()
            self.assertIn("2 tiến trình Zalo", text)
            self.assertIn("Zalo.exe (PID 812, cha 612)", text)
            self.assertIn("2 tài khoản (UID 1, 2)", text)
            self.assertIn("trong disk.E01", text)
            self.assertIn("tìm trong ảnh RAM", text)
            self.assertIn("Kết luận", text)
            self.assertEqual(dialog.table.item(1, 5).text(), "Zalo — tiến trình chính")
            self.assertEqual(dialog.table.item(2, 5).text(), "Zalo — tiến trình phụ")
            self.assertEqual(dialog.table.item(0, 5).text(), "—")
            # Lọc chỉ còn tiến trình Zalo để đối chiếu nhanh với dữ liệu trên ổ cứng.
            self.assertTrue(dialog.chk_zalo.isEnabled())
            dialog.chk_zalo.setChecked(True)
            self.assertTrue(dialog.table.isRowHidden(0))
            self.assertFalse(dialog.table.isRowHidden(1))
            self.assertNotIn("System", dialog._payload())
            self.assertIn("ZaloHelper.exe", dialog._payload())
            dialog.btn_find_key.click()
            self.assertEqual(calls, ["find"])
        finally:
            dialog.close()
            dialog.deleteLater()
            self.app.processEvents()

        bare = RamProcessDialog(scan, "mem.raw", context=ZaloContext())
        try:
            self.assertIn("Chưa chọn ảnh ổ cứng", bare.link_lbl.text())
            self.assertFalse(bare.btn_find_key.isEnabled())
        finally:
            bare.close()
            bare.deleteLater()
            self.app.processEvents()

    # ------------------------------------------------------------ phân tích
    def test_analyze_enabled_by_key_format_without_check(self) -> None:
        """Chỉ cần điền UIN đúng định dạng là bấm được Phân tích, không phải Kiểm tra khóa trước."""
        self._inspect_disk(self._zalo_tree())
        self.assertFalse(self.page.btn_analyze.isEnabled())
        self.page.uin_edit.setText("xyz")
        self.app.processEvents()
        self.assertFalse(self.page.btn_analyze.isEnabled())
        self.assertIn("32 ký tự hex", self.page.key_lbl.text())
        self.page.uin_edit.setText(KEY)
        self.app.processEvents()
        self.assertTrue(self.page.btn_analyze.isEnabled())
        self.assertIn("đúng định dạng", self.page.key_lbl.text())

    def test_key_filled_before_disk_choice_stays_usable(self) -> None:
        self.page.uin_edit.setText(KEY)
        self.app.processEvents()
        self._inspect_disk(self._zalo_tree())
        self.assertTrue(self.page.btn_analyze.isEnabled())

    def test_analyze_requires_valid_uin(self) -> None:
        self.page._start()
        self.page._disk_path = self.base / "disk.raw"
        self.page._start()
        self.assertIn("UIN phải là chuỗi 32 ký tự hex", self.page.log_view.toPlainText())
        self.page.uin_edit.setText(KEY)
        self.page.case_edit.setText("vụ án A")
        self.page._start()
        self.assertEqual(len(self.requests), 1)
        request = self.requests[0]
        self.assertEqual(request.desktop_uin, KEY)
        self.assertEqual(str(request.source), str(self.base / "disk.raw"))
        self.assertEqual(request.case_name, "vụ án A")
        self.assertTrue(request.recover)

    def test_navigation_lists_desktop_page(self) -> None:
        from zalo_analyzer.qt.presentation.navigation import NAV_ITEMS

        self.assertIn("desktop", [item.key for item in NAV_ITEMS])
