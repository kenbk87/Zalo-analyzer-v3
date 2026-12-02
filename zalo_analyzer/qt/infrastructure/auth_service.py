"""Đăng nhập Firebase (REST Identity Toolkit) và lưu phiên giữa các lần chạy.

Chỉ dùng thư viện chuẩn (urllib) — giống bản Tkinter trước đây, nên không phát
sinh phụ thuộc mới. Tách làm hai phần:

- FirebaseGateway: gọi thẳng API của Google, không biết gì về UI/ổ đĩa.
- AuthService: cổng đăng nhập của ứng dụng, giữ tài khoản hiện tại, phát tín
  hiệu "changed" để giao diện cập nhật.
- SettingsAccountStore: lưu email/token/uid vào QSettings để lần chạy sau không
  phải đăng nhập lại (token hết hạn thì tự làm mới bằng refresh token).

Cấu hình đọc từ config/firebase_config.json (chỉ cần trường "apiKey").
"""
from __future__ import annotations

import json
import time
import urllib.error
import urllib.parse
import urllib.request
from datetime import datetime, timezone
from pathlib import Path
from typing import Callable

from PySide6.QtCore import QObject, Signal

from zalo_analyzer.config.constants import FIREBASE_CONFIG_FILE

from ..domain.auth_entities import UserAccount
from ..domain.protocols import AccountStore, AuthError, SettingsStore

__all__ = [
    "AuthService", "AuthError", "FirebaseGateway",
    "InMemoryAccountStore", "SettingsAccountStore",
]

_IDENTITY = "https://identitytoolkit.googleapis.com/v1/accounts:"
_REFRESH = "https://securetoken.googleapis.com/v1/token"

_MESSAGES = {
    "EMAIL_NOT_FOUND": "Email không tồn tại",
    "INVALID_PASSWORD": "Sai mật khẩu",
    "INVALID_LOGIN_CREDENTIALS": "Email hoặc mật khẩu không đúng",
    "INVALID_EMAIL": "Email không hợp lệ",
    "MISSING_PASSWORD": "Chưa nhập mật khẩu",
    "USER_DISABLED": "Tài khoản đã bị khóa",
    "EMAIL_EXISTS": "Email này đã được đăng ký",
    "WEAK_PASSWORD": "Mật khẩu quá yếu (tối thiểu 6 ký tự)",
    "PASSWORD_DOES_NOT_MEET_REQUIREMENTS": "Mật khẩu chưa đủ mạnh",
    "TOO_MANY_ATTEMPTS_TRY_LATER": "Thử quá nhiều lần, hãy đợi rồi thử lại",
    "OPERATION_NOT_ALLOWED": "Dự án Firebase chưa bật đăng nhập bằng email/mật khẩu",
    "QUOTA_EXCEEDED": "Tạm thời quá tải, thử lại sau ít phút",
}


def _now() -> float:
    return datetime.now(timezone.utc).timestamp()


def _iso_now() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


