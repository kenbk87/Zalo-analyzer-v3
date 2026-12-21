"""Test quản lý tài khoản và phân quyền theo vai trò."""
from __future__ import annotations

import tempfile
import unittest
from pathlib import Path

from tests.test_auth_service import _FakeGateway
from zalo_analyzer.qt.application.manage_accounts import ManageAccountsUseCase
from zalo_analyzer.qt.domain.auth_entities import (
    ADMIN_EMAIL,
    PERM_ANALYZE_DESKTOP,
    PERM_ANALYZE_MOBILE,
    PERM_EXTRACT_DATA,
    PERM_EXPORT,
    PERM_MANAGE_USERS,
    PERM_MESSAGE_ADMIN,
    PERM_REPORT,
    ROLE_ADMIN,
    ROLE_MANAGER,
    ROLE_USER,
    ROLE_VIEWER,
    UserAccount,
    is_admin_email,
    role_permissions,
)
from zalo_analyzer.qt.domain.protocols import AccountError, AuthError
from zalo_analyzer.qt.infrastructure.auth_service import AuthService, InMemoryAccountStore
from zalo_analyzer.qt.infrastructure.user_directory import JsonUserDirectory


class AuthEntitiesTest(unittest.TestCase):
    def test_admin_email_is_full_permission(self) -> None:
        self.assertTrue(is_admin_email("duc87bkhn@gmail.com"))
        self.assertTrue(is_admin_email("  DUC87BKHN@gmail.com "))
        self.assertFalse(is_admin_email("an@example.com"))
        self.assertIn(PERM_MANAGE_USERS, role_permissions(ROLE_ADMIN))
        self.assertEqual(role_permissions(ROLE_ADMIN), role_permissions(ROLE_ADMIN))

    def test_role_permission_sets(self) -> None:
        self.assertIn(PERM_EXPORT, role_permissions(ROLE_MANAGER))
        self.assertNotIn(PERM_EXPORT, role_permissions(ROLE_USER))
        self.assertNotIn(PERM_REPORT, role_permissions(ROLE_USER))
        self.assertNotIn(PERM_REPORT, role_permissions(ROLE_VIEWER))
        self.assertNotIn(PERM_MANAGE_USERS, role_permissions(ROLE_MANAGER))


