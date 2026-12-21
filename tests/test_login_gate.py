"""Test cổng đăng nhập trước khi xuất dữ liệu và trang Cài đặt mới."""
from __future__ import annotations

import os
import tempfile
import unittest
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

try:
    from PySide6.QtCore import QObject, Signal
    from PySide6.QtWidgets import QApplication
except ImportError:  # pragma: no cover
    QApplication = None
    QObject = object


class _FakeAuth(QObject if QApplication is not None else object):
    """Thay AuthService: không gọi mạng, bật/tắt đăng nhập theo ý test."""

    if QApplication is not None:
        changed = Signal()

    def __init__(self, email: str = "") -> None:
        super().__init__()
        self.email = email
        self._signed = bool(email)
        self.signouts = 0
        self.logins = 0
        self._saved = ""

    @property
    def signed_in(self) -> bool:
        return self._signed

    def current(self):
        if not self._signed:
            return None
        from zalo_analyzer.qt.domain.auth_entities import UserAccount
        return UserAccount(uid="uid-1", email=self.email,
                           refresh_token="refresh", id_token="id",
                           expires_at=9_999_999_999.0, display_name="",
                           email_verified=True, last_login="")

    def is_configured(self) -> bool:
        return True

    def config_hint(self) -> str:
        return ""

    def set_signed(self, email: str) -> None:
        self.email = email
        self._signed = bool(email)
        self.logins += 1
        self.changed.emit()

    def has_saved_session(self) -> bool:
        return bool(self._saved)

    def restore(self) -> bool:
        if not self._saved:
            return False
        self.set_signed(self._saved)
        return True

    def sign_out(self) -> None:
        self.signouts += 1
        self.email = ""
        self._signed = False
        self.changed.emit()


class _FakeDialog:
    def __init__(self, accepted: bool, auth: _FakeAuth, email: str = "") -> None:
        self.accepted = accepted
        self._auth = auth
        self._email = email
        self.reasons: list[str] = []

    def exec(self) -> int:
        if self.accepted:
            self._auth.set_signed(self._email)
        return 1 if self.accepted else 0


@unittest.skipUnless(QApplication is not None, "chưa cài PySide6")
class LoginGateTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self) -> None:
        from zalo_analyzer.qt.context import (
            AppContext,
            _paths_for,
        )
        from zalo_analyzer.qt.infrastructure.settings_store import (
            InMemorySettingsStore,
        )
        from zalo_analyzer.qt.presentation.main_window import MainWindow

        self._tmp = tempfile.TemporaryDirectory()
        self.ctx = AppContext(paths=_paths_for(Path(self._tmp.name)),
                              settings=InMemorySettingsStore())
        self.auth = _FakeAuth()
        self.ctx.auth = self.auth
        self.window = MainWindow(self.ctx)
        self.window.show()
        self.app.processEvents()

    def tearDown(self) -> None:
        self.window.close()
        self.window.deleteLater()
        self._tmp.cleanup()
        self.app.processEvents()

    def test_export_is_blocked_when_login_cancelled(self) -> None:
        self.window._login_dialog = lambda reason: _FakeDialog(False, self.auth)
        self.assertFalse(self.window._require_export_auth())
        self.assertFalse(self.ctx.auth.signed_in)
        self.assertEqual(self.window.header.account_btn.text(), "Đăng nhập")

    def test_export_allowed_after_successful_login(self) -> None:
        self.window._login_dialog = lambda reason: _FakeDialog(
            True, self.auth, "an@example.com")
        self.assertTrue(self.window._require_export_auth())
        self.assertEqual(self.ctx.auth.email, "an@example.com")
        self.assertEqual(self.window.header.account_btn.text(), "an")
        self.assertIn("Đang đăng nhập", self.window.header.account_btn.toolTip())

    def test_explorer_export_returns_before_dialog(self) -> None:
        from zalo_analyzer.qt.presentation.pages.explorer import page as explorer_page

        opened: list[str] = []

        class _NoExport:
            def __init__(self, *a, **k):
                opened.append("dialog")

            def exec(self):
                opened.append("exec")
                return 0

        self.window.page_data._case = Path("dummy.sqlite")
        self.window.page_data.require_auth = self.window._require_export_auth
        self.window._login_dialog = lambda reason: _FakeDialog(False, self.auth)
        original = explorer_page.ExportDialog
        explorer_page.ExportDialog = _NoExport
        try:
            self.window.page_data._export_current()
        finally:
            explorer_page.ExportDialog = original
        self.assertEqual(opened, [], "chưa đăng nhập thì không mở hộp thoại xuất")

    def test_reports_returns_before_starting_job(self) -> None:
        self.window._login_dialog = lambda reason: _FakeDialog(False, self.auth)
        self.window.page_reports.require_auth = self.window._require_export_auth
        started: list[object] = []
        self.ctx.use_report.execute = lambda *a, **k: started.append(a)
        self.window.page_reports._run()
        self.assertEqual(started, [], "chưa đăng nhập thì không chạy job báo cáo")

    def test_login_reason_is_export(self) -> None:
        reasons: list[str] = []

        def factory(reason: str):
            reasons.append(reason)
            return _FakeDialog(False, self.auth)

        self.window._login_dialog = factory
        self.window.header.account_btn.click()
        self.app.processEvents()
        self.assertEqual(reasons, ["export"])

    def test_sign_out_from_header_updates_ui(self) -> None:
        self.auth.set_signed("binh@example.com")
        self.app.processEvents()
        self.assertEqual(self.window.header.account_btn.text(), "binh")
        self.window._sign_out()
        self.app.processEvents()
        self.assertEqual(self.auth.signouts, 1)
        self.assertEqual(self.window.header.account_btn.text(), "Đăng nhập")
        self.assertEqual(self.window.page_settings.account_lbl.text(),
                         "Chưa đăng nhập")

    def test_restore_session_signs_in(self) -> None:
        import time

        self.auth._saved = "restore@example.com"
        self.window._restore_session()
        # Khôi phục phiên chạy trên luồng nền: chờ tối đa 5 giây.
        deadline = time.monotonic() + 5.0
        while not self.ctx.auth.signed_in and time.monotonic() < deadline:
            self.app.processEvents()
            time.sleep(0.01)
        self.app.processEvents()
        self.assertTrue(self.ctx.auth.signed_in)
        self.assertEqual(self.window.header.account_btn.text(), "restore")
        self.assertFalse(self.window.page_reports.btn_run.toolTip().endswith("cần đăng nhập"))

    def test_extract_page_removed(self) -> None:
        self.assertNotIn("extract", self.window._pages)


