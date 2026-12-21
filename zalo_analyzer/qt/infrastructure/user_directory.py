"""Danh bạ tài khoản và vai trò: lưu tại máy (JSON) và đồng bộ qua Firebase.

- Tài khoản quản trị toàn quyền cố định theo email (ADMIN_EMAIL): luôn có mặt,
  luôn ở vai trò admin, không thể bị khóa hay xóa.
- Tài khoản tự đăng ký/đăng nhập lần đầu ở trạng thái chờ duyệt (approved=False)
  cho tới khi quản trị viên duyệt; tài khoản do quản trị viên thêm thì duyệt sẵn.
  Yêu cầu chờ duyệt được ghi vào zalo_pending để quản trị viên máy khác thấy.
- Chỉ quản trị viên được đổi vai trò, khóa/mở khóa hoặc bỏ tài khoản khác.
- Khi có remote (FirestoreDirectoryStore), danh sách và vai trò được đồng bộ
  giữa các máy: đăng nhập/khôi phục phiên sẽ tải bản mới nhất; mọi thay đổi
  của quản trị viên phải ghi được lên Firebase mới được tính (lỗi thì hoàn tác).
  Tệp users.json là bản lưu tạm để vẫn xem được khi mất mạng.
"""
from __future__ import annotations

import contextlib
import json
import threading
from dataclasses import replace
from datetime import UTC, datetime
from pathlib import Path

from ..domain.auth_entities import (
    ADMIN_EMAIL,
    ALL_PERMISSIONS,
    ASSIGNABLE_ROLES,
    PERM_MANAGE_USERS,
    ROLE_ADMIN,
    ROLE_USER,
    UserRecord,
    is_admin_email,
    normalize_email,
    role_permissions,
)
from ..domain.protocols import AccountError


def _now_iso() -> str:
    return datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")


