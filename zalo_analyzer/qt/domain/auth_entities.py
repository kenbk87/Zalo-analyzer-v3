"""Thực thể người dùng: hồ sơ tài khoản đăng nhập Firebase.

Tầng domain chỉ mô tả dữ liệu; việc gọi mạng, lưu token… nằm ở infrastructure.
Kèm theo mô hình phân quyền: mỗi tài khoản có một vai trò, vai trò quyết định
tập quyền được phép. Tài khoản quản trị toàn quyền là tài khoản có email
ADMIN_EMAIL; không ai có thể đổi vai trò hay khóa tài khoản này.
"""
from __future__ import annotations

from dataclasses import dataclass
from datetime import UTC, datetime

# Tài khoản quản trị viên toàn quyền (cố định theo email).
ADMIN_EMAIL = "duc87bkhn@gmail.com"

# Mã quyền dùng trong toàn ứng dụng.
PERM_VIEW = "view"                # xem dữ liệu (mặc định được phép)
PERM_ANALYZE = "analyze"          # phân tích bằng chứng / tạo hồ sơ
PERM_EDIT_CASES = "edit_cases"    # sửa, đóng, mở lại, xóa hồ sơ
PERM_EXPORT = "export"            # xuất dữ liệu, đóng gói hồ sơ, xuất danh sách
PERM_REPORT = "report"            # tạo báo cáo .docx / PDF
PERM_MANAGE_USERS = "manage_users"  # quản lý tài khoản và phân quyền
PERM_ANALYZE_MOBILE = "analyze_mobile"  # phân tích bản ảnh thiết bị di động
PERM_ANALYZE_DESKTOP = "analyze_desktop"  # phân tích bản ảnh ổ cứng máy tính
PERM_EXTRACT_DATA = "extract_data"  # trích xuất dữ liệu đã phân tích
PERM_MESSAGE_ADMIN = "message_admin"  # gửi tin nhắn đến quản trị viên

ALL_PERMISSIONS: tuple[str, ...] = (
    PERM_VIEW, PERM_ANALYZE, PERM_EDIT_CASES, PERM_EXPORT, PERM_REPORT, PERM_MANAGE_USERS,
    PERM_ANALYZE_MOBILE, PERM_ANALYZE_DESKTOP, PERM_EXTRACT_DATA, PERM_MESSAGE_ADMIN,
)

PERMISSION_LABELS: dict[str, str] = {
    PERM_VIEW: "Xem dữ liệu",
    PERM_ANALYZE: "Phân tích bằng chứng",
    PERM_EDIT_CASES: "Sửa / đóng / xóa hồ sơ",
    PERM_EXPORT: "Xuất dữ liệu, đóng gói hồ sơ",
    PERM_REPORT: "Tạo báo cáo (.docx / PDF)",
    PERM_MANAGE_USERS: "Quản lý tài khoản & phân quyền",
    PERM_ANALYZE_MOBILE: "Phân tích bản ảnh thiết bị di động",
    PERM_ANALYZE_DESKTOP: "Phân tích bản ảnh ổ cứng máy tính",
    PERM_EXTRACT_DATA: "Trích xuất dữ liệu đã phân tích",
    PERM_MESSAGE_ADMIN: "Gửi tin nhắn đến quản trị viên",
}

ROLE_ADMIN = "admin"
ROLE_MANAGER = "manager"
ROLE_USER = "user"
ROLE_VIEWER = "viewer"

# Vai trò gán được cho tài khoản thường (admin là tài khoản cố định theo email).
ASSIGNABLE_ROLES: tuple[str, ...] = (ROLE_USER, ROLE_MANAGER, ROLE_VIEWER)

ROLE_LABELS: dict[str, str] = {
    ROLE_ADMIN: "Quản trị viên (toàn quyền)",
    ROLE_MANAGER: "Quản lý",
    ROLE_USER: "Người dùng",
    ROLE_VIEWER: "Chỉ xem",
}

ROLE_PERMISSIONS: dict[str, frozenset[str]] = {
    ROLE_ADMIN: frozenset(ALL_PERMISSIONS),
    ROLE_MANAGER: frozenset({PERM_VIEW, PERM_ANALYZE, PERM_EDIT_CASES, PERM_EXPORT, PERM_REPORT}),
    ROLE_USER: frozenset({PERM_VIEW, PERM_ANALYZE}),
    ROLE_VIEWER: frozenset({PERM_VIEW}),
}


def normalize_email(email: str) -> str:
    return (email or "").strip().lower()


def is_admin_email(email: str) -> bool:
    """True nếu email là tài khoản quản trị viên toàn quyền."""
    return normalize_email(email) == ADMIN_EMAIL


def role_permissions(role: str) -> frozenset[str]:
    """Tập quyền của một vai trò; vai trò lạ được coi là 'chỉ xem'."""
    return ROLE_PERMISSIONS.get(role, ROLE_PERMISSIONS[ROLE_VIEWER])


def role_label(role: str) -> str:
    return ROLE_LABELS.get(role, ROLE_LABELS[ROLE_VIEWER])


@dataclass(frozen=True)
class UserRecord:
    """Hồ sơ phân quyền của một tài khoản (lưu trong danh bạ tài khoản của máy)."""

    email: str
    uid: str = ""
    display_name: str = ""
    role: str = ROLE_USER
    disabled: bool = False
    approved: bool = True   # False: tự đăng ký/đăng nhập lần đầu, chờ quản trị viên duyệt
    created_at: str = ""   # ISO-8601 UTC
    updated_at: str = ""
    last_login: str = ""
    granted_permissions: frozenset[str] = frozenset()  # quyền được cấp riêng ngoài vai trò

    @property
    def is_admin(self) -> bool:
        return is_admin_email(self.email)

    @property
    def effective_role(self) -> str:
        return ROLE_ADMIN if self.is_admin else (
            self.role if self.role in ROLE_PERMISSIONS else ROLE_VIEWER)

    @property
    def role_label(self) -> str:
        return ROLE_LABELS.get(self.effective_role, ROLE_LABELS[ROLE_VIEWER])

    @property
    def permissions(self) -> frozenset[str]:
        if self.is_admin:
            return frozenset(ALL_PERMISSIONS)
        if self.disabled:
            return frozenset()
        return role_permissions(self.effective_role) | frozenset(self.granted_permissions)

    def has_permission(self, permission: str) -> bool:
        return permission in self.permissions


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
        return datetime.now(UTC).timestamp() >= self.expires_at - skew_seconds


def empty_account() -> UserAccount:
    return UserAccount(uid="", email="")