@unittest.skipUnless(QApplication is not None, "chưa cài PySide6")
class SettingsPageTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self) -> None:
        from zalo_analyzer.qt.context import (
            AppContext,
            _paths_for,
        )
        from zalo_analyzer.qt.infrastructure.settings_store import (
            InMemorySettingsStore,
        )
        from zalo_analyzer.qt.presentation.pages import SettingsPage

        self._tmp = tempfile.TemporaryDirectory()
        self.store = InMemorySettingsStore()
        self.ctx = AppContext(paths=_paths_for(Path(self._tmp.name)),
                              settings=self.store)
        self.auth = _FakeAuth()
        self.ctx.auth = self.auth
        self.page = SettingsPage(self.ctx)
        self.page.show()
        self.app.processEvents()

    def tearDown(self) -> None:
        self.page.close()
        self.page.deleteLater()
        self._tmp.cleanup()
        self.app.processEvents()

    def test_account_panel_follows_login_state(self) -> None:
        self.page.refresh_account()
        self.assertEqual(self.page.account_lbl.text(), "Chưa đăng nhập")
        self.assertTrue(self.page.btn_login.isVisible()
                        or not self.page.btn_login.isHidden())
        self.auth.set_signed("chi@example.com")
        self.page.refresh_account()
        self.assertEqual(self.page.account_lbl.text(), "chi@example.com")
        self.assertTrue(self.page.btn_login.isHidden())
        self.assertFalse(self.page.btn_logout.isHidden())
        self.assertEqual(self.page.avatar_lbl.text(), "C")

    def test_login_signal(self) -> None:
        fired: list[str] = []
        self.page.loginRequested.connect(lambda: fired.append("login"))
        self.page.btn_login.click()
        self.assertEqual(fired, ["login"])

    def test_timezone_preset_saves_immediately(self) -> None:
        index = None
        for i in range(self.page.tz_box.count()):
            if abs(float(self.page.tz_box.itemData(i)) - 8.0) < 0.01:
                index = i
        self.assertIsNotNone(index)
        self.page.tz_box.setCurrentIndex(index)
        self.app.processEvents()
        self.assertEqual(self.ctx.tz_hours, 8.0)
        self.assertEqual(float(self.store.get("tz_hours")), 8.0)
        self.assertIn("UTC+8", self.page.clock_lbl.text())
        self.assertIn("Đã lưu", self.page.banner.text())

    def test_custom_timezone_shows_spin(self) -> None:
        self.page.tz_box.setCurrentIndex(self.page.tz_box.count() - 1)
        self.app.processEvents()
        self.assertFalse(self.page.tz_spin.isHidden())
        self.page.tz_spin.setValue(5.5)
        self.app.processEvents()
        self.assertEqual(self.ctx.tz_hours, 5.5)

    def test_theme_radio_applies_and_saves(self) -> None:
        self.page.radio_dark.setChecked(True)
        self.app.processEvents()
        self.assertEqual(self.ctx.theme, "dark")
        self.assertEqual(self.store.get("theme"), "dark")
        self.assertIn("Tối", self.page.theme_note.text())
        self.page.radio_light.setChecked(True)
        self.app.processEvents()
        self.assertEqual(self.ctx.theme, "light")

    def test_restore_defaults(self) -> None:
        self.page.radio_dark.setChecked(True)
        self.page._sync_tz_controls(9.0)
        self.page._apply_tz(9.0)
        self.page._restore_defaults()
        self.app.processEvents()
        self.assertEqual(self.ctx.theme, "light")
        self.assertEqual(self.ctx.tz_hours, 7.0)


