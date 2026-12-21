"""Use case: quản lý tài khoản và phân quyền (chỉ quản trị viên).

Tầng giao diện chỉ gọi use case này; việc kiểm tra quyền và ghi danh bạ nằm ở
đây để mọi đường vào (UI, test) đều đi qua cùng một cổng kiểm soát.

Các lời gọi Firebase (đồng bộ, thêm/sửa/khóa/xóa/duyệt) có bản `*_async` chạy
trên luồng nền qua JobRunner để giao diện không bị treo khi mạng chậm.
"""
from __future__ import annotations

from datetime import UTC, datetime
from pathlib import Path

from ..domain.auth_entities import (
    ASSIGNABLE_ROLES,
    ROLE_LABELS,
    UserRecord,
    is_admin_email,
)
from ..domain.protocols import AccountError, AuthError


class ManageAccountsUseCase:
    def __init__(self, directory, auth, runner=None) -> None:
        self._directory = directory
        self._auth = auth
        self._runner = runner

    # ------------------------------------------------------------ quyền
    def _actor(self) -> str:
        auth = self._auth
        email = str(getattr(auth, "email", "") or "")
        signed_in = bool(getattr(auth, "signed_in", False))
        if not signed_in or not is_admin_email(email):
            raise AccountError("Chỉ quản trị viên mới được quản lý tài khoản")
        return email

    def is_admin(self) -> bool:
        try:
            self._actor()
        except AccountError:
            return False
        return True

    # ------------------------------------------------------------ đọc
    def list_users(self) -> list[UserRecord]:
        self._actor()
        return self._directory.list_users()

    def sync_accounts(self) -> bool:
        """Tải lại danh sách/vai trò mới nhất từ Firebase; lỗi thì báo AccountError."""
        self._actor()
        refresher = getattr(self._directory, "refresh", None)
        if not callable(refresher) or not getattr(self._directory, "sync_enabled", False):
            return False
        if not refresher():
            raise AccountError(
                str(getattr(self._directory, "last_sync_error", "")
                    or "Không đồng bộ được danh sách tài khoản từ Firebase"))
        return True

    def role_options(self) -> list[tuple[str, str]]:
        """[(mã vai trò, nhãn)] cho tài khoản thường."""
        return [(role, ROLE_LABELS[role]) for role in ASSIGNABLE_ROLES]

    def activity(self) -> dict:
        """Trạng thái trực tuyến và lịch sử phân tích của mọi tài khoản (chỉ admin)."""
        self._actor()
        presence_fn = getattr(self._directory, "presence", None)
        history_fn = getattr(self._directory, "history", None)
        presence = presence_fn() if callable(presence_fn) else {}
        history = history_fn() if callable(history_fn) else {}
        return {"presence": presence if isinstance(presence, dict) else {},
                "history": history if isinstance(history, dict) else {}}

    def record_analysis(self, case_name: str, case_path: str) -> None:
        """Ghi lịch sử phân tích cho tài khoản đang đăng nhập (không cần quyền admin)."""
        auth = self._auth
        email = str(getattr(auth, "email", "") or "")
        if not getattr(auth, "signed_in", False) or not email:
            return
        adder = getattr(self._directory, "add_history", None)
        if not callable(adder):
            return
        stamp = datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")
        path = str(case_path or "")
        adder(email, {"time": stamp, "case_name": str(case_name or ""),
                      "case": Path(path).name if path else "", "case_path": path})

    # ------------------------------------------------------------ tin nhắn
    def _signed_in_email(self) -> str:
        auth = self._auth
        email = str(getattr(auth, "email", "") or "").strip().lower()
        if not getattr(auth, "signed_in", False) or not email:
            raise AccountError("Cần đăng nhập để nhắn tin")
        return email

    def contacts(self) -> list[UserRecord]:
        """Danh sách tài khoản người dùng để quản trị viên chọn nhắn tin."""
        actor = self._actor()
        return [r for r in self._directory.list_users()
                if r.email != actor and not r.is_admin]

    def messages(self, email: str = "") -> list[dict]:
        """Tin nhắn giữa quản trị viên và tài khoản (người dùng chỉ xem của mình)."""
        actor = self._signed_in_email()
        target = str(email or "").strip().lower() if is_admin_email(actor) else actor
        if not target:
            return []
        getter = getattr(self._directory, "messages", None)
        rows = getter(target) if callable(getter) else []
        return [dict(row) for row in rows or [] if isinstance(row, dict)]

    def send_message(self, text: str, to_email: str = "") -> dict:
        """Quản trị viên nhắn cho một người dùng; người dùng nhắn cho quản trị viên."""
        actor = self._signed_in_email()
        body = str(text or "").strip()
        if not body:
            raise AccountError("Nhập nội dung tin nhắn")
        if is_admin_email(actor):
            target = str(to_email or "").strip().lower()
            if not target or "@" not in target:
                raise AccountError("Chọn tài khoản người dùng để nhắn tin")
        else:
            if not getattr(self._auth, "has_permission", lambda _p: True)("message_admin"):
                raise AccountError("Tài khoản không có quyền gửi tin nhắn đến quản trị viên")
            target = str(getattr(self._directory, "admin_email", "") or "")
        sender = getattr(self._directory, "send_message", None)
        if not callable(sender):
            raise AccountError("Chưa hỗ trợ nhắn tin")
        return sender(actor, target, body)

    def mark_read(self, email: str = "") -> None:
        """Đánh dấu đã đọc tin nhắn của hội thoại đang mở."""
        actor = self._signed_in_email()
        target = str(email or "").strip().lower() if is_admin_email(actor) else actor
        if not target:
            return
        marker = getattr(self._directory, "mark_read", None)
        if callable(marker):
            marker(actor, target)

    def unread(self) -> dict[str, int]:
        """Số tin nhắn chưa đọc theo từng hội thoại của tài khoản đang đăng nhập."""
        actor = self._signed_in_email()
        getter = getattr(self._directory, "unread", None)
        if not callable(getter):
            return {}
        rows = getter(actor) or {}
        return {str(key): int(value) for key, value in rows.items()
                if int(value) > 0}

    def sync_messages(self) -> bool:
        """Tải tin nhắn mới nhất từ Firebase; lỗi mạng báo AccountError."""
        self._signed_in_email()
        refresher = getattr(self._directory, "refresh_messages", None)
        if not callable(refresher) or not getattr(self._directory, "sync_enabled", False):
            return False
        if not refresher():
            raise AccountError(
                str(getattr(self._directory, "last_sync_error", "")
                    or "Không tải được tin nhắn từ Firebase"))
        return True

    def send_message_async(self, text: str, to_email: str, listener) -> int | None:
        return self._run_async("Gửi tin nhắn",
                               lambda: self.send_message(text, to_email), listener)

    def sync_messages_async(self, listener) -> int | None:
        return self._run_async("Tải tin nhắn", self.sync_messages, listener)

    # ------------------------------------------------------------ ghi
    def add_user(self, email: str, role: str, password: str = "") -> UserRecord:
        """Thêm tài khoản; nếu có mật khẩu thì tạo luôn tài khoản đăng nhập Firebase."""
        actor = self._actor()
        secret = str(password or "")
        if secret:
            creator = getattr(self._auth, "create_account", None)
            if not callable(creator):
                raise AccountError("Phiên bản này chưa hỗ trợ tạo mật khẩu tài khoản")
            try:
                creator(email.strip(), secret)
            except AuthError as exc:
                raise AccountError(str(exc)) from exc
        return self._directory.add(email, role, actor)

    def set_role(self, email: str, role: str) -> UserRecord:
        actor = self._actor()
        return self._directory.set_role(email, role, actor)

    def set_disabled(self, email: str, disabled: bool) -> UserRecord:
        actor = self._actor()
        return self._directory.set_disabled(email, disabled, actor)

    def set_permissions(self, email: str, permissions: set[str] | list[str] | tuple[str, ...]) -> UserRecord:
        actor = self._actor()
        return self._directory.set_permissions(email, permissions, actor)

    def set_permissions_async(self, email: str, permissions, listener) -> int | None:
        return self._run_async("Cấp quyền tài khoản",
                               lambda: self.set_permissions(email, permissions), listener)

    def approve_user(self, email: str) -> UserRecord:
        actor = self._actor()
        return self._directory.approve(email, actor)

    def remove_user(self, email: str) -> None:
        actor = self._actor()
        self._directory.remove(email, actor)

    # ------------------------------------------------------------ chạy nền
    def _run_async(self, label: str, fn, listener) -> int | None:
        """Chạy `fn()` trên luồng nền; trả về id job (None nếu chưa có JobRunner)."""
        runner = self._runner
        if runner is None:
            return None

        def work(rp) -> dict:
            rp.status(label + "…")
            try:
                value = fn()
            except AccountError as exc:
                return {"ok": False, "error": str(exc)}
            except Exception as exc:  # noqa: BLE001 - lỗi lạ cũng phải trả về giao diện
                return {"ok": False, "error": f"Lỗi không xác định: {exc}"}
            return {"ok": True, "result": value}

        return runner.task(label, "accounts", work, listener)

    def sync_accounts_async(self, listener) -> int | None:
        return self._run_async("Đồng bộ danh sách tài khoản", self.sync_accounts, listener)

    def add_user_async(self, email: str, role: str, listener,
                       password: str = "") -> int | None:
        return self._run_async("Thêm tài khoản",
                               lambda: self.add_user(email, role, password), listener)

    def set_role_async(self, email: str, role: str, listener) -> int | None:
        return self._run_async("Đổi vai trò tài khoản",
                               lambda: self.set_role(email, role), listener)

    def set_disabled_async(self, email: str, disabled: bool, listener) -> int | None:
        return self._run_async("Khóa/mở khóa tài khoản",
                               lambda: self.set_disabled(email, disabled), listener)

    def approve_user_async(self, email: str, listener) -> int | None:
        return self._run_async("Duyệt tài khoản",
                               lambda: self.approve_user(email), listener)

    def remove_user_async(self, email: str, listener) -> int | None:
        return self._run_async("Xóa tài khoản",
                               lambda: self.remove_user(email), listener)