def _iso_age_seconds(stamp: str) -> float:
    """Số giây đã trôi qua từ mốc ISO-8601 UTC; không đọc được thì coi như quá hạn."""
    try:
        moment = datetime.strptime(stamp.strip(), "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=UTC)
    except (AttributeError, ValueError):
        return float("inf")
    return datetime.now(UTC).timestamp() - moment.timestamp()


# Sau khoảng thời gian này không có tín hiệu (heartbeat) thì coi như đã offline.
PRESENCE_TTL_SECONDS = 150.0
HISTORY_LIMIT = 200
MESSAGE_LIMIT = 500


class JsonUserDirectory:
    """Kho tài khoản/phân quyền dạng JSON; an toàn khi nhiều luồng cùng đọc/ghi."""

    def __init__(self, path: Path | str, admin_email: str = ADMIN_EMAIL,
                 remote=None) -> None:
        self._path = Path(path)
        self._admin = normalize_email(admin_email)
        self._lock = threading.RLock()
        self._users: dict[str, UserRecord] = {}
        self._remote = remote
        self._remote_ready = False
        self._last_sync_error = ""
        self._activity_path = self._path.with_name(self._path.stem + "_activity.json")
        self._presence: dict[str, dict] = {}
        self._history: dict[str, list[dict]] = {}
        self._messages: dict[str, list[dict]] = {}
        self._reads: dict[str, dict[str, str]] = {}
        self._load()
        self._load_activity()
        self._ensure_admin()

    @property
    def admin_email(self) -> str:
        return self._admin

    # ------------------------------------------------------------ đồng bộ
    @property
    def sync_enabled(self) -> bool:
        return bool(self._remote is not None and getattr(self._remote, "configured", False))

    @property
    def last_sync_error(self) -> str:
        return self._last_sync_error

    def set_remote(self, remote) -> None:
        with self._lock:
            self._remote = remote
            self._remote_ready = False

    def refresh(self) -> bool:
        """Tải danh sách mới nhất từ Firebase (nếu đã cấu hình). Lỗi thì giữ bản tại máy."""
        with self._lock:
            if not self.sync_enabled:
                return False
            try:
                data = self._remote.pull()
            except AccountError as exc:
                self._last_sync_error = str(exc)
                self._remote_ready = False
                return False
            self._last_sync_error = ""
            self._remote_ready = True
            if data is None:
                # Lần đầu trên Firebase: đưa danh sách hiện có lên (nếu có quyền ghi).
                try:
                    self._remote.push(self._payload())
                except AccountError as exc:
                    self._last_sync_error = str(exc)
                return True
            rows = data.get("users", []) if isinstance(data, dict) else []
            self._users = {}
            self._apply_rows(rows)
            self._ensure_admin()
            self._merge_pending_locked()
            self._pull_activity_locked()
            self._save()
            return True

    def _merge_pending_locked(self) -> None:
        """Gộp các yêu cầu tự đăng ký (zalo_pending) vào danh bạ ở trạng thái chờ duyệt."""
        lister = getattr(self._remote, "list_pending", None)
        if not callable(lister):
            return
        try:
            rows = lister()
        except AccountError as exc:
            self._last_sync_error = str(exc)
            return
        for row in rows or []:
            if not isinstance(row, dict):
                continue
            email = normalize_email(str(row.get("email") or ""))
            if not email or self._is_admin(email):
                continue
            current = self._users.get(email)
            if current is not None and current.approved:
                continue
            self._users[email] = UserRecord(
                email=email,
                uid=str(row.get("uid") or (current.uid if current else "")),
                display_name=str(row.get("display_name")
                                 or (current.display_name if current else "")),
                role=ROLE_USER,
                disabled=current.disabled if current else False,
                approved=False,
                created_at=str(row.get("created_at")
                               or (current.created_at if current else "")),
                updated_at=str(row.get("updated_at")
                               or (current.updated_at if current else "")),
                last_login=current.last_login if current else "",
            )

    def _push_locked(self, required: bool) -> None:
        if not self.sync_enabled:
            return
        try:
            self._remote.push(self._payload())
        except AccountError as exc:
            self._last_sync_error = str(exc)
            if required:
                raise AccountError(str(exc)) from exc
            return
        self._last_sync_error = ""
        self._remote_ready = True

    # ------------------------------------------------------------ I/O
    def _apply_rows(self, rows: object) -> None:
        if not isinstance(rows, list):
            return
        for row in rows:
            if not isinstance(row, dict):
                continue
            email = normalize_email(str(row.get("email") or ""))
            if not email:
                continue
            role = str(row.get("role") or ROLE_USER)
            if role not in (*ASSIGNABLE_ROLES, ROLE_ADMIN) or role == ROLE_ADMIN:
                role = ROLE_USER
            self._users[email] = UserRecord(
                email=email,
                uid=str(row.get("uid") or ""),
                display_name=str(row.get("display_name") or ""),
                role=ROLE_ADMIN if is_admin_email(email) or email == self._admin else role,
                disabled=False if email == self._admin else bool(row.get("disabled")),
                approved=(True if email == self._admin
                          else bool(row.get("approved", True))),
                created_at=str(row.get("created_at") or ""),
                updated_at=str(row.get("updated_at") or ""),
                last_login=str(row.get("last_login") or ""),
                granted_permissions=frozenset(
                    x for x in (row.get("permissions") or []) if isinstance(x, str)),
            )

    def _load(self) -> None:
        if not self._path.is_file():
            return
        try:
            data = json.loads(self._path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return
        self._apply_rows(data.get("users", []) if isinstance(data, dict) else [])

    def _payload(self) -> dict:
        return {
            "version": 1,
            "admin": self._admin,
            "users": [
                {
                    "email": r.email, "uid": r.uid, "display_name": r.display_name,
                    "role": r.effective_role, "disabled": r.disabled,
                    "approved": r.approved,
                    "created_at": r.created_at, "updated_at": r.updated_at,
                    "last_login": r.last_login,
                    "permissions": sorted(r.granted_permissions),
                }
                for r in self._sorted()
            ],
        }

    def _save(self) -> None:
        self._path.parent.mkdir(parents=True, exist_ok=True)
        tmp = self._path.with_suffix(self._path.suffix + ".tmp")
        tmp.write_text(json.dumps(self._payload(), ensure_ascii=False, indent=2),
                       encoding="utf-8")
        tmp.replace(self._path)

    # ------------------------------------------------------------ hoạt động
    def _load_activity(self) -> None:
        if not self._activity_path.is_file():
            return
        try:
            data = json.loads(self._activity_path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return
        if not isinstance(data, dict):
            return
        presence = data.get("presence")
        if isinstance(presence, dict):
            for email, row in presence.items():
                if isinstance(row, dict):
                    self._presence[normalize_email(str(email))] = dict(row)
        history = data.get("history")
        if isinstance(history, dict):
            for email, rows in history.items():
                if isinstance(rows, list):
                    self._history[normalize_email(str(email))] = [
                        dict(row) for row in rows if isinstance(row, dict)]
        messages = data.get("messages")
        if isinstance(messages, dict):
            for email, rows in messages.items():
                if isinstance(rows, list):
                    self._messages[normalize_email(str(email))] = [
                        dict(row) for row in rows if isinstance(row, dict)]
        reads = data.get("reads")
        if isinstance(reads, dict):
            for email, threads in reads.items():
                if isinstance(threads, dict):
                    self._reads[normalize_email(str(email))] = {
                        normalize_email(str(key)): str(value)
                        for key, value in threads.items()}

    def _save_activity(self) -> None:
        with contextlib.suppress(OSError):
            self._activity_path.parent.mkdir(parents=True, exist_ok=True)
            tmp = self._activity_path.with_suffix(self._activity_path.suffix + ".tmp")
            payload = {"presence": self._presence, "history": self._history,
                       "messages": self._messages, "reads": self._reads}
            tmp.write_text(json.dumps(payload, ensure_ascii=False, indent=2),
                           encoding="utf-8")
            tmp.replace(self._activity_path)

    def _push_activity_async(self, method: str, *args) -> None:
        """Đẩy trạng thái/lịch sử lên Firebase ở luồng phụ; lỗi mạng không chặn việc chính."""
        if not self.sync_enabled:
            return
        remote = self._remote
        fn = getattr(remote, method, None)
        if not callable(fn):
            return

        def work() -> None:
            with contextlib.suppress(Exception):
                fn(*args)

        threading.Thread(target=work, daemon=True, name=f"activity-{method}").start()

    def _pull_activity_locked(self) -> None:
        """Tải trạng thái trực tuyến và lịch sử phân tích mới nhất từ Firebase."""
        lister = getattr(self._remote, "list_presence", None)
        if callable(lister):
            try:
                rows = lister()
            except AccountError as exc:
                self._last_sync_error = str(exc)
            else:
                for row in rows or []:
                    if not isinstance(row, dict):
                        continue
                    email = normalize_email(str(row.get("email") or ""))
                    if email:
                        self._presence[email] = dict(row)
        lister = getattr(self._remote, "list_history", None)
        if callable(lister):
            try:
                docs = lister()
            except AccountError as exc:
                self._last_sync_error = str(exc)
            else:
                for doc in docs or []:
                    if not isinstance(doc, dict):
                        continue
                    email = normalize_email(str(doc.get("email") or ""))
                    entries = doc.get("entries")
                    if email and isinstance(entries, list):
                        self._history[email] = [
                            dict(row) for row in entries if isinstance(row, dict)][-HISTORY_LIMIT:]
        self._pull_messages_locked()
        self._save_activity()

    @staticmethod
    def _merge_messages(local: list[dict], remote: list[dict]) -> list[dict]:
        """Gộp tin nhắn tại máy và trên Firebase, bỏ bản trùng, xếp theo thời gian."""
        merged: list[dict] = []
        seen: set[tuple[str, str, str]] = set()
        for row in [*local, *remote]:
            if not isinstance(row, dict):
                continue
            key = (str(row.get("from") or ""), str(row.get("time") or ""),
                   str(row.get("text") or ""))
            if key in seen:
                continue
            seen.add(key)
            merged.append(dict(row))
        merged.sort(key=lambda r: str(r.get("time") or ""))
        return merged[-MESSAGE_LIMIT:]

    def _pull_messages_locked(self) -> None:
        """Tải hội thoại mới nhất từ Firebase."""
        lister = getattr(self._remote, "list_messages", None)
        if not callable(lister):
            return
        try:
            docs = lister()
        except AccountError as exc:
            self._last_sync_error = str(exc)
            return
        for doc in docs or []:
            if not isinstance(doc, dict):
                continue
            email = normalize_email(str(doc.get("email") or ""))
            rows = doc.get("messages")
            if email and isinstance(rows, list):
                incoming = [dict(row) for row in rows if isinstance(row, dict)]
                self._messages[email] = self._merge_messages(
                    self._messages.get(email) or [], incoming)

    def refresh_messages(self) -> bool:
        """Chỉ tải lại tin nhắn từ Firebase (không kéo toàn bộ danh bạ)."""
        with self._lock:
            if not self.sync_enabled:
                return False
            try:
                docs = self._remote.list_messages()
            except AccountError as exc:
                self._last_sync_error = str(exc)
                return False
            for doc in docs or []:
                if not isinstance(doc, dict):
                    continue
                email = normalize_email(str(doc.get("email") or ""))
                rows = doc.get("messages")
                if email and isinstance(rows, list):
                    incoming = [dict(row) for row in rows if isinstance(row, dict)]
                    self._messages[email] = self._merge_messages(
                        self._messages.get(email) or [], incoming)
            self._last_sync_error = ""
            self._save_activity()
            return True

    def send_message(self, from_email: str, to_email: str, text: str) -> dict:
        """Gửi tin nhắn giữa quản trị viên và một tài khoản; lưu máy + đẩy Firebase."""
        sender = normalize_email(from_email)
        target = normalize_email(to_email)
        body = str(text or "").strip()
        if not sender or not target:
            raise AccountError("Thiếu người gửi hoặc người nhận tin nhắn")
        if not body:
            raise AccountError("Nội dung tin nhắn đang trống")
        if len(body) > 2000:
            raise AccountError("Tin nhắn quá dài (tối đa 2000 ký tự)")
        if not self._is_admin(sender):
            if self._is_admin(target):
                target = self._admin
            else:
                raise AccountError("Người dùng chỉ nhắn được cho quản trị viên")
        elif self._is_admin(target):
            raise AccountError("Chọn một tài khoản người dùng để nhắn tin")
        thread = target if self._is_admin(sender) else sender
        row = {"from": sender, "to": target, "text": body, "time": _now_iso()}
        with self._lock:
            rows = list(self._messages.get(thread) or [])
            rows.append(row)
            rows = rows[-MESSAGE_LIMIT:]
            self._messages[thread] = rows
            self._save_activity()
        self._push_activity_async("push_messages", thread, list(rows))
        return dict(row)

    def messages(self, email: str) -> list[dict]:
        """Hội thoại giữa quản trị viên và một tài khoản (theo email tài khoản)."""
        key = normalize_email(email)
        with self._lock:
            return [dict(row) for row in self._messages.get(key) or []]

    def all_messages(self) -> dict[str, list[dict]]:
        with self._lock:
            return {key: [dict(row) for row in rows]
                    for key, rows in self._messages.items()}

    def mark_read(self, reader_email: str, thread_email: str) -> None:
        """Đánh dấu người đọc đã xem tới tin nhắn mới nhất của hội thoại."""
        reader = normalize_email(reader_email)
        thread = normalize_email(thread_email)
        if not reader or not thread:
            return
        with self._lock:
            rows = self._messages.get(thread) or []
            stamp = max((str(row.get("time") or "") for row in rows), default="")
            if not stamp:
                stamp = _now_iso()
            self._reads.setdefault(reader, {})[thread] = stamp
            self._save_activity()

    def unread(self, reader_email: str) -> dict[str, int]:
        """Số tin nhắn người khác gửi mà tài khoản chưa đọc, theo từng hội thoại."""
        reader = normalize_email(reader_email)
        if not reader:
            return {}
        with self._lock:
            result: dict[str, int] = {}
            reads = self._reads.get(reader) or {}
            if self._is_admin(reader):
                threads = list(self._messages.items())
            else:
                threads = [(reader, self._messages.get(reader) or [])]
            for thread, rows in threads:
                last = str(reads.get(thread) or "")
                count = sum(
                    1 for row in rows
                    if normalize_email(str(row.get("from") or "")) != reader
                    and str(row.get("time") or "") > last)
                if count:
                    result[thread] = count
            return result

    def set_online(self, email: str, online: bool) -> None:
        """Đánh dấu tài khoản đang trực tuyến / đã thoát (lưu máy + đẩy Firebase)."""
        key = normalize_email(email)
        if not key:
            return
        with self._lock:
            row = dict(self._presence.get(key) or {})
            row["email"] = key
            row["online"] = bool(online)
            if online or not row.get("last_seen"):
                row["last_seen"] = _now_iso()
            self._presence[key] = row
            self._save_activity()
        self._push_activity_async("push_presence", dict(row))

    def add_history(self, email: str, entry: dict) -> None:
        """Ghi một lần phân tích vào lịch sử của tài khoản (lưu máy + đẩy Firebase)."""
        key = normalize_email(email)
        if not key:
            return
        with self._lock:
            entries = list(self._history.get(key) or [])
            entries.append(dict(entry))
            entries = entries[-HISTORY_LIMIT:]
            self._history[key] = entries
            self._save_activity()
        self._push_activity_async("push_history", key, list(entries))

    def presence(self) -> dict[str, dict]:
        """email -> {online, last_seen}; online chỉ đúng khi còn tín hiệu gần đây."""
        with self._lock:
            result: dict[str, dict] = {}
            for email, row in self._presence.items():
                stamp = str(row.get("last_seen") or "")
                active = bool(row.get("online")) and _iso_age_seconds(stamp) <= PRESENCE_TTL_SECONDS
                result[email] = {"email": email, "online": active, "last_seen": stamp}
            return result

    def history(self, email: str | None = None) -> dict[str, list[dict]] | list[dict]:
        """Lịch sử phân tích của một tài khoản, hoặc toàn bộ khi không truyền email."""
        with self._lock:
            if email is None:
                return {key: list(rows) for key, rows in self._history.items()}
            return list(self._history.get(normalize_email(email)) or [])

    def _is_admin(self, email: str) -> bool:
        return normalize_email(email) == self._admin or is_admin_email(email)

    def _ensure_admin(self) -> None:
        """Luôn có hồ sơ admin toàn quyền, không phụ thuộc tệp đã ghi gì."""
        admin = self._admin
        current = self._users.get(admin)
        stamp = current.created_at if current else _now_iso()
        self._users[admin] = UserRecord(
            email=admin,
            uid=current.uid if current else "",
            display_name=current.display_name if current else "",
            role=ROLE_ADMIN,
            disabled=False,
            approved=True,
            created_at=stamp,
            updated_at=current.updated_at if current else stamp,
            last_login=current.last_login if current else "",
            granted_permissions=frozenset(),
        )
        if not self._path.is_file():
            self._save()

    def _sorted(self) -> list[UserRecord]:
        admin = self._admin
        return sorted(self._users.values(),
                      key=lambda r: (0 if r.email == admin else 1, r.email))

    # ------------------------------------------------------------ đọc
    def list_users(self) -> list[UserRecord]:
        with self._lock:
            return self._sorted()

    def get(self, email: str) -> UserRecord | None:
        with self._lock:
            return self._users.get(normalize_email(email))

    def role_for(self, email: str) -> str:
        """Vai trò hiệu lực; tài khoản lạ mặc định là 'Người dùng'."""
        key = normalize_email(email)
        if self._is_admin(key):
            return ROLE_ADMIN
        with self._lock:
            record = self._users.get(key)
        if record is None or record.role not in ASSIGNABLE_ROLES:
            return ROLE_USER
        return record.role

    def permissions_for(self, email: str) -> frozenset[str]:
        if self._is_admin(email):
            return role_permissions(ROLE_ADMIN)
        record = self.get(email)
        granted = record.granted_permissions if record is not None else frozenset()
        return role_permissions(self.role_for(email)) | frozenset(granted)

    def is_disabled(self, email: str) -> bool:
        key = normalize_email(email)
        if self._is_admin(key):
            return False
        with self._lock:
            record = self._users.get(key)
        return bool(record is not None and record.disabled)

    # ------------------------------------------------------------ ghi
    def ensure(self, account, record_login: bool = True) -> UserRecord:
        """Ghi nhận tài khoản Firebase vừa đăng nhập (tạo mới nếu chưa có).

        Tài khoản chưa có trong danh bạ chỉ được duyệt sẵn nếu là quản trị viên;
        còn lại ở trạng thái chờ duyệt (approved=False) cho tới khi quản trị viên
        bấm Duyệt.
        """
        email = normalize_email(account.email)
        with self._lock:
            now = _now_iso()
            current = self._users.get(email)
            is_new = current is None
            if current is None:
                current = UserRecord(
                    email=email,
                    role=ROLE_ADMIN if self._is_admin(email) else ROLE_USER,
                    approved=self._is_admin(email),
                    created_at=now, updated_at=now,
                )
            record = UserRecord(
                email=email,
                uid=str(account.uid or current.uid),
                display_name=str(account.display_name or current.display_name),
                role=ROLE_ADMIN if self._is_admin(email) else current.role,
                disabled=False if self._is_admin(email) else current.disabled,
                approved=True if self._is_admin(email) else current.approved,
                created_at=current.created_at or now,
                updated_at=current.updated_at or now,
                last_login=(account.last_login or now) if record_login else current.last_login,
                granted_permissions=current.granted_permissions,
            )
            self._users[email] = record
            self._save()
            changed = is_new or (
                record.display_name != current.display_name or record.uid != current.uid)
            if self._remote_ready and self.sync_enabled:
                if not record.approved:
                    # Chờ duyệt: gửi yêu cầu vào hàng đợi zalo_pending để quản trị viên thấy.
                    self._push_pending_locked(record)
                elif self._is_admin(email) and changed:
                    self._push_locked(required=False)
            return record

    def _push_pending_locked(self, record: UserRecord) -> None:
        pusher = getattr(self._remote, "push_pending", None)
        if not callable(pusher):
            return
        try:
            pusher({"email": record.email, "uid": record.uid,
                    "display_name": record.display_name,
                    "created_at": record.created_at})
        except AccountError as exc:
            self._last_sync_error = str(exc)
            return
        self._last_sync_error = ""

    def _drop_pending(self, email: str) -> None:
        if not self.sync_enabled:
            return
        deleter = getattr(self._remote, "delete_pending", None)
        if not callable(deleter):
            return
        with contextlib.suppress(AccountError):
            deleter(email)

    def _require_admin(self, actor_email: str) -> None:
        if not self._is_admin(actor_email):
            raise AccountError("Chỉ quản trị viên mới được quản lý tài khoản")

    def _target(self, email: str) -> tuple[str, UserRecord]:
        key = normalize_email(email)
        if not key or "@" not in key:
            raise AccountError("Email không hợp lệ")
        if self._is_admin(key):
            raise AccountError("Không thể thay đổi tài khoản quản trị viên " + ADMIN_EMAIL)
        record = self._users.get(key)
        if record is None:
            raise AccountError("Không tìm thấy tài khoản: " + key)
        return key, record

    def _begin_write(self) -> dict[str, UserRecord]:
        """Trước khi sửa: nếu chưa có bản mới từ Firebase thì tải lại để không ghi đè."""
        snapshot = dict(self._users)
        if self.sync_enabled and not self._remote_ready:
            if not self.refresh():
                raise AccountError(
                    self._last_sync_error
                    or "Chưa đồng bộ được với Firebase, thử lại sau")
            snapshot = dict(self._users)
        return snapshot

    def _write(self, snapshot: dict[str, UserRecord]) -> None:
        self._save()
        try:
            self._push_locked(required=True)
        except AccountError:
            # Ghi Firebase thất bại: trả danh sách về như trước để các máy không lệch nhau.
            self._users = snapshot
            self._save()
            raise

    def add(self, email: str, role: str, actor_email: str) -> UserRecord:
        """Thêm trước một email (hoặc cập nhật vai trò nếu đã có)."""
        self._require_admin(actor_email)
        key = normalize_email(email)
        if not key or "@" not in key or key.startswith("@") or key.endswith("@"):
            raise AccountError("Email không hợp lệ")
        if role not in ASSIGNABLE_ROLES:
            raise AccountError("Vai trò không hợp lệ: " + str(role))
        if self._is_admin(key):
            return self._users[self._admin]
        with self._lock:
            snapshot = self._begin_write()
            now = _now_iso()
            current = self._users.get(key)
            record = UserRecord(
                email=key,
                uid=current.uid if current else "",
                display_name=current.display_name if current else "",
                role=role,
                disabled=current.disabled if current else False,
                approved=True,
                created_at=current.created_at if current else now,
                updated_at=now,
                last_login=current.last_login if current else "",
            )
            self._users[key] = record
            self._write(snapshot)
            return record

    def set_role(self, email: str, role: str, actor_email: str) -> UserRecord:
        self._require_admin(actor_email)
        if role not in ASSIGNABLE_ROLES:
            raise AccountError("Vai trò không hợp lệ: " + str(role))
        with self._lock:
            snapshot = self._begin_write()
            key, current = self._target(email)
            record = replace(current, role=role, updated_at=_now_iso())
            self._users[key] = record
            self._write(snapshot)
            return record

    def set_permissions(self, email: str, permissions: set[str] | list[str] | tuple[str, ...],
                        actor_email: str) -> UserRecord:
        """Cấp riêng các quyền cho tài khoản (ngoài vai trò)."""
        self._require_admin(actor_email)
        valid = {p for p in permissions if p in ALL_PERMISSIONS}
        # Không cấp quyền quản lý tài khoản qua ma trận này.
        valid.discard(PERM_MANAGE_USERS)
        with self._lock:
            snapshot = self._begin_write()
            key, current = self._target(email)
            record = replace(current, granted_permissions=frozenset(valid), updated_at=_now_iso())
            self._users[key] = record
            self._write(snapshot)
            return record

    def approve(self, email: str, actor_email: str) -> UserRecord:
        """Quản trị viên duyệt tài khoản tự đăng ký để tài khoản được sử dụng."""
        self._require_admin(actor_email)
        with self._lock:
            snapshot = self._begin_write()
            key, current = self._target(email)
            record = replace(current, approved=True, updated_at=_now_iso())
            self._users[key] = record
            self._write(snapshot)
            self._drop_pending(key)
            return record

    def set_disabled(self, email: str, disabled: bool, actor_email: str) -> UserRecord:
        self._require_admin(actor_email)
        with self._lock:
            snapshot = self._begin_write()
            key, current = self._target(email)
            record = replace(current, disabled=bool(disabled), updated_at=_now_iso())
            self._users[key] = record
            self._write(snapshot)
            return record

    def remove(self, email: str, actor_email: str) -> None:
        self._require_admin(actor_email)
        with self._lock:
            snapshot = self._begin_write()
            key, record = self._target(email)
            self._users.pop(key, None)
            self._write(snapshot)
            if not record.approved:
                self._drop_pending(key)
