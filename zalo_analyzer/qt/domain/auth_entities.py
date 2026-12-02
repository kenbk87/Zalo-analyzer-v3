"""Thực thể người dùng: hồ sơ tài khoản đăng nhập Firebase.

Tầng domain chỉ mô tả dữ liệu; việc gọi mạng, lưu token… nằm ở infrastructure.
"""
from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timezone


@dataclass(frozen=True)
class UserAccount:
    """Tài khoản đã đăng nhập thành công qua Firebase."""

    uid: str
    email: str
    refresh_token: str = ""
    id_token: str = ""
    expires_at: float = 0.0  # epoch giây (UTC)
    display_name: str = ""
    email_verified: bool = False
    last_login: str = ""  # ISO-8601 UTC

    # ------------------------------------------------------------ helpers
    @property
    def label(self) -> str:
        return self.display_name or self.email or self.uid

    @property
    def initial(self) -> str:
        source = (self.display_name or self.email or "?").strip()
        return source[:1].upper() if source else "?"

    def is_expired(self, skew_seconds: float = 60.0) -> bool:
        """Token đã hết hạn (hoặc sắp hết) → cần đăng nhập lại."""
        if not self.id_token:
            return True
        if self.expires_at <= 0:
            return True
        return datetime.now(timezone.utc).timestamp() >= self.expires_at - skew_seconds


def empty_account() -> UserAccount:
    return UserAccount(uid="", email="")