@unittest.skipUnless(QApplication is not None, "chưa cài PySide6")
class LoginDialogTest(unittest.TestCase):
    """Hộp thoại đăng nhập: kiểm tra trạng thái và luồng đăng nhập nền."""

    @classmethod
    def setUpClass(cls) -> None:
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self) -> None:
        from tests.test_auth_service import _FakeGateway
        from zalo_analyzer.qt.infrastructure.auth_service import (
            AuthService,
            InMemoryAccountStore,
        )
        from zalo_analyzer.qt.presentation.dialogs import LoginDialog

        self.gateway = _FakeGateway()
        self.auth = AuthService(InMemoryAccountStore(), gateway=self.gateway)
        self.dialog = LoginDialog(self.auth, "export")
        self.dialog.show()
        self.app.processEvents()

    def tearDown(self) -> None:
        self.dialog.close()
        self.dialog.deleteLater()
        self.app.processEvents()

    def test_reason_text_for_export(self) -> None:
        self.assertIn("Word", self.dialog.reason_lbl.text())

    def test_submit_requires_valid_email(self) -> None:
        self.dialog.email_edit.setText("khong-co-a-cong")
        self.dialog._submit()
        self.assertIn("email hợp lệ", self.dialog.status_lbl.text())
        self.assertEqual(self.gateway.calls, [])

    def test_submit_requires_password(self) -> None:
        self.dialog.email_edit.setText("an@example.com")
        self.dialog._submit()
        self.assertIn("mật khẩu", self.dialog.status_lbl.text().lower())
        self.assertEqual(self.gateway.calls, [])

    def test_register_mode_needs_matching_confirm(self) -> None:
        self.dialog._toggle_mode()
        self.assertTrue(self.dialog.register_mode)
        self.assertFalse(self.dialog.confirm_edit.isHidden())
        self.dialog.email_edit.setText("an@example.com")
        self.dialog.pass_edit.setText("matkhau1")
        self.dialog.confirm_edit.setText("matkhau2")
        self.dialog._submit()
        self.assertIn("không khớp", self.dialog.status_lbl.text())
        self.assertEqual(self.gateway.calls, [])

    def test_successful_login_fills_account(self) -> None:
        from PySide6.QtCore import QEventLoop, QTimer

        self.dialog.email_edit.setText("an@example.com")
        self.dialog.pass_edit.setText("matkhau1")
        loop = QEventLoop()
        self.dialog.accepted.connect(loop.quit)
        QTimer.singleShot(5000, loop.quit)
        self.dialog._submit()
        loop.exec()
        self.assertIsNotNone(self.dialog.account)
        self.assertEqual(self.dialog.account.email, "an@example.com")
        self.assertEqual(self.dialog.result(), int(self.dialog.DialogCode.Accepted))
        self.assertTrue(self.auth.signed_in)

    def test_failed_login_shows_error(self) -> None:
        from PySide6.QtCore import QEventLoop, QTimer

        self.gateway.fail_with = "Sai mật khẩu"
        self.dialog.email_edit.setText("an@example.com")
        self.dialog.pass_edit.setText("sai-mat-khau")
        loop = QEventLoop()
        self.dialog.status_lbl.setText("")
        QTimer.singleShot(5000, loop.quit)
        self.dialog._submit()
        self.dialog._worker.failed.connect(loop.quit)
        loop.exec()
        self.assertIn("Sai mật khẩu", self.dialog.status_lbl.text())
        self.assertTrue(self.dialog.btn_submit.isEnabled())

    def test_unconfigured_gateway_disables_submit(self) -> None:
        from tests.test_auth_service import _FakeGateway
        from zalo_analyzer.qt.infrastructure.auth_service import (
            AuthService,
            InMemoryAccountStore,
        )
        from zalo_analyzer.qt.presentation.dialogs import LoginDialog

        broken = _FakeGateway()
        broken.configured = False
        broken.config_error = "thiếu apiKey"
        dialog = LoginDialog(AuthService(InMemoryAccountStore(), gateway=broken))
        dialog.show()
        self.app.processEvents()
        self.assertFalse(dialog.btn_submit.isEnabled())
        self.assertIn("apiKey", dialog.status_lbl.text())
        dialog.close()


if __name__ == "__main__":  # pragma: no cover
    unittest.main()
