"""Test đăng nhập Firebase (không gọi mạng) và lưu phiên giữa các lần chạy."""
from __future__ import annotations

import unittest
from pathlib import Path

from zalo_analyzer.qt.domain.auth_entities import UserAccount
from zalo_analyzer.qt.domain.protocols import AuthError
from zalo_analyzer.qt.infrastructure.auth_service import (
    AuthService,
    InMemoryAccountStore,
    SettingsAccountStore,
)
from zalo_analyzer.qt.infrastructure.settings_store import InMemorySettingsStore


class _FakeGateway:
    """Giả lập Firebase: không gọi mạng, trả dữ liệu như Identity Toolkit."""

    configured = True
    config_error = ""

    def __init__(self) -> None:
        self.calls: list[tuple[str, str, str]] = []
        self.fail_with: str | None = None
        self.refresh_ok = True

    def _reply(self, email: str) -> dict:
        return {
            "localId": "uid-1",
            "email": email,
            "idToken": "id-token",
            "refreshToken": "refresh-token",
            "expiresIn": "3600",
            "emailVerified": True,
        }

    def sign_in(self, email: str, password: str) -> dict:
        self.calls.append(("sign_in", email, password))
        if self.fail_with:
            raise AuthError(self.fail_with)
        return self._reply(email)

    def register(self, email: str, password: str) -> dict:
        self.calls.append(("register", email, password))
        if self.fail_with:
            raise AuthError(self.fail_with)
        return self._reply(email)

    def refresh(self, refresh_token: str) -> dict:
        if not self.refresh_ok:
            raise AuthError("Phiên đã hết hạn")
        return {"id_token": "id-token-2", "refresh_token": refresh_token,
                "expires_in": "3600", "user_id": "uid-1"}


class AuthServiceTest(unittest.TestCase):
    def setUp(self) -> None:
        self.gateway = _FakeGateway()
        self.store = InMemoryAccountStore()
        self.now = 1_000_000.0
        self.auth = AuthService(self.store, gateway=self.gateway,
                                clock=lambda: self.now)

    def test_signed_out_by_default(self) -> None:
        self.assertFalse(self.auth.signed_in)
        self.assertEqual(self.auth.email, "")

    def test_sign_in_saves_session(self) -> None:
        account = self.auth.sign_in("an@example.com", "matkhau")
        self.assertEqual(account.email, "an@example.com")
        self.assertTrue(self.auth.signed_in)
        self.assertEqual(self.auth.email, "an@example.com")
        self.assertEqual(self.store.load().email, "an@example.com")
        self.assertEqual(self.gateway.calls, [("sign_in", "an@example.com", "matkhau")])

    def test_sign_in_error_is_reported(self) -> None:
        self.gateway.fail_with = "Sai mật khẩu"
        with self.assertRaises(AuthError):
            self.auth.sign_in("an@example.com", "sai")
        self.assertFalse(self.auth.signed_in)

    def test_sign_in_requires_email_and_password(self) -> None:
        with self.assertRaises(AuthError):
            self.auth.sign_in("", "x")
        with self.assertRaises(AuthError):
            self.auth.sign_in("an@example.com", "")

    def test_register_checks_password_length(self) -> None:
        with self.assertRaises(AuthError):
            self.auth.register("an@example.com", "123")
        self.auth.register("an@example.com", "123456")
        self.assertTrue(self.auth.signed_in)

    def test_sign_out_clears_session(self) -> None:
        self.auth.sign_in("an@example.com", "matkhau")
        self.auth.sign_out()
        self.assertFalse(self.auth.signed_in)
        self.assertIsNone(self.store.load())

    def test_expired_token_is_not_signed_in(self) -> None:
        self.auth.sign_in("an@example.com", "matkhau")
        self.now += 3700  # quá hạn 1 giờ
        self.assertFalse(self.auth.signed_in)

    def test_restore_refreshes_expired_session(self) -> None:
        self.auth.sign_in("an@example.com", "matkhau")
        self.now += 3700
        self.assertTrue(self.auth.restore())
        self.assertTrue(self.auth.signed_in)
        self.assertEqual(self.auth.current().id_token, "id-token-2")

    def test_restore_gives_up_when_refresh_fails(self) -> None:
        self.auth.sign_in("an@example.com", "matkhau")
        self.now += 3700
        self.gateway.refresh_ok = False
        self.assertFalse(self.auth.restore())
        self.assertFalse(self.auth.signed_in)

    def test_has_saved_session(self) -> None:
        self.assertFalse(self.auth.has_saved_session())
        self.auth.sign_in("an@example.com", "matkhau")
        self.assertTrue(self.auth.has_saved_session())
        self.auth.sign_out()
        self.assertFalse(self.auth.has_saved_session())

    def test_not_configured_gateway_blocks_login(self) -> None:
        class _Broken(_FakeGateway):
            configured = False
            config_error = "Chưa điền apiKey trong config/firebase_config.json"
        auth = AuthService(InMemoryAccountStore(), gateway=_Broken())
        self.assertFalse(auth.is_configured())
        self.assertIn("apiKey", auth.config_hint())


class RequestUserTest(unittest.TestCase):
    """Yêu cầu xuất / báo cáo mang theo email người thao tác."""

    def test_export_request_has_user(self) -> None:
        from zalo_analyzer.qt.domain.entities import ExportRequest
        req = ExportRequest(case_path=Path("a.sqlite"), dest=Path("out"),
                            fmt="xlsx", dataset="messages")
        self.assertEqual(req.user, "")
        self.assertEqual(ExportRequest(case_path=Path("a.sqlite"),
                                       dest=Path("out"), fmt="xlsx",
                                       dataset="messages",
                                       user="an@example.com").user,
                         "an@example.com")

    def test_report_request_has_user(self) -> None:
        from zalo_analyzer.qt.domain.entities import ReportRequest
        req = ReportRequest(case_path=Path("a.sqlite"), output=Path("out.docx"))
        self.assertEqual(req.user, "")


class SettingsAccountStoreTest(unittest.TestCase):
    def test_roundtrip(self) -> None:
        settings = InMemorySettingsStore()
        store = SettingsAccountStore(settings)
        self.assertIsNone(store.load())
        account = UserAccount(uid="u1", email="an@example.com",
                              refresh_token="r", id_token="i",
                              expires_at=1234.0, display_name="An")
        store.save(account)
        loaded = store.load()
        self.assertEqual(loaded.email, "an@example.com")
        self.assertEqual(loaded.id_token, "i")
        self.assertEqual(loaded.expires_at, 1234.0)
        store.clear()
        self.assertIsNone(store.load())


if __name__ == "__main__":
    unittest.main()