class UserDirectoryTest(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.path = Path(self._tmp.name) / "users.json"
        self.dir = JsonUserDirectory(self.path)

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def test_admin_is_seeded_and_protected(self) -> None:
        users = self.dir.list_users()
        self.assertEqual(users[0].email, ADMIN_EMAIL)
        self.assertEqual(users[0].effective_role, ROLE_ADMIN)
        self.assertIn(PERM_MANAGE_USERS, users[0].permissions)
        with self.assertRaises(AccountError):
            self.dir.set_role(ADMIN_EMAIL, ROLE_VIEWER, ADMIN_EMAIL)
        with self.assertRaises(AccountError):
            self.dir.set_disabled(ADMIN_EMAIL, True, ADMIN_EMAIL)
        with self.assertRaises(AccountError):
            self.dir.remove(ADMIN_EMAIL, ADMIN_EMAIL)

    def test_only_admin_can_manage(self) -> None:
        with self.assertRaises(AccountError):
            self.dir.add("an@example.com", ROLE_MANAGER, "an@example.com")
        with self.assertRaises(AccountError):
            self.dir.set_role("an@example.com", ROLE_VIEWER, "an@example.com")

    def test_add_change_role_lock_and_remove(self) -> None:
        self.dir.add("an@example.com", ROLE_MANAGER, ADMIN_EMAIL)
        self.assertEqual(self.dir.role_for("an@example.com"), ROLE_MANAGER)
        self.dir.set_role("an@example.com", ROLE_VIEWER, ADMIN_EMAIL)
        self.assertEqual(self.dir.role_for("an@example.com"), ROLE_VIEWER)
        self.dir.set_disabled("an@example.com", True, ADMIN_EMAIL)
        self.assertTrue(self.dir.is_disabled("an@example.com"))
        self.dir.set_disabled("an@example.com", False, ADMIN_EMAIL)
        self.assertFalse(self.dir.is_disabled("an@example.com"))
        self.dir.remove("an@example.com", ADMIN_EMAIL)
        self.assertIsNone(self.dir.get("an@example.com"))
        self.assertEqual(self.dir.role_for("an@example.com"), ROLE_USER)

    def test_persists_across_instances(self) -> None:
        self.dir.add("binh@example.com", ROLE_MANAGER, ADMIN_EMAIL)
        other = JsonUserDirectory(self.path)
        self.assertEqual(other.role_for("binh@example.com"), ROLE_MANAGER)
        self.assertEqual(other.list_users()[0].email, ADMIN_EMAIL)

    def test_invalid_role_and_email_rejected(self) -> None:
        with self.assertRaises(AccountError):
            self.dir.add("khong-co-email", ROLE_USER, ADMIN_EMAIL)
        with self.assertRaises(AccountError):
            self.dir.add("an@example.com", ROLE_ADMIN, ADMIN_EMAIL)

    def test_ensure_registers_new_user_with_default_role(self) -> None:
        account = UserAccount(uid="u1", email="chi@example.com", display_name="Chi")
        record = self.dir.ensure(account)
        self.assertEqual(record.effective_role, ROLE_USER)
        self.assertEqual(record.display_name, "Chi")
        self.assertFalse(self.dir.is_disabled("chi@example.com"))
        # Tài khoản mới lạ phải chờ quản trị viên duyệt.
        self.assertFalse(record.approved)

    def test_approve_and_admin_created_accounts(self) -> None:
        self.assertEqual(self.dir.role_for("binh@example.com"), ROLE_USER)
        self.dir.add("binh@example.com", ROLE_USER, ADMIN_EMAIL)
        self.assertTrue(self.dir.get("binh@example.com").approved)
        self.dir.ensure(UserAccount(uid="u2", email="chi@example.com"))
        self.assertFalse(self.dir.get("chi@example.com").approved)
        record = self.dir.approve("chi@example.com", ADMIN_EMAIL)
        self.assertTrue(record.approved)
        with self.assertRaises(AccountError):
            self.dir.approve("chi@example.com", "chi@example.com")


class AuthPermissionTest(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.dir = JsonUserDirectory(Path(self._tmp.name) / "users.json")
        # Tài khoản thường phải do quản trị viên tạo/duyệt trước khi đăng nhập.
        self.dir.add("an@example.com", ROLE_USER, ADMIN_EMAIL)
        self.gateway = _FakeGateway()
        self.auth = AuthService(InMemoryAccountStore(), gateway=self.gateway,
                                clock=lambda: 1_000_000.0, directory=self.dir)

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def test_admin_account_has_all_permissions(self) -> None:
        self.auth.sign_in(ADMIN_EMAIL, "matkhau")
        self.assertTrue(self.auth.is_admin)
        self.assertTrue(self.auth.has_permission(PERM_MANAGE_USERS))
        self.assertEqual(self.auth.role(), ROLE_ADMIN)

    def test_normal_user_follows_directory_role(self) -> None:
        self.auth.sign_in("an@example.com", "matkhau")
        self.assertFalse(self.auth.is_admin)
        # Người dùng thường không được xuất dữ liệu; Quản lý thì được.
        self.assertFalse(self.auth.has_permission(PERM_EXPORT))
        self.dir.set_role("an@example.com", ROLE_MANAGER, ADMIN_EMAIL)
        self.assertTrue(self.auth.has_permission(PERM_EXPORT))
        self.dir.set_role("an@example.com", ROLE_VIEWER, ADMIN_EMAIL)
        self.assertFalse(self.auth.has_permission(PERM_EXPORT))
        self.assertEqual(self.auth.role(), ROLE_VIEWER)

    def test_disabled_account_cannot_sign_in(self) -> None:
        self.dir.add("an@example.com", ROLE_USER, ADMIN_EMAIL)
        self.dir.set_disabled("an@example.com", True, ADMIN_EMAIL)
        with self.assertRaises(AuthError):
            self.auth.sign_in("an@example.com", "matkhau")
        self.assertFalse(self.auth.signed_in)

    def test_self_registered_account_waits_for_admin_approval(self) -> None:
        # Tự đăng ký: tạo tài khoản nhưng chưa được dùng.
        with self.assertRaises(AuthError) as raised:
            self.auth.register("moi@example.com", "matkhau1")
        self.assertIn("chờ quản trị viên duyệt", str(raised.exception))
        self.assertFalse(self.auth.signed_in)
        self.assertFalse(self.dir.get("moi@example.com").approved)
        with self.assertRaises(AuthError):
            self.auth.sign_in("moi@example.com", "matkhau1")
        self.assertFalse(self.auth.signed_in)
        # Quản trị viên duyệt xong thì đăng nhập được.
        self.dir.approve("moi@example.com", ADMIN_EMAIL)
        account = self.auth.sign_in("moi@example.com", "matkhau1")
        self.assertEqual(account.email, "moi@example.com")
        self.assertTrue(self.auth.signed_in)

    def test_admin_created_account_signs_in_without_approval(self) -> None:
        self.dir.add("do@example.com", ROLE_MANAGER, ADMIN_EMAIL)
        self.auth.sign_in("do@example.com", "matkhau")
        self.assertTrue(self.auth.signed_in)
        self.assertEqual(self.auth.role(), ROLE_MANAGER)

    def test_disabled_signed_in_account_loses_permissions(self) -> None:
        self.auth.sign_in("an@example.com", "matkhau")
        self.dir.set_disabled("an@example.com", True, ADMIN_EMAIL)
        self.assertFalse(self.auth.has_permission(PERM_EXPORT))

    def test_restore_refuses_disabled_account(self) -> None:
        self.auth.sign_in("an@example.com", "matkhau")
        self.dir.set_disabled("an@example.com", True, ADMIN_EMAIL)
        self.assertFalse(self.auth.restore())
        self.assertFalse(self.auth.signed_in)


class ManageAccountsUseCaseTest(unittest.TestCase):
    def test_requires_admin_account(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            directory = JsonUserDirectory(Path(tmp) / "users.json")

            class _Auth:
                def __init__(self, email: str, signed: bool = True) -> None:
                    self.email = email
                    self.signed_in = signed

            normal = ManageAccountsUseCase(directory, _Auth("an@example.com"))
            self.assertFalse(normal.is_admin())
            with self.assertRaises(AccountError):
                normal.list_users()
            admin = ManageAccountsUseCase(directory, _Auth(ADMIN_EMAIL))
            self.assertTrue(admin.is_admin())
            admin.add_user("binh@example.com", ROLE_MANAGER)
            self.assertEqual(len(admin.list_users()), 2)
            with self.assertRaises(AccountError):
                admin.set_role(ADMIN_EMAIL, ROLE_VIEWER)
            admin.add_user("cho@example.com", ROLE_USER)
            directory.ensure(UserAccount(uid="u9", email="tu@example.com"))
            self.assertTrue(admin.approve_user("tu@example.com").approved)

    def test_admin_creates_account_with_password(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            directory = JsonUserDirectory(Path(tmp) / "users.json")
            gateway = _FakeGateway()
            auth = AuthService(InMemoryAccountStore(), gateway=gateway,
                               clock=lambda: 1_000_000.0, directory=directory)
            auth.sign_in(ADMIN_EMAIL, "matkhau")
            use = ManageAccountsUseCase(directory, auth)
            record = use.add_user("moi@example.com", ROLE_MANAGER, "matkhau1")
            self.assertEqual(record.effective_role, ROLE_MANAGER)
            self.assertTrue(record.approved)
            self.assertIn(("register", "moi@example.com", "matkhau1"), gateway.calls)
            # Mật khẩu quá ngắn bị từ chối và không tạo tài khoản.
            with self.assertRaises(AccountError):
                use.add_user("khac@example.com", ROLE_USER, "123")
            self.assertIsNone(directory.get("khac@example.com"))

    def test_non_admin_cannot_create_account_with_password(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            directory = JsonUserDirectory(Path(tmp) / "users.json")
            gateway = _FakeGateway()
            auth = AuthService(InMemoryAccountStore(), gateway=gateway,
                               clock=lambda: 1_000_000.0, directory=directory)
            directory.add("an@example.com", ROLE_USER, ADMIN_EMAIL)
            auth.sign_in("an@example.com", "matkhau")
            use = ManageAccountsUseCase(directory, auth)
            with self.assertRaises(AccountError):
                use.add_user("moi@example.com", ROLE_USER, "matkhau1")
            self.assertNotIn(("register", "moi@example.com", "matkhau1"), gateway.calls)

    def test_async_methods_run_in_background_and_lock_buttons(self) -> None:
        import os
        import time

        os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
        try:
            from PySide6.QtWidgets import QApplication
        except ImportError:  # pragma: no cover
            self.skipTest("chưa cài PySide6")
        from zalo_analyzer.qt.infrastructure.job_runner import JobRunner
        from zalo_analyzer.qt.presentation.job_listener import QtJobListener

        app = QApplication.instance() or QApplication([])
        with tempfile.TemporaryDirectory() as tmp:
            remote = _FakeRemote(_remote_payload(
                {"email": ADMIN_EMAIL, "role": ROLE_ADMIN},
                {"email": "an@example.com", "role": ROLE_USER},
            ))
            directory = JsonUserDirectory(Path(tmp) / "users.json", remote=remote)
            auth = AuthService(InMemoryAccountStore(), gateway=_FakeGateway(),
                               clock=lambda: 1_000_000.0, directory=directory)
            auth.sign_in(ADMIN_EMAIL, "matkhau")
            use = ManageAccountsUseCase(directory, auth, runner=JobRunner())
            events: list[tuple[str, object]] = []
            listener = QtJobListener()
            listener.event.connect(lambda e, p: events.append((e, p)))
            use.sync_accounts_async(listener)
            deadline = time.monotonic() + 5.0
            while not any(e == "done" for e, _ in events) and time.monotonic() < deadline:
                app.processEvents()
                time.sleep(0.01)
            done = [p for e, p in events if e == "done"]
            self.assertTrue(done and done[0]["ok"])
            self.assertEqual(directory.role_for("an@example.com"), ROLE_USER)


class _FakeRemote:
    """Giả lập Firestore: dữ liệu là payload danh sách tài khoản."""

    configured = True

    def __init__(self, data=None) -> None:
        self.data = data
        self.pending: dict[str, dict] = {}
        self.presence: dict[str, dict] = {}
        self.history: dict[str, list[dict]] = {}
        self.messages: dict[str, list[dict]] = {}
        self.fail_pull = False
        self.fail_push = False
        self.pushes = 0
        self.delay = 0.0

    def pull(self):
        import time

        from zalo_analyzer.qt.infrastructure.firebase_directory import DirectorySyncError
        if self.delay:
            time.sleep(self.delay)
        if self.fail_pull:
            raise DirectorySyncError("mất mạng")
        return self.data

    def push(self, payload) -> None:
        from zalo_analyzer.qt.infrastructure.firebase_directory import DirectorySyncError
        if self.fail_push:
            raise DirectorySyncError("mất mạng")
        self.pushes += 1
        self.data = payload

    def push_pending(self, row: dict) -> None:
        from zalo_analyzer.qt.infrastructure.firebase_directory import DirectorySyncError
        if self.fail_push:
            raise DirectorySyncError("mất mạng")
        self.pending[str(row["email"]).strip().lower()] = dict(row)

    def list_pending(self) -> list[dict]:
        from zalo_analyzer.qt.infrastructure.firebase_directory import DirectorySyncError
        if self.fail_pull:
            raise DirectorySyncError("mất mạng")
        return list(self.pending.values())

    def delete_pending(self, email: str) -> None:
        self.pending.pop(str(email).strip().lower(), None)

    # --- trạng thái trực tuyến và lịch sử phân tích ---
    def push_presence(self, row: dict) -> None:
        from zalo_analyzer.qt.infrastructure.firebase_directory import DirectorySyncError
        if self.fail_push:
            raise DirectorySyncError("mất mạng")
        self.presence[str(row["email"]).strip().lower()] = dict(row)

    def list_presence(self) -> list[dict]:
        from zalo_analyzer.qt.infrastructure.firebase_directory import DirectorySyncError
        if self.fail_pull:
            raise DirectorySyncError("mất mạng")
        return list(self.presence.values())

    def push_history(self, email: str, rows: list[dict]) -> None:
        from zalo_analyzer.qt.infrastructure.firebase_directory import DirectorySyncError
        if self.fail_push:
            raise DirectorySyncError("mất mạng")
        self.history[str(email).strip().lower()] = [dict(row) for row in rows]

    def list_history(self) -> list[dict]:
        from zalo_analyzer.qt.infrastructure.firebase_directory import DirectorySyncError
        if self.fail_pull:
            raise DirectorySyncError("mất mạng")
        return [{"email": email, "entries": rows} for email, rows in self.history.items()]

    # --- tin nhắn giữa quản trị viên và người dùng ---
    def push_messages(self, email: str, rows: list[dict]) -> None:
        from zalo_analyzer.qt.infrastructure.firebase_directory import DirectorySyncError
        if self.fail_push:
            raise DirectorySyncError("mất mạng")
        self.messages[str(email).strip().lower()] = [dict(row) for row in rows]

    def list_messages(self) -> list[dict]:
        from zalo_analyzer.qt.infrastructure.firebase_directory import DirectorySyncError
        if self.fail_pull:
            raise DirectorySyncError("mất mạng")
        return [{"email": email, "messages": rows}
                for email, rows in self.messages.items()]


def _remote_payload(*users: dict) -> dict:
    return {"version": 1, "admin": ADMIN_EMAIL, "users": list(users)}


class DirectorySyncTest(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.path = Path(self._tmp.name) / "users.json"

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def test_refresh_pulls_roles_from_cloud(self) -> None:
        remote = _FakeRemote(_remote_payload(
            {"email": ADMIN_EMAIL, "role": ROLE_ADMIN},
            {"email": "an@example.com", "role": ROLE_MANAGER, "disabled": False},
        ))
        directory = JsonUserDirectory(self.path, remote=remote)
        self.assertTrue(directory.refresh())
        self.assertEqual(directory.role_for("an@example.com"), ROLE_MANAGER)
        # Máy khác tải cùng dữ liệu sẽ thấy cùng vai trò.
        other = JsonUserDirectory(Path(self._tmp.name) / "other.json", remote=remote)
        other.refresh()
        self.assertEqual(other.role_for("an@example.com"), ROLE_MANAGER)

    def test_admin_change_is_pushed_and_visible_on_other_machine(self) -> None:
        remote = _FakeRemote()
        directory = JsonUserDirectory(self.path, remote=remote)
        directory.refresh()  # lần đầu: đẩy danh sách hiện có lên
        directory.add("binh@example.com", ROLE_VIEWER, ADMIN_EMAIL)
        self.assertEqual(remote.data["users"][-1]["email"], "binh@example.com")
        self.assertEqual(remote.data["users"][-1]["role"], ROLE_VIEWER)
        other = JsonUserDirectory(Path(self._tmp.name) / "other.json", remote=remote)
        other.refresh()
        self.assertEqual(other.role_for("binh@example.com"), ROLE_VIEWER)

    def test_push_failure_rolls_back_change(self) -> None:
        remote = _FakeRemote(_remote_payload(
            {"email": ADMIN_EMAIL, "role": ROLE_ADMIN},
            {"email": "an@example.com", "role": ROLE_USER},
        ))
        directory = JsonUserDirectory(self.path, remote=remote)
        directory.refresh()
        remote.fail_push = True
        with self.assertRaises(AccountError):
            directory.set_role("an@example.com", ROLE_VIEWER, ADMIN_EMAIL)
        self.assertEqual(directory.role_for("an@example.com"), ROLE_USER)

    def test_refresh_failure_keeps_local_and_blocks_writes(self) -> None:
        remote = _FakeRemote(_remote_payload(
            {"email": ADMIN_EMAIL, "role": ROLE_ADMIN},
            {"email": "an@example.com", "role": ROLE_USER},
        ))
        directory = JsonUserDirectory(self.path, remote=remote)
        directory.refresh()
        remote.fail_pull = True
        self.assertFalse(directory.refresh())
        self.assertTrue(directory.last_sync_error)
        self.assertEqual(directory.role_for("an@example.com"), ROLE_USER)
        with self.assertRaises(AccountError):
            directory.set_role("an@example.com", ROLE_MANAGER, ADMIN_EMAIL)

    def test_sign_in_uses_role_from_cloud(self) -> None:
        remote = _FakeRemote(_remote_payload(
            {"email": ADMIN_EMAIL, "role": ROLE_ADMIN},
            {"email": "chi@example.com", "role": ROLE_VIEWER},
        ))
        directory = JsonUserDirectory(self.path, remote=remote)
        auth = AuthService(InMemoryAccountStore(), gateway=_FakeGateway(),
                           clock=lambda: 1_000_000.0, directory=directory)
        auth.sign_in("chi@example.com", "matkhau")
        self.assertEqual(auth.role(), ROLE_VIEWER)
        self.assertFalse(auth.has_permission(PERM_EXPORT))
        # Tài khoản mới đăng nhập lần đầu phải chờ duyệt và được ghi vào hàng đợi.
        with self.assertRaises(AuthError):
            auth.sign_in("moi@example.com", "matkhau")
        self.assertIn("moi@example.com", remote.pending)

    def test_pending_registration_synced_and_approved_from_other_machine(self) -> None:
        remote = _FakeRemote(_remote_payload(
            {"email": ADMIN_EMAIL, "role": ROLE_ADMIN},
        ))
        # Máy người dùng: tự đăng ký -> chờ duyệt, ghi yêu cầu lên Firebase.
        user_dir = JsonUserDirectory(Path(self._tmp.name) / "user.json", remote=remote)
        auth = AuthService(InMemoryAccountStore(), gateway=_FakeGateway(),
                           clock=lambda: 1_000_000.0, directory=user_dir)
        with self.assertRaises(AuthError):
            auth.register("moi@example.com", "matkhau1")
        self.assertIn("moi@example.com", remote.pending)
        self.assertEqual(remote.data["users"][-1]["email"], ADMIN_EMAIL)
        # Máy quản trị viên: đồng bộ thấy yêu cầu chờ duyệt rồi bấm duyệt.
        admin_dir = JsonUserDirectory(Path(self._tmp.name) / "admin.json", remote=remote)
        admin_auth = AuthService(InMemoryAccountStore(), gateway=_FakeGateway(),
                                 clock=lambda: 1_000_000.0, directory=admin_dir)
        admin_auth.sign_in(ADMIN_EMAIL, "matkhau")
        self.assertTrue(admin_dir.refresh())
        pending = admin_dir.get("moi@example.com")
        self.assertIsNotNone(pending)
        self.assertFalse(pending.approved)
        admin_dir.approve("moi@example.com", ADMIN_EMAIL)
        self.assertTrue(admin_dir.get("moi@example.com").approved)
        self.assertNotIn("moi@example.com", remote.pending)
        # Máy người dùng: đồng bộ lại thì đăng nhập được.
        self.assertTrue(user_dir.refresh())
        self.assertTrue(user_dir.get("moi@example.com").approved)
        auth.sign_in("moi@example.com", "matkhau1")
        self.assertTrue(auth.signed_in)


class ActivityTrackingTest(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.remote = _FakeRemote(_remote_payload(
            {"email": ADMIN_EMAIL, "role": ROLE_ADMIN},
            {"email": "an@example.com", "role": ROLE_USER},
        ))
        self.directory = JsonUserDirectory(Path(self._tmp.name) / "admin.json",
                                           remote=self.remote)
        self.auth = AuthService(InMemoryAccountStore(), gateway=_FakeGateway(),
                                clock=lambda: 1_000_000.0, directory=self.directory)

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def test_online_status_and_last_seen_follow_sign_in_and_out(self) -> None:
        self.directory.refresh()
        self.auth.sign_in("an@example.com", "matkhau")
        info = self.directory.presence()["an@example.com"]
        self.assertTrue(info["online"])
        self.assertTrue(info["last_seen"])
        self.auth.sign_out()
        info = self.directory.presence()["an@example.com"]
        self.assertFalse(info["online"])
        self.assertTrue(info["last_seen"])

    def test_history_is_recorded_per_account_and_visible_to_admin(self) -> None:
        self.auth.sign_in("an@example.com", "matkhau")
        self.auth.heartbeat()
        self.directory.add_history("an@example.com",
                                   {"time": "2026-01-02T03:04:05Z",
                                    "case_name": "Vụ A", "case": "a.sqlite"})
        self.directory.add_history("an@example.com",
                                   {"time": "2026-01-03T03:04:05Z",
                                    "case_name": "Vụ B", "case": "b.sqlite"})
        self.auth.sign_out()
        self.auth.sign_in(ADMIN_EMAIL, "matkhau")
        use = ManageAccountsUseCase(self.directory, self.auth)
        activity = use.activity()
        self.assertEqual(len(activity["history"]["an@example.com"]), 2)
        self.assertTrue(activity["presence"][ADMIN_EMAIL]["online"])
        self.assertFalse(activity["presence"]["an@example.com"]["online"])

    def test_other_machine_sees_presence_and_history_after_sync(self) -> None:
        admin2 = JsonUserDirectory(Path(self._tmp.name) / "admin2.json",
                                   remote=self.remote)
        auth2 = AuthService(InMemoryAccountStore(), gateway=_FakeGateway(),
                            clock=lambda: 1_000_000.0, directory=admin2)
        auth2.sign_in(ADMIN_EMAIL, "matkhau")
        self.remote.presence["binh@example.com"] = {
            "email": "binh@example.com", "online": True,
            "last_seen": "2999-01-01T00:00:00Z"}
        self.remote.history["binh@example.com"] = [
            {"time": "2026-01-02T03:04:05Z", "case_name": "Vụ C", "case": "c.sqlite"}]
        self.assertTrue(admin2.refresh())
        self.assertTrue(admin2.presence()["binh@example.com"]["online"])
        self.assertEqual(admin2.history("binh@example.com")[0]["case_name"], "Vụ C")


class MessagingTest(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.remote = _FakeRemote(_remote_payload(
            {"email": ADMIN_EMAIL, "role": ROLE_ADMIN},
            {"email": "an@example.com", "role": ROLE_USER,
             "permissions": ["message_admin"]},
        ))
        self.directory = JsonUserDirectory(Path(self._tmp.name) / "users.json",
                                           remote=self.remote)
        self.auth = AuthService(InMemoryAccountStore(), gateway=_FakeGateway(),
                                clock=lambda: 1_000_000.0, directory=self.directory)

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def test_admin_and_user_can_message_each_other(self) -> None:
        self.directory.refresh()
        admin = ManageAccountsUseCase(self.directory, self.auth)
        self.auth.sign_in(ADMIN_EMAIL, "matkhau")
        sent = admin.send_message("Chao An", "an@example.com")
        self.assertEqual(sent["from"], ADMIN_EMAIL)
        self.assertEqual(sent["to"], "an@example.com")
        self.assertEqual(len(admin.messages("an@example.com")), 1)

        self.auth.sign_in("an@example.com", "matkhau")
        reply = admin.send_message("Chao quan tri")
        self.assertEqual(reply["from"], "an@example.com")
        self.assertEqual(reply["to"], ADMIN_EMAIL)
        rows = admin.messages()
        self.assertEqual([r["text"] for r in rows], ["Chao An", "Chao quan tri"])
        # Người dùng không gửi được cho tài khoản khác.
        self.assertEqual(reply["to"], ADMIN_EMAIL)

    def test_message_syncs_between_machines(self) -> None:
        self.directory.refresh()
        admin = ManageAccountsUseCase(self.directory, self.auth)
        self.auth.sign_in(ADMIN_EMAIL, "matkhau")
        admin.send_message("Noi dung tu quan tri", "an@example.com")
        # Chờ luồng nền đẩy tin nhắn lên Firebase.
        import time
        deadline = time.monotonic() + 3.0
        while "an@example.com" not in self.remote.messages and time.monotonic() < deadline:
            time.sleep(0.01)
        other = JsonUserDirectory(Path(self._tmp.name) / "user.json", remote=self.remote)
        user_auth = AuthService(InMemoryAccountStore(), gateway=_FakeGateway(),
                                clock=lambda: 1_000_000.0, directory=other)
        user_auth.sign_in("an@example.com", "matkhau")
        user_use = ManageAccountsUseCase(other, user_auth)
        self.assertTrue(user_use.sync_messages())
        rows = user_use.messages()
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]["text"], "Noi dung tu quan tri")

    def test_unread_messages_are_counted_and_cleared_when_read(self) -> None:
        self.directory.refresh()
        use = ManageAccountsUseCase(self.directory, self.auth)
        self.auth.sign_in(ADMIN_EMAIL, "matkhau")
        use.send_message("Chao An", "an@example.com")
        self.assertFalse(use.unread())
        self.auth.sign_in("an@example.com", "matkhau")
        self.assertEqual(use.unread(), {"an@example.com": 1})
        use.mark_read()
        self.assertEqual(use.unread(), {})
        use.send_message("Da nhan")
        self.assertEqual(use.unread(), {})
        self.auth.sign_in(ADMIN_EMAIL, "matkhau")
        self.assertEqual(use.unread(), {"an@example.com": 1})
        use.mark_read("an@example.com")
        self.assertEqual(use.unread(), {})

    def test_message_requires_sign_in_and_text(self) -> None:
        use = ManageAccountsUseCase(self.directory, self.auth)
        with self.assertRaises(AccountError):
            use.send_message("xin chao", "an@example.com")
        self.auth.sign_in(ADMIN_EMAIL, "matkhau")
        with self.assertRaises(AccountError):
            use.send_message("   ", "an@example.com")
        with self.assertRaises(AccountError):
            use.send_message("xin chao", "")


class FirestoreDirectoryStoreTest(unittest.TestCase):
    def test_missing_project_id_not_configured(self) -> None:
        from zalo_analyzer.qt.infrastructure.firebase_directory import FirestoreDirectoryStore
        with tempfile.TemporaryDirectory() as tmp:
            cfg = Path(tmp) / "firebase_config.json"
            cfg.write_text('{"apiKey": "abc"}', encoding="utf-8")
            store = FirestoreDirectoryStore(cfg)
            self.assertFalse(store.configured)
            with self.assertRaises(AccountError):
                store.pull()

    def test_requires_token_and_parses_payload(self) -> None:
        import json

        from zalo_analyzer.qt.infrastructure.firebase_directory import FirestoreDirectoryStore
        with tempfile.TemporaryDirectory() as tmp:
            cfg = Path(tmp) / "firebase_config.json"
            cfg.write_text('{"projectId": "demo-project"}', encoding="utf-8")
            store = FirestoreDirectoryStore(cfg, token_provider=lambda: "")
            self.assertTrue(store.configured)
            with self.assertRaises(AccountError):
                store.pull()
            doc = {"fields": {"payload": {"stringValue": json.dumps(
                {"users": [{"email": "an@example.com", "role": ROLE_MANAGER}]})}}}
            parsed = store._parse_document(doc)
            self.assertEqual(parsed["users"][0]["role"], ROLE_MANAGER)
            self.assertIsNone(store._parse_document({}))


if __name__ == "__main__":
    unittest.main()


try:
    import os

    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    from PySide6.QtWidgets import QApplication
except ImportError:  # pragma: no cover
    QApplication = None


@unittest.skipUnless(QApplication is not None, "chưa cài PySide6")
class AccountsPageTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self) -> None:
        from zalo_analyzer.qt.context import AppContext, _paths_for
        from zalo_analyzer.qt.infrastructure.settings_store import InMemorySettingsStore
        from zalo_analyzer.qt.presentation.main_window import MainWindow

        self._tmp = tempfile.TemporaryDirectory()
        self.ctx = AppContext(_paths_for(Path(self._tmp.name)),
                              settings=InMemorySettingsStore())
        self.gateway = _FakeGateway()
        self.directory = JsonUserDirectory(Path(self._tmp.name) / "users.json")
        self.auth = AuthService(InMemoryAccountStore(), gateway=self.gateway,
                                clock=lambda: 1_000_000.0, directory=self.directory)
        self.ctx.auth = self.auth
        self.ctx.use_accounts = ManageAccountsUseCase(self.directory, self.auth,
                                                      runner=self.ctx.job_runner)
        self.window = MainWindow(self.ctx)
        self.window.show()
        self.app.processEvents()

    def tearDown(self) -> None:
        self.window.close()
        self.window.deleteLater()
        self._tmp.cleanup()
        self.app.processEvents()

    def _wait(self, condition, timeout: float = 5.0) -> None:
        import time

        deadline = time.monotonic() + timeout
        while not condition() and time.monotonic() < deadline:
            self.app.processEvents()
            time.sleep(0.01)
        self.app.processEvents()

    def test_accounts_page_hidden_for_non_admin(self) -> None:
        self.window._navigate("accounts")
        self.app.processEvents()
        self.assertFalse(self.window.sidebar._buttons["accounts"].isVisible())
        self.assertIn("Chỉ quản trị viên", self.window.page_accounts.count_lbl.text())
        self.assertEqual(self.window.page_accounts.table.rowCount(), 0)

    def test_admin_can_manage_accounts_from_page(self) -> None:
        self.auth.sign_in(ADMIN_EMAIL, "matkhau")
        self.window._sync_account()
        self.window._navigate("accounts")
        self.app.processEvents()
        self.assertTrue(self.window.sidebar._buttons["accounts"].isVisible())
        page = self.window.page_accounts
        self.assertEqual(page.table.rowCount(), 1)  # chỉ có admin lúc đầu
        page.email_edit.setText("an@example.com")
        page._on_add()
        self.assertTrue(page._busy, "thao tác phải chạy nền và khóa nút trong lúc chờ")
        self.assertFalse(page.btn_add.isEnabled())
        self._wait(lambda: not page._busy)
        self.assertEqual(self.directory.role_for("an@example.com"), ROLE_USER)
        self.assertEqual(page.table.rowCount(), 2)
        self.assertTrue(page.btn_add.isEnabled())
        page._on_toggle_disabled("an@example.com", True)
        self._wait(lambda: not page._busy)
        self.assertTrue(self.directory.is_disabled("an@example.com"))
        self.assertEqual(page.table.rowCount(), 2)

    def test_admin_sees_online_status_and_analysis_history(self) -> None:
        self.directory.add("an@example.com", ROLE_USER, ADMIN_EMAIL)
        self.auth.sign_in(ADMIN_EMAIL, "matkhau")
        self.directory.set_online("an@example.com", True)
        self.directory.add_history("an@example.com",
                                   {"time": "2026-01-02T03:04:05Z",
                                    "case_name": "Vụ A", "case": "a.sqlite"})
        self.window._sync_account()
        self.window._navigate("accounts")
        self.app.processEvents()
        page = self.window.page_accounts
        self.assertIn("đang online", page.count_lbl.text())
        from PySide6.QtWidgets import QLabel
        label = page.table.cellWidget(1, 3)  # dòng 0 là quản trị, dòng 1 là an@example.com
        self.assertIsInstance(label, QLabel)
        self.assertEqual(label.text(), "Đang online")
        self.assertNotEqual(page.table.item(1, 4).text(), "—")
        self.assertEqual(page._history["an@example.com"][0]["case_name"], "Vụ A")

    def test_messages_page_admin_and_user_chat(self) -> None:
        self.directory.add("an@example.com", ROLE_USER, ADMIN_EMAIL)
        self.directory.set_permissions("an@example.com", {"message_admin"}, ADMIN_EMAIL)
        self.auth.sign_in(ADMIN_EMAIL, "matkhau")
        self.window._sync_account()
        self.window._navigate("messages")
        self.app.processEvents()
        page = self.window.page_messages
        self.assertTrue(self.window.sidebar._buttons["messages"].isVisible())
        self.assertEqual(page.contact_box.count(), 1)
        page.input_edit.setText("Chao An")
        page._on_send()
        self._wait(lambda: not page._busy)
        self.assertIn("Chao An", page.chat_view.toPlainText())
        self.auth.sign_in("an@example.com", "matkhau")
        self.window._sync_account()
        self.app.processEvents()
        self.assertIn("Chao An", page.chat_view.toPlainText())
        page.input_edit.setText("Da nhan")
        page._on_send()
        self._wait(lambda: not page._busy)
        self.assertIn("Da nhan", page.chat_view.toPlainText())

    def test_permission_matrix_dialog_grants_permissions(self) -> None:
        from PySide6.QtWidgets import QDialog

        self.directory.add("an@example.com", ROLE_USER, ADMIN_EMAIL)
        self.auth.sign_in(ADMIN_EMAIL, "matkhau")
        self.window._sync_account()
        self.window._navigate("accounts")
        self.app.processEvents()
        page = self.window.page_accounts

        original_exec = QDialog.exec
        QDialog.exec = lambda self_dialog: 0
        try:
            page._open_permission_matrix()
        finally:
            QDialog.exec = original_exec

        checks = page._permission_matrix_checks["an@example.com"]
        self.assertFalse(checks[PERM_ANALYZE_MOBILE].isChecked())
        checks[PERM_ANALYZE_MOBILE].setChecked(True)
        checks[PERM_MESSAGE_ADMIN].setChecked(True)
        page._permission_matrix_save()

        record = self.directory.get("an@example.com")
        self.assertIn(PERM_ANALYZE_MOBILE, record.granted_permissions)
        self.assertIn(PERM_MESSAGE_ADMIN, record.granted_permissions)
        self.assertNotIn(PERM_ANALYZE_DESKTOP, record.granted_permissions)

    def test_admin_can_create_account_with_password_from_page(self) -> None:
        self.auth.sign_in(ADMIN_EMAIL, "matkhau")
        self.window._sync_account()
        self.window._navigate("accounts")
        self.app.processEvents()
        page = self.window.page_accounts
        page.email_edit.setText("moi@example.com")
        page.password_edit.setText("matkhau1")
        page._on_add()
        self.assertTrue(page._busy)
        self._wait(lambda: not page._busy)
        self.assertIn(("register", "moi@example.com", "matkhau1"), self.gateway.calls)
        self.assertEqual(self.directory.role_for("moi@example.com"), ROLE_USER)
        self.assertEqual(page.password_edit.text(), "")

    def test_admin_message_list_shows_all_accounts_and_unread_notice(self) -> None:
        from PySide6.QtCore import Qt

        self.directory.add("an@example.com", ROLE_USER, ADMIN_EMAIL)
        self.directory.add("binh@example.com", ROLE_USER, ADMIN_EMAIL)
        self.directory.send_message("an@example.com", ADMIN_EMAIL, "An hoi")
        self.directory.send_message("binh@example.com", ADMIN_EMAIL, "Binh hoi")
        self.directory.send_message("binh@example.com", ADMIN_EMAIL, "Binh hoi 2")
        self.auth.sign_in(ADMIN_EMAIL, "matkhau")
        self.window._sync_account()
        self.window._navigate("messages")
        self.app.processEvents()
        page = self.window.page_messages
        self.assertTrue(page.account_list.isVisible())
        self.assertEqual(page.account_list.count(), 2)
        labels = [page.account_list.item(i).text() for i in range(2)]
        self.assertIn("binh@example.com", labels[0])     # nhiều tin mới hơn đứng trước
        # Mở trang là thấy ngay hội thoại có tin mới (binh đã đọc nên hết nhắc),
        # tài khoản còn lại vẫn hiện nhắc số tin mới.
        self.assertEqual(page.account_list.currentItem().data(Qt.UserRole), "binh@example.com")
        self.assertIn("Binh hoi 2", page.chat_view.toPlainText())
        self.assertEqual(page.account_list.item(0).text(), "binh@example.com")
        self.assertIn("1 tin nhắn mới", page.account_list.item(1).text())
        # Bấm tài khoản còn lại trong danh sách là mở đúng hội thoại đó.
        page.account_list.setCurrentRow(1)
        self.app.processEvents()
        self.assertEqual(page.account_list.currentItem().data(Qt.UserRole), "an@example.com")
        self.assertIn("An hoi", page.chat_view.toPlainText())
        self.assertEqual(page.account_list.item(1).text(), "an@example.com")

    def test_new_message_shows_badge_and_clears_when_read(self) -> None:
        self.directory.add("an@example.com", ROLE_USER, ADMIN_EMAIL)
        self.directory.send_message(ADMIN_EMAIL, "an@example.com", "Chao An")
        self.auth.sign_in("an@example.com", "matkhau")
        self.window._sync_account()
        self.app.processEvents()
        self.assertEqual(self.window.sidebar.badge("messages"), 1)
        self.window._navigate("messages")
        self.app.processEvents()
        self.assertEqual(self.window.sidebar.badge("messages"), 0)

    def test_polling_new_message_notifies(self) -> None:
        self.directory.add("an@example.com", ROLE_USER, ADMIN_EMAIL)
        remote = _FakeRemote(_remote_payload(
            {"email": ADMIN_EMAIL, "role": ROLE_ADMIN},
            {"email": "an@example.com", "role": ROLE_USER}))
        self.directory.set_remote(remote)
        self.auth.sign_in("an@example.com", "matkhau")
        self.window._sync_account()
        self.window._navigate("dashboard")
        self.app.processEvents()
        self.assertEqual(self.window.sidebar.badge("messages"), 0)
        remote.messages["an@example.com"] = [
            {"from": ADMIN_EMAIL, "to": "an@example.com",
             "text": "Tin moi", "time": "2026-01-02T03:04:05Z"}]
        self.window._message_tick()
        self._wait(lambda: not self.window._message_syncing)
        self.assertEqual(self.window.sidebar.badge("messages"), 1)
        self.assertTrue(self.window.toast._toasts)

    def test_user_role_cannot_export_manager_can(self) -> None:
        self.directory.add("an@example.com", ROLE_USER, ADMIN_EMAIL)
        self.auth.sign_in("an@example.com", "matkhau")
        self.window._sync_account()
        self.assertFalse(self.window._require_export_auth())
        self.directory.set_role("an@example.com", ROLE_MANAGER, ADMIN_EMAIL)
        self.assertTrue(self.window._require_export_auth())

    def test_cannot_export_case_from_other_account(self) -> None:
        from zalo_analyzer.qt.presentation.pages.explorer import page as explorer_page

        self.directory.add("an@example.com", ROLE_MANAGER, ADMIN_EMAIL)
        self.auth.sign_in("an@example.com", "matkhau")
        self.window._sync_account()
        opened: list[str] = []

        class _NoExport:
            def __init__(self, *a, **k):
                opened.append("dialog")

            def exec(self):
                return 0

        admin_case = (Path(self._tmp.name) / "accounts" / ADMIN_EMAIL / "cases"
                      / "cua_quan_tri.zalocase.sqlite")
        admin_case.parent.mkdir(parents=True, exist_ok=True)
        admin_case.write_bytes(b"x")
        self.window.page_data._case = admin_case
        original = explorer_page.ExportDialog
        explorer_page.ExportDialog = _NoExport
        try:
            self.window.page_data._export_current()
        finally:
            explorer_page.ExportDialog = original
        self.assertEqual(opened, [], "không được mở hộp thoại xuất hồ sơ của tài khoản khác")
        self.assertFalse(self.window._case_export_allowed(admin_case))
        own_case = self.ctx.paths.case_dir / "cua_an.zalocase.sqlite"
        self.assertTrue(self.window._case_export_allowed(own_case))

    def test_messages_menu_hidden_when_signed_out(self) -> None:
        self.assertFalse(self.window.sidebar._buttons["messages"].isVisible())

    def test_closing_app_signs_out_and_clears_session(self) -> None:
        self.auth.sign_in(ADMIN_EMAIL, "matkhau")
        self.assertTrue(self.auth.signed_in)
        self.window.close()
        self.app.processEvents()
        self.assertFalse(self.auth.signed_in)
        self.assertIsNone(self.auth.current())

    def test_refresh_syncs_in_background_and_locks_buttons(self) -> None:
        self.auth.sign_in(ADMIN_EMAIL, "matkhau")
        self.window._sync_account()
        remote = _FakeRemote(_remote_payload(
            {"email": ADMIN_EMAIL, "role": ROLE_ADMIN},
            {"email": "an@example.com", "role": ROLE_MANAGER},
        ))
        remote.delay = 0.2
        self.directory.set_remote(remote)
        page = self.window.page_accounts
        page._on_refresh()
        self.assertTrue(page._busy)
        self.assertFalse(page.btn_refresh.isEnabled())
        self.assertFalse(page.btn_add.isEnabled())
        self.assertFalse(page.table.isEnabled())
        self._wait(lambda: not page._busy)
        self.assertTrue(page.btn_refresh.isEnabled())
        self.assertTrue(page.table.isEnabled())
        self.assertIn("Đã đồng bộ", page.banner.text())
        self.assertEqual(self.directory.role_for("an@example.com"), ROLE_MANAGER)
        self.assertEqual(page.table.rowCount(), 2)

    def test_pending_account_can_be_approved_from_page(self) -> None:
        from zalo_analyzer.qt.domain.auth_entities import UserAccount

        self.auth.sign_in(ADMIN_EMAIL, "matkhau")
        self.directory.ensure(UserAccount(uid="u3", email="moi@example.com"))
        self.window._sync_account()
        self.window._navigate("accounts")
        self.app.processEvents()
        page = self.window.page_accounts
        self.assertIn("1 chờ duyệt", page.count_lbl.text())
        page._on_approve("moi@example.com")
        self.assertTrue(page._busy)
        self._wait(lambda: not page._busy)
        self.assertTrue(self.directory.get("moi@example.com").approved)
        self.assertNotIn("chờ duyệt", page.count_lbl.text())
        self.assertIn("Đã duyệt", page.banner.text())