class FirebaseGateway:
    """Gọi Firebase Authentication qua REST; ném AuthError với thông điệp tiếng Việt."""

    def __init__(self, config_file: Path | str = FIREBASE_CONFIG_FILE,
                 timeout: float = 20.0) -> None:
        self.config_file = Path(config_file)
        self.timeout = timeout
        self._api_key = ""
        self._config_error = ""
        self._load_config()

    # ------------------------------------------------------------ config
    def _load_config(self) -> None:
        if not self.config_file.is_file():
            self._config_error = (
                "Thiếu cấu hình Firebase. Hãy chép config/firebase_config.example.json "
                "thành config/firebase_config.json và điền apiKey."
            )
            return
        try:
            data = json.loads(self.config_file.read_text(encoding="utf-8"))
        except (OSError, ValueError) as exc:
            self._config_error = f"Không đọc được cấu hình Firebase: {exc}"
            return
        key = str(data.get("apiKey") or "").strip()
        if not key or key == "YOUR_API_KEY":
            self._config_error = "Chưa điền apiKey trong config/firebase_config.json"
            return
        self._api_key = key

    @property
    def configured(self) -> bool:
        return bool(self._api_key)

    @property
    def config_error(self) -> str:
        return self._config_error

    # ------------------------------------------------------------ calls
    def _post(self, url: str, payload: dict) -> dict:
        if not self.configured:
            raise AuthError(self._config_error or "Chưa cấu hình Firebase")
        body = json.dumps(payload).encode("utf-8")
        req = urllib.request.Request(
            url, data=body, headers={"Content-Type": "application/json"})
        try:
            with urllib.request.urlopen(req, timeout=self.timeout) as resp:
                return json.loads(resp.read().decode("utf-8"))
        except urllib.error.HTTPError as exc:
            raise AuthError(self._message(exc)) from exc
        except (urllib.error.URLError, TimeoutError, OSError) as exc:
            raise AuthError("Không kết nối được tới máy chủ đăng nhập. "
                            "Kiểm tra mạng rồi thử lại.") from exc
        except ValueError as exc:
            raise AuthError("Máy chủ đăng nhập trả về dữ liệu không hợp lệ") from exc

    @staticmethod
    def _message(exc: urllib.error.HTTPError) -> str:
        try:
            code = json.loads(exc.read().decode("utf-8"))
            code = str(code["error"]["message"]).split(" ")[0]
        except (ValueError, KeyError, TypeError):
            return f"Đăng nhập thất bại (HTTP {exc.code})"
        return _MESSAGES.get(code, f"Đăng nhập thất bại ({code})")

    def _url(self, endpoint: str) -> str:
        return f"{_IDENTITY}{endpoint}?key={urllib.parse.quote(self._api_key)}"

    def sign_in(self, email: str, password: str) -> dict:
        return self._post(self._url("signInWithPassword"),
                          {"email": email, "password": password,
                           "returnSecureToken": True})

    def register(self, email: str, password: str) -> dict:
        return self._post(self._url("signUp"),
                          {"email": email, "password": password,
                           "returnSecureToken": True})

    def refresh(self, refresh_token: str) -> dict:
        url = f"{_REFRESH}?key={urllib.parse.quote(self._api_key)}"
        data = urllib.parse.urlencode({
            "grant_type": "refresh_token",
            "refresh_token": refresh_token,
        }).encode("utf-8")
        req = urllib.request.Request(
            url, data=data,
            headers={"Content-Type": "application/x-www-form-urlencoded"})
        try:
            with urllib.request.urlopen(req, timeout=self.timeout) as resp:
                return json.loads(resp.read().decode("utf-8"))
        except urllib.error.HTTPError as exc:
            raise AuthError(self._message(exc)) from exc
        except (urllib.error.URLError, TimeoutError, OSError) as exc:
            raise AuthError("Không làm mới được phiên đăng nhập") from exc


class SettingsAccountStore:
    """Lưu tài khoản vào QSettings (không lưu mật khẩu, chỉ token)."""

    KEYS = ("auth_uid", "auth_email", "auth_name", "auth_refresh",
            "auth_id_token", "auth_expires", "auth_login_at", "auth_verified")

    def __init__(self, settings: SettingsStore) -> None:
        self._settings = settings

    def load(self) -> UserAccount | None:
        get = self._settings.get
        email = get("auth_email", "").strip()
        token = get("auth_id_token", "").strip()
        if not email or not token:
            return None
        try:
            expires = float(get("auth_expires", "0") or 0)
        except (TypeError, ValueError):
            expires = 0.0
        return UserAccount(
            uid=get("auth_uid", ""),
            email=email,
            refresh_token=get("auth_refresh", ""),
            id_token=token,
            expires_at=expires,
            display_name=get("auth_name", ""),
            email_verified=get("auth_verified", "") == "1",
            last_login=get("auth_login_at", ""),
        )

    def save(self, account: UserAccount) -> None:
        self._settings.set("auth_uid", account.uid)
        self._settings.set("auth_email", account.email)
        self._settings.set("auth_name", account.display_name)
        self._settings.set("auth_refresh", account.refresh_token)
        self._settings.set("auth_id_token", account.id_token)
        self._settings.set("auth_expires", f"{account.expires_at:.0f}")
        self._settings.set("auth_verified", "1" if account.email_verified else "0")
        self._settings.set("auth_login_at", account.last_login or _iso_now())

    def clear(self) -> None:
        for key in self.KEYS:
            self._settings.set(key, "")


