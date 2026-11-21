"""Đăng nhập Firebase qua REST (Identity Toolkit), chỉ dùng thư viện chuẩn - không cần pyrebase.

Cấu hình đọc từ config/firebase_config.json (chỉ cần trường "apiKey").
"""
from __future__ import annotations

import json
import os
import urllib.error
import urllib.parse
import urllib.request

from zalo_analyzer.config.constants import FIREBASE_CONFIG_FILE

_BASE = "https://identitytoolkit.googleapis.com/v1/accounts:"
_MESSAGES = {
    "EMAIL_NOT_FOUND": "Email không tồn tại",
    "INVALID_PASSWORD": "Sai mật khẩu",
    "INVALID_LOGIN_CREDENTIALS": "Email hoặc mật khẩu không đúng",
    "INVALID_EMAIL": "Email không hợp lệ",
    "USER_DISABLED": "Tài khoản đã bị vô hiệu hóa",
    "EMAIL_EXISTS": "Email đã được đăng ký",
    "WEAK_PASSWORD": "Mật khẩu quá yếu (tối thiểu 6 ký tự)",
    "TOO_MANY_ATTEMPTS_TRY_LATER": "Thử quá nhiều lần, hãy đợi và thử lại",
}


class AuthError(Exception):
    pass


def login_required() -> bool:
    """Chỉ dùng biến môi trường ZALO_ANALYZER_SKIP_LOGIN=1 cho môi trường phát triển."""
    return os.environ.get("ZALO_ANALYZER_SKIP_LOGIN") != "1"


class FirebaseAuth:
    def __init__(self) -> None:
        if not FIREBASE_CONFIG_FILE.is_file():
            raise AuthError(f"Thiếu file cấu hình Firebase: {FIREBASE_CONFIG_FILE}")
        try:
            config = json.loads(FIREBASE_CONFIG_FILE.read_text(encoding="utf-8"))
        except ValueError as exc:
            raise AuthError(f"File cấu hình Firebase không hợp lệ: {exc}") from exc
        self.api_key = config.get("apiKey", "")
        if not self.api_key or self.api_key == "YOUR_API_KEY":
            raise AuthError("Chưa điền apiKey trong config/firebase_config.json")

    def _post(self, endpoint: str, email: str, password: str) -> dict:
        url = f"{_BASE}{endpoint}?key={urllib.parse.quote(self.api_key)}"
        body = json.dumps({"email": email, "password": password, "returnSecureToken": True}).encode()
        req = urllib.request.Request(url, data=body, headers={"Content-Type": "application/json"})
        try:
            with urllib.request.urlopen(req, timeout=20) as resp:
                return json.loads(resp.read().decode("utf-8"))
        except urllib.error.HTTPError as exc:
            try:
                code = json.loads(exc.read().decode("utf-8"))["error"]["message"].split(" ")[0]
            except (ValueError, KeyError):
                code = f"HTTP {exc.code}"
            raise AuthError(_MESSAGES.get(code, code)) from exc
        except (urllib.error.URLError, TimeoutError) as exc:
            raise AuthError("Không kết nối được tới máy chủ xác thực") from exc

    def sign_in(self, email: str, password: str) -> None:
        self._post("signInWithPassword", email, password)

    def register(self, email: str, password: str) -> None:
        self._post("signUp", email, password)