class InMemoryAccountStore:
    """Dùng cho test: giữ tài khoản trong bộ nhớ."""

    def __init__(self, account: UserAccount | None = None) -> None:
        self._account = account

    def load(self) -> UserAccount | None:
        return self._account

    def save(self, account: UserAccount) -> None:
        self._account = account

    def clear(self) -> None:
        self._account = None


class AuthService(QObject):
    """Cổng đăng nhập của ứng dụng.

    Giao diện gọi sign_in/register trong một luồng nền (mạng có thể chậm) rồi
    phát tín hiệu changed để mọi trang cập nhật trạng thái khóa xuất dữ liệu.
    """

    changed = Signal()

    def __init__(self, store: AccountStore, gateway: FirebaseGateway | None = None,
                 clock: Callable[[], float] = _now) -> None:
        super().__init__()
        self._store = store
        self._gateway = gateway or FirebaseGateway()
        self._clock = clock
        self._account: UserAccount | None = store.load()

    # ------------------------------------------------------------ state
    def is_configured(self) -> bool:
        return self._gateway.configured

    def config_hint(self) -> str:
        return self._gateway.config_error

    def current(self) -> UserAccount | None:
        return self._account

    @property
    def account(self) -> UserAccount | None:
        return self._account

    @property
    def email(self) -> str:
        return self._account.email if self._account else ""

    @property
    def signed_in(self) -> bool:
        account = self._account
        if account is None or not account.id_token:
            return False
        return account.expires_at - 60 > self._clock()

    def require_signed_in(self) -> None:
        if not self.signed_in:
            raise AuthError("Cần đăng nhập để xuất dữ liệu")

    # ------------------------------------------------------------ actions
    def sign_in(self, email: str, password: str) -> UserAccount:
        email = (email or "").strip()
        if not email or not password:
            raise AuthError("Nhập email và mật khẩu")
        return self._apply(self._gateway.sign_in(email, password))

    def register(self, email: str, password: str) -> UserAccount:
        email = (email or "").strip()
        if not email or not password:
            raise AuthError("Nhập email và mật khẩu")
        if len(password) < 6:
            raise AuthError("Mật khẩu phải có ít nhất 6 ký tự")
        return self._apply(self._gateway.register(email, password))

    def has_saved_session(self) -> bool:
        """Có phiên đã lưu (refresh token) để khôi phục khi mở ứng dụng?"""
        account = self._account
        return bool(account is not None and account.refresh_token)

    def restore(self) -> bool:
        """Làm mới phiên đã lưu (nếu còn refresh token). Trả về True nếu đã đăng nhập."""
        if self.signed_in:
            return True
        account = self._account
        if account is None or not account.refresh_token:
            return False
        try:
            data = self._gateway.refresh(account.refresh_token)
        except AuthError:
            self.sign_out()
            return False
        token = str(data.get("id_token") or "")
        if not token:
            self.sign_out()
            return False
        fresh = UserAccount(
            uid=account.uid or str(data.get("user_id") or ""),
            email=account.email,
            refresh_token=str(data.get("refresh_token") or account.refresh_token),
            id_token=token,
            expires_at=self._clock() + float(data.get("expires_in") or 3600),
            display_name=account.display_name,
            email_verified=account.email_verified,
            last_login=account.last_login,
        )
        self._set(fresh)
        return True

    def sign_out(self) -> None:
        self._account = None
        self._store.clear()
        self.changed.emit()

    # ------------------------------------------------------------ helpers
    def _apply(self, data: dict) -> UserAccount:
        token = str(data.get("idToken") or "")
        if not token:
            raise AuthError("Máy chủ không trả về phiên đăng nhập")
        try:
            expires_in = float(data.get("expiresIn") or 3600)
        except (TypeError, ValueError):
            expires_in = 3600.0
        account = UserAccount(
            uid=str(data.get("localId") or ""),
            email=str(data.get("email") or ""),
            refresh_token=str(data.get("refreshToken") or ""),
            id_token=token,
            expires_at=self._clock() + expires_in,
            display_name=str(data.get("displayName") or ""),
            email_verified=bool(data.get("emailVerified")),
            last_login=_iso_now(),
        )
        self._set(account)
        return account

    def _set(self, account: UserAccount) -> None:
        self._account = account
        self._store.save(account)
        self.changed.emit()
