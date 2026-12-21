"""MainWindow: khung ứng dụng PySide6 (sidebar + header + các page)."""
from __future__ import annotations

import contextlib
from pathlib import Path
from typing import TYPE_CHECKING

from PySide6.QtCore import Qt, QTimer
from PySide6.QtGui import QKeySequence, QShortcut
from PySide6.QtWidgets import (
    QApplication,
    QFrame,
    QHBoxLayout,
    QMainWindow,
    QMenu,
    QMessageBox,
    QScrollArea,
    QStackedWidget,
    QStatusBar,
    QVBoxLayout,
    QWidget,
)

from zalo_analyzer.config.constants import APP_AUTHOR, APP_NAME, APP_VERSION
from zalo_analyzer.core.store.case_store import CaseSchemaError

from ..domain.auth_entities import ADMIN_EMAIL, PERMISSION_LABELS
from .components.header import AppHeader
from .components.sidebar import Sidebar
from .components.toast import ToastHost
from .dialogs import LoginDialog, NewCaseDialog
from .job_listener import QtJobListener
from .navigation import NAV_ITEMS, page_meta
from .pages import (
    AccountsPage,
    AnalyzePage,
    CasesPage,
    DashboardPage,
    DesktopPage,
    EvidencePage,
    ExplorerPage,
    MessagesPage,
    RecoveryPage,
    ReportsPage,
    SettingsPage,
    WebStoragePage,
)
from .theme.icons import app_icon
from .theme.qss import build_qss
from .theme.tokens import Theme, set_theme

if TYPE_CHECKING:
    from ..context import AppContext

class MainWindow(QMainWindow):
    """Cửa sổ chính của Zalo Analyzer (giao diện PySide6)."""

    def __init__(self, ctx: AppContext) -> None:
        super().__init__()
        self._ctx = ctx
        self._navigating = False
        set_theme(ctx.theme)

        self.setWindowTitle(f"{APP_NAME} {APP_VERSION} — {APP_AUTHOR}")
        self.setWindowIcon(app_icon())
        self.resize(1440, 900)
        self.setMinimumSize(1080, 700)

        central = QWidget()
        root = QHBoxLayout(central)
        root.setContentsMargins(0, 0, 0, 0)
        root.setSpacing(0)

        self.sidebar = Sidebar(NAV_ITEMS, initial_key="dashboard",
                               expanded=not ctx.sidebar_collapsed)
        root.addWidget(self.sidebar)

        right = QWidget()
        right_layout = QVBoxLayout(right)
        right_layout.setContentsMargins(0, 0, 0, 0)
        right_layout.setSpacing(0)

        self.header = AppHeader(*page_meta("dashboard"))
        right_layout.addWidget(self.header)

        self.stack = QStackedWidget()
        right_layout.addWidget(self.stack, 1)
        root.addWidget(right, 1)

        self.toast = ToastHost(central)
        self.setCentralWidget(central)

        self._pages: dict[str, QWidget] = {}
        self._build_pages()
        self._wire()
        self._setup_shortcuts()

        bar = QStatusBar()
        bar.setSizeGripEnabled(True)
        self.setStatusBar(bar)
        self.statusBar().showMessage("Dữ liệu: " + str(ctx.paths.data_dir))

        self.header.set_theme_icon(ctx.theme == Theme.DARK.value)
        self._apply_qss(ctx.theme)
        self._navigate("dashboard")

    # ------------------------------------------------------------- building
    def _build_pages(self) -> None:
        self.page_dashboard = DashboardPage(self._ctx)
        self.page_cases = CasesPage(self._ctx)
        self.page_evidence = EvidencePage(self._ctx)
        self.page_analyze = AnalyzePage(self._ctx)
        self.page_desktop = DesktopPage(self._ctx)
        self.page_data = ExplorerPage(self._ctx)
        self.page_recovery = RecoveryPage(self._ctx)
        self.page_web_storage = WebStoragePage(self._ctx)
        self.page_reports = ReportsPage(self._ctx)
        self.page_messages = MessagesPage(self._ctx)
        self.page_accounts = AccountsPage(self._ctx)
        self.page_settings = SettingsPage(self._ctx)

        for key, page in (
            ("dashboard", self.page_dashboard),
            ("cases", self.page_cases),
            ("evidence", self.page_evidence),
            ("analyze", self.page_analyze),
            ("desktop", self.page_desktop),
            ("data", self.page_data),
            ("recovery", self.page_recovery),
            ("web_storage", self.page_web_storage),
            ("reports", self.page_reports),
            ("messages", self.page_messages),
            ("accounts", self.page_accounts),
            ("settings", self.page_settings),
        ):
            self._pages[key] = self._scrollable(page)
            self.stack.addWidget(self._pages[key])

    @staticmethod
    def _scrollable(page: QWidget) -> QScrollArea:
        """Bọc trang trong vùng cuộn: thu nhỏ cửa sổ thì cuộn, không ép widget chồng lên nhau."""
        area = QScrollArea()
        area.setObjectName("PageScroll")
        area.setWidgetResizable(True)
        area.setFrameShape(QFrame.NoFrame)
        area.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAsNeeded)
        area.setVerticalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAsNeeded)
        area.setWidget(page)
        return area

    def _wire(self) -> None:
        self.sidebar.itemSelected.connect(self._navigate)
        self.sidebar.collapsedChanged.connect(self._on_sidebar_collapsed)
        self.header.searchChanged.connect(self._on_search)
        self.header.themeToggleRequested.connect(self._toggle_theme)
        self.header.notificationsRequested.connect(self._show_jobs)
        self.header.createRequested.connect(self._create_case)

        self.page_dashboard.case_open_requested.connect(self._open_case)
        self.page_cases.case_open_requested.connect(self._open_case)
        self.page_cases.case_deleted.connect(self._on_case_deleted)
        self.page_cases.case_state_changed.connect(self._on_case_state_changed)
        self.page_cases.case_updated.connect(self._on_case_updated)
        self.page_cases.notify.connect(self.notify)
        self.page_evidence.analyze_requested.connect(self._on_analyze_requested)
        self.page_evidence.case_open_requested.connect(self._open_case)
        self.page_analyze.analyze_completed.connect(self._on_analyzed)
        self.page_desktop.analyze_completed.connect(self._on_analyzed)
        self.page_data.notify.connect(self.notify)
        self.page_data.case_opened.connect(self._on_case_opened)
        self.page_reports.notify.connect(self.notify)
        self.page_messages.notify.connect(self.notify)
        self.page_messages.unreadChanged.connect(self._refresh_message_badge)
        self.page_accounts.notify.connect(self.notify)
        self.page_settings.themePreview.connect(self._preview_theme)
        self.page_settings.saved.connect(self._on_settings_saved)
        self.page_settings.loginRequested.connect(self._open_login)
        self.page_settings.logoutRequested.connect(self._sign_out)
        self.page_settings.manageAccountsRequested.connect(
            lambda: self._navigate("accounts"))
        self.header.accountRequested.connect(self._on_account_clicked)

        # Mỗi thao tác quan trọng hỏi quyền theo vai trò của tài khoản đang đăng nhập.
        self.page_data.require_auth = self._require_export_auth
        self.page_data.case_allowed = self._case_export_allowed
        self.page_reports.require_auth = self._require_report_auth
        self.page_reports.case_allowed = self._case_export_allowed
        self.page_cases.require_permission = self._require_page_permission
        self.page_cases.case_allowed = self._case_export_allowed
        self.page_analyze.require_permission = self._require_page_permission
        self.page_desktop.require_permission = self._require_page_permission
        self._restore_listener = QtJobListener(self)
        self._restore_listener.event.connect(self._on_restore_event)
        self._restoring = False
        self._message_listener = QtJobListener(self)
        self._message_listener.event.connect(self._on_message_event)
        self._message_syncing = False
        self._message_email = ""
        self._last_unread = 0
        self._ctx.auth.changed.connect(self._sync_account)
        self._sync_account()
        # Tín hiệu "còn đang mở ứng dụng" để quản trị viên biết tài khoản đang online.
        self._presence_timer = QTimer(self)
        self._presence_timer.setInterval(60_000)
        self._presence_timer.timeout.connect(self._presence_tick)
        self._presence_timer.start()
        # Kiểm tra tin nhắn mới ở nền để báo cho người dùng cả khi đang ở trang khác.
        self._message_timer = QTimer(self)
        self._message_timer.setInterval(15_000)
        self._message_timer.timeout.connect(self._message_tick)
        self._message_timer.start()
        # Không tự đăng nhập lại tài khoản của lần chạy trước: người dùng tự đăng nhập khi mở ứng dụng.

    def _setup_shortcuts(self) -> None:
        self._shortcuts = []
        for seq, slot in (("Ctrl+K", self._focus_search),
                          ("Ctrl+R", self._refresh_current),
                          ("Ctrl+F", self._focus_search),
                          ("Ctrl+B", self.sidebar.toggle)):
            sc = QShortcut(QKeySequence(seq), self)
            sc.activated.connect(slot)
            self._shortcuts.append(sc)
        for i, item in enumerate(NAV_ITEMS, 1):
            sc = QShortcut(QKeySequence("Ctrl+" + str(i)), self)
            sc.activated.connect(lambda k=item.key: self._navigate(k))
            self._shortcuts.append(sc)

    # ------------------------------------------------------------ navigation
    def _navigate(self, key: str) -> None:
        page = self._pages.get(key)
        if page is None:
            return
        if self.stack.currentWidget() is not page:
            self.stack.setCurrentWidget(page)
        title, subtitle = page_meta(key)
        self.header.set_title(title, subtitle)
        if self.sidebar.selected_key() != key:
            self.sidebar.blockSignals(True)
            try:
                self.sidebar.select(key)
            finally:
                self.sidebar.blockSignals(False)
        self._refresh_page(key)

    def _refresh_page(self, key: str) -> None:
        try:
            if key == "dashboard":
                self.page_dashboard.refresh()
            elif key == "cases":
                self.page_cases.refresh()
            elif key == "data" and self.page_data.current_case() is None:
                self.page_data.refresh_cases()
            elif key == "reports":
                self.page_reports.refresh_cases()
            elif key == "messages":
                self.page_messages.refresh()
            elif key == "accounts":
                self.page_accounts.refresh()
            elif key == "evidence":
                self.page_evidence.refresh()
        except Exception as exc:  # noqa: BLE001 - UI không được chết vì một page
            self.notify(f"Không làm mới được trang: {exc}", "danger")

    def _refresh_current(self) -> None:
        for key, page in self._pages.items():
            if page is self.stack.currentWidget():
                self._refresh_page(key)
                return

    def _create_case(self) -> None:
        """Mở biểu mẫu đặt tên/điền thông tin trước khi phân tích bằng chứng."""
        dialog = NewCaseDialog(self)
        if not dialog.exec():
            return
        info = dialog.values()
        self._navigate("analyze")
        self.page_analyze.start_new_case(info)

    def _open_case(self, path: str) -> None:
        if not Path(path).is_file():
            self.notify("Không tìm thấy case DB: " + path, "danger")
            return
        summary = None
        try:  # case mở từ ngoài thư mục case vẫn hiện trong dashboard
            summary = self._ctx.case_repo.register_case(Path(path),
                                                        self._ctx.tz_hours)
        except CaseSchemaError as exc:
            # Hồ sơ của bản mới hơn: các bảng/cột có thể khác, đọc vào là sai số
            # liệu. Từ chối mở và nói rõ cách xử lý thay vì hiện bảng trống.
            QMessageBox.warning(self, "Hồ sơ không tương thích", str(exc))
            self.notify("Hồ sơ do bản mới hơn tạo: " + Path(path).name, "danger")
            return
        except Exception:  # noqa: BLE001 - không chặn việc mở case
            pass
        if summary is not None and summary.schema_warning:
            self.notify(summary.schema_warning, "warning")
        self.page_data.open_case(path)
        self._navigate("data")

    def _presence_tick(self) -> None:
        """Gửi tín hiệu trực tuyến định kỳ (chỉ cập nhật máy + đẩy nền, không chặn giao diện)."""
        beat = getattr(self._ctx.auth, "heartbeat", None)
        if callable(beat):
            with contextlib.suppress(Exception):
                beat()

    def _message_tick(self) -> None:
        """Tải tin nhắn mới ở luồng nền; báo toast + huy hiệu khi có tin chưa đọc."""
        auth = self._ctx.auth
        if not getattr(auth, "signed_in", False):
            self._refresh_message_badge()
            return
        if self.stack.currentWidget() is self._pages.get("messages"):
            # Trang Tin nhắn tự tải khi đang mở và tự đánh dấu đã đọc.
            self._refresh_message_badge()
            return
        use = getattr(self._ctx, "use_accounts", None)
        sync = getattr(use, "sync_messages_async", None)
        if use is None or not callable(sync):
            return
        if not getattr(getattr(self._ctx, "user_directory", None), "sync_enabled", True):
            return
        if self._message_syncing:
            return
        self._message_syncing = True
        job = None
        try:
            job = sync(self._message_listener)
        except Exception:  # noqa: BLE001 - lỗi tải tin nhắn không được làm treo app
            self._message_syncing = False
            return
        if job is None:
            with contextlib.suppress(Exception):
                use.sync_messages()
            self._message_syncing = False
            self._refresh_message_badge(notify=True)

    def _on_message_event(self, event: str, payload: object) -> None:
        if event not in ("done", "error"):
            return
        self._message_syncing = False
        ok = False
        if event == "done" and isinstance(payload, dict) and payload.get("ok"):
            ok = True
        self._refresh_message_badge(notify=ok)

    def _refresh_message_badge(self, notify: bool = False) -> None:
        """Cập nhật huy hiệu trên menu Tin nhắn; báo toast khi có tin mới."""
        auth = self._ctx.auth
        sidebar = getattr(self, "sidebar", None)
        if not getattr(auth, "signed_in", False):
            if sidebar is not None:
                sidebar.set_badge("messages", 0)
            self._last_unread = 0
            return
        unread: dict[str, int] = {}
        getter = getattr(getattr(self._ctx, "use_accounts", None), "unread", None)
        if callable(getter):
            try:
                unread = dict(getter() or {})
            except Exception:  # noqa: BLE001 - lỗi đọc tin nhắn không được làm treo app
                unread = {}
        total = 0
        for value in unread.values():
            with contextlib.suppress(TypeError, ValueError):
                total += int(value)
        if sidebar is not None:
            sidebar.set_badge("messages", total)
        if notify and total > self._last_unread:
            if self._is_admin():
                parts = []
                for name in sorted(unread):
                    count = 0
                    with contextlib.suppress(TypeError, ValueError):
                        count = int(unread[name])
                    parts.append(f"{name} ({count})" if count else name)
                self.notify("Có tin nhắn mới: " + ", ".join(parts), "info")
            else:
                self.notify("Có tin nhắn mới từ quản trị viên.", "info")
        self._last_unread = total

    def _on_analyzed(self, case_path: str) -> None:
        self._record_analysis_history(case_path)
        self.page_dashboard.refresh()
        self.page_cases.refresh()
        self.page_data.refresh_cases()
        self.notify("Đã tạo hồ sơ: " + Path(case_path).name, "success")
        # Hồ sơ là kết quả đã xử lý nên chỉ nằm ở Hồ sơ vụ việc / Dữ liệu,
        # không trộn vào sổ vật chứng gốc.
        if Path(case_path).is_file():
            self._open_case(case_path)

    def _record_analysis_history(self, case_path: str) -> None:
        """Lưu lịch sử phân tích cho tài khoản đang đăng nhập (nếu có)."""
        auth = self._ctx.auth
        if not getattr(auth, "signed_in", False):
            return
        use = getattr(self._ctx, "use_accounts", None)
        recorder = getattr(use, "record_analysis", None)
        if not callable(recorder):
            return
        case_name = ""
        try:
            meta = self._ctx.case_repo.meta(Path(case_path))
            case_name = str(meta.get("case_name") or "")
        except Exception:  # noqa: BLE001 - thiếu tên hồ sơ không chặn việc ghi lịch sử
            case_name = ""
        with contextlib.suppress(Exception):
            recorder(case_name, case_path)

    def _on_analyze_requested(self, path: str) -> None:
        """Từ sổ vật chứng: nạp nguồn vào trang Phân tích và chuyển trang."""
        source = Path(path)
        if not source.exists():
            self.notify("Không tìm thấy vật chứng: " + path, "danger")
            return
        self.page_analyze.analyze_path(source)
        self._navigate("analyze")
        self.notify("Đã chọn nguồn để phân tích: " + source.name, "info")

    def _on_case_deleted(self, path: str) -> None:
        """Hồ sơ đã bị xóa: làm mới mọi trang còn giữ tham chiếu cũ."""
        for name in ("page_dashboard", "page_data", "page_reports", "page_evidence"):
         page = getattr(self, name, None)
         if page is None:
          continue
         try:
          if name == "page_data" or name == "page_reports":
           page.refresh_cases()
          else:
           page.refresh()
         except Exception as exc: # noqa: BLE001 - một trang lỗi không chặn các trang khác
          self.notify(f"Không làm mới được {name}: {exc}", "warning")

    def _on_case_state_changed(self, path: str, state: str) -> None:
        """Hồ sơ đổi trạng thái: cập nhật dashboard/báo cáo, giữ nguyên dữ liệu."""
        self.page_dashboard.refresh()
        try:
            self.page_reports.refresh_cases()
        except Exception as exc:  # noqa: BLE001 - báo cáo không chặn thao tác chính
            self.notify(f"Không làm mới được báo cáo: {exc}", "warning")
        name = Path(path).name
        if state == "closed":
            self.statusBar().showMessage("Đã đóng hồ sơ: " + name)
        else:
            self.statusBar().showMessage("Đã mở lại hồ sơ: " + name)

    def _on_case_updated(self, path: str) -> None:
        # Tên/thông tin/ghi chú hồ sơ đã đổi: làm mới các trang liên quan.
        self.page_dashboard.refresh()
        try:
            self.page_reports.refresh_cases()
        except Exception as exc:  # noqa: BLE001 - báo cáo không chặn thao tác chính
            self.notify(f"Không làm mới được báo cáo: {exc}", "warning")
        try:
            current = self.page_data.current_case()
            if current is not None and str(current) == str(Path(path)):
                self.page_data.refresh_cases()
        except Exception as exc:  # noqa: BLE001 - dữ liệu không chặn thao tác chính
            self.notify(f"Không làm mới được dữ liệu: {exc}", "warning")
        self.statusBar().showMessage("Đã cập nhật hồ sơ: " + Path(path).name)

    def _on_case_opened(self, path: str) -> None:
        self.statusBar().showMessage("Đang mở: " + Path(path).name)
        if Path(path).is_file():
            self.page_recovery.set_case(Path(path))
            self.page_web_storage.set_case(Path(path))
            self.page_cases.set_current_case(Path(path))

    # ----------------------------------------------------------- đăng nhập
    def _login_dialog(self, reason: str):
        """Tạo hộp thoại đăng nhập (tách riêng để test thay bằng bản giả)."""
        return LoginDialog(self._ctx.auth, reason, self)

    def _ensure_signed_in(self, reason: str = "export") -> bool:
        """Bắt buộc đăng nhập trước khi xuất dữ liệu; trả về True nếu được phép."""
        if self._ctx.auth.signed_in:
            return True
        dialog = self._login_dialog(reason)
        if dialog.exec():
            self._sync_account()
            if self._ctx.auth.signed_in:
                auth = self._ctx.auth
                perms = []
                perms_fn = getattr(auth, "permissions", None)
                if callable(perms_fn):
                    with contextlib.suppress(Exception):
                        perms = [PERMISSION_LABELS.get(str(p), str(p))
                                 for p in (perms_fn() or [])]
                label = ", ".join(perms) if perms else ""
                msg = "Đã đăng nhập: " + auth.email
                if label:
                    msg += " · Quyền: " + label
                self.notify(msg, "success")
                return True
        self.notify("Cần đăng nhập để xuất dữ liệu Word / Excel. "
                    "Chưa đăng nhập thì chỉ xem được dữ liệu.", "warning")
        return False

    def _is_admin(self) -> bool:
        auth = self._ctx.auth
        return bool(getattr(auth, "signed_in", False) and getattr(auth, "is_admin", False))

    def _has_permission(self, permission: str) -> bool:
        """Kiểm tra quyền của tài khoản đang đăng nhập (tương thích auth giả trong test)."""
        auth = self._ctx.auth
        if permission == "view":
            return True
        if not getattr(auth, "signed_in", False):
            return False
        check = getattr(auth, "has_permission", None)
        if callable(check):
            try:
                return bool(check(permission))
            except Exception:  # noqa: BLE001
                return False
        return permission != "manage_users"

    def _ensure_permission(self, permission: str, reason: str = "") -> bool:
        """Cho phép thao tác nếu tài khoản có quyền; chưa đăng nhập thì mời đăng nhập."""
        if self._has_permission(permission):
            return True
        if (not getattr(self._ctx.auth, "signed_in", False)
                and self._ensure_signed_in(reason or permission)
                and self._has_permission(permission)):
            return True
        auth = self._ctx.auth
        if getattr(auth, "signed_in", False):
            label = PERMISSION_LABELS.get(permission, permission)
            role_text = ""
            role_fn = getattr(auth, "role_label", None)
            if callable(role_fn):
                try:
                    role_text = str(role_fn() or "")
                except Exception:  # noqa: BLE001
                    role_text = ""
            extra = f" ({role_text})" if role_text else ""
            self.notify(
                f"Tài khoản {auth.email}{extra} không có quyền: {label}. "
                f"Liên hệ quản trị viên {ADMIN_EMAIL}.", "warning")
        return False

    def _require_export_auth(self) -> bool:
        if self._has_permission("extract_data"):
            return True
        return self._ensure_permission("export", "export")

    def _case_export_allowed(self, case_path: str | Path) -> bool:
        """Chỉ cho xuất hồ sơ nằm trong thư mục dữ liệu của tài khoản đang đăng nhập."""
        checker = getattr(self._ctx, "case_belongs_to_account", None)
        ok = False
        if callable(checker):
            try:
                ok = bool(checker(case_path))
            except Exception:  # noqa: BLE001 - lỗi kiểm tra thì từ chối cho an toàn
                ok = False
        if not ok:
            self.notify(
                "Chỉ được xuất hồ sơ do tài khoản đang đăng nhập phân tích. "
                "Hồ sơ này thuộc tài khoản khác hoặc chưa đăng nhập.", "warning")
        return ok

    def _require_report_auth(self) -> bool:
        return self._ensure_permission("report", "report")

    def _require_page_permission(self, permission: str) -> bool:
        return self._ensure_permission(permission, permission)

    def _open_login(self) -> None:
        self._ensure_signed_in("settings")

    def _on_account_clicked(self) -> None:
        if not self._ctx.auth.signed_in:
            self._ensure_signed_in("export")
            return
        menu = QMenu(self)
        head = menu.addAction(self._ctx.auth.email)
        head.setEnabled(False)
        menu.addSeparator()
        act_settings = menu.addAction("Mở Cài đặt tài khoản")
        act_accounts = menu.addAction("Quản lý tài khoản") if self._is_admin() else None
        act_logout = menu.addAction("Đăng xuất")
        anchor = self.header.account_btn
        chosen = menu.exec(anchor.mapToGlobal(anchor.rect().bottomLeft()))
        if chosen is act_logout:
            self._sign_out()
        elif chosen is act_accounts:
            self._navigate("accounts")
        elif chosen is act_settings:
            self._navigate("settings")

    def _restore_session(self) -> None:
        """Khôi phục phiên đã lưu trên luồng nền (gọi mạng Firebase + tải vai trò)."""
        auth = self._ctx.auth
        if auth.signed_in or not hasattr(auth, "has_saved_session"):
            return
        try:
            if not auth.has_saved_session():
                return
        except Exception:  # noqa: BLE001 - phiên lỗi thì chỉ cần đăng nhập lại
            return
        if self._restoring:
            return
        runner = getattr(self._ctx, "job_runner", None)
        if runner is None:
            self._finish_restore(restored=self._restore_now())
            return
        self._restoring = True

        def work(rp) -> dict:
            rp.status("Đang khôi phục phiên đăng nhập…")
            try:
                return {"ok": bool(auth.restore())}
            except Exception as exc:  # noqa: BLE001 - mạng lỗi thì chỉ cần đăng nhập lại
                return {"ok": False, "error": str(exc)}

        runner.task("Khôi phục phiên đăng nhập", "auth", work, self._restore_listener)

    def _restore_now(self) -> bool:
        try:
            return bool(self._ctx.auth.restore())
        except Exception:  # noqa: BLE001 - mạng lỗi thì chỉ cần đăng nhập lại
            return False

    def _on_restore_event(self, event: str, payload: object) -> None:
        if event not in ("done", "error"):
            return
        if event == "error":
            self._finish_restore(error="lỗi")
            return
        result = payload if isinstance(payload, dict) else {}
        self._finish_restore(error=str(result.get("error") or ""),
                             restored=bool(result.get("ok")))

    def _finish_restore(self, error: str = "", restored: bool = False) -> None:
        self._restoring = False
        auth = self._ctx.auth
        if error:
            self.notify("Không khôi phục được phiên đăng nhập.", "warning")
        elif restored:
            self.notify("Đã khôi phục phiên đăng nhập: " + auth.email, "info")
        self._sync_account()

    def _sign_out(self) -> None:
        email = self._ctx.auth.email
        self._ctx.auth.sign_out()
        self.notify("Đã đăng xuất" + (f" ({email})" if email else ""), "info")

    def _sync_account(self) -> None:
        auth = self._ctx.auth
        role_text = ""
        role_fn = getattr(auth, "role_label", None)
        if callable(role_fn):
            try:
                role_text = str(role_fn() or "")
            except Exception:  # noqa: BLE001
                role_text = ""
        self.header.set_account(auth.email, auth.signed_in, role_text)
        page = getattr(self, "page_settings", None)
        if page is not None:
            page.refresh_account()
        for name in ("page_data", "page_reports"):
            page = getattr(self, name, None)
            if page is not None and hasattr(page, "set_signed_in"):
                page.set_signed_in(auth.signed_in)
        is_admin = self._is_admin()
        hidden: set[str] = set()
        if not is_admin:
            hidden.add("accounts")
        if not getattr(auth, "signed_in", False):
            hidden.add("messages")
        self.sidebar.set_hidden_items(hidden)
        email = str(getattr(auth, "email", "") or "")
        if email != self._message_email:
            self._message_email = email
            self._last_unread = 0
        # Dữ liệu tách riêng theo tài khoản: đổi thư mục hồ sơ rồi làm mới các trang.
        switcher = getattr(self._ctx, "switch_account", None)
        if callable(switcher):
            with contextlib.suppress(Exception):
                switcher(email if getattr(auth, "signed_in", False) else "")
        self._refresh_data_pages()
        messages = getattr(self, "page_messages", None)
        if messages is not None:
            messages.refresh()
        self._refresh_message_badge()
        accounts = getattr(self, "page_accounts", None)
        if accounts is not None:
            if not is_admin and self.stack.currentWidget() is self._pages.get("accounts"):
                self._navigate("dashboard")
            accounts.refresh()

    def _refresh_data_pages(self) -> None:
        """Làm mới các trang dữ liệu sau khi đổi tài khoản (không giữ hồ sơ cũ)."""
        for name in ("page_recovery", "page_web_storage"):
            page = getattr(self, name, None)
            clear = getattr(page, "clear_case", None)
            if callable(clear):
                with contextlib.suppress(Exception):
                    clear()
        for name, method in (("page_dashboard", "refresh"),
                             ("page_cases", "refresh"),
                             ("page_data", "refresh_cases"),
                             ("page_reports", "refresh_cases"),
                             ("page_evidence", "refresh")):
            page = getattr(self, name, None)
            fn = getattr(page, method, None)
            if callable(fn):
                with contextlib.suppress(Exception):
                    fn()

    # ----------------------------------------------------------------- theme
    def _apply_qss(self, theme: str) -> None:
        app = QApplication.instance()
        if app is not None:
            app.setStyleSheet(build_qss(theme))
        self.header.set_theme_icon(theme == Theme.DARK.value)

    def _preview_theme(self, theme: str) -> None:
        set_theme(theme)
        self._apply_qss(theme)

    def _toggle_theme(self) -> None:
        new = Theme.DARK.value if self._ctx.theme != Theme.DARK.value else Theme.LIGHT.value
        self._ctx.theme = new
        self._ctx.save_theme()
        set_theme(new)
        self._apply_qss(new)
        self.page_settings.set_theme_choice(new)

    def _on_settings_saved(self) -> None:
        set_theme(self._ctx.theme)
        self._apply_qss(self._ctx.theme)
        # Múi giờ có thể vừa đổi: nạp lại mọi trang đang giữ thời gian/mốc ngày
        # để toàn bộ dữ liệu hiển thị thống nhất theo lựa chọn mới.
        self._refresh_page("dashboard")
        try:
            self.page_cases.refresh()
            self.page_data.refresh_cases()
            self.page_reports.refresh_cases()
            self.page_evidence.refresh()
        except Exception as exc:  # noqa: BLE001 - cài đặt đã lưu, chỉ cảnh báo
            self.notify(f"Đã lưu cài đặt nhưng chưa làm mới được dữ liệu: {exc}",
                        "warning")
            return
        self.notify("Đã lưu cài đặt và áp dụng múi giờ cho toàn bộ dữ liệu.",
                    "success")

    # ---------------------------------------------------------------- misc
    def _focus_search(self) -> None:
        self.header.search.setFocus()
        self.header.search.selectAll()

    def _on_sidebar_collapsed(self, collapsed: bool) -> None:
        self._ctx.sidebar_collapsed = bool(collapsed)
        self._ctx.save_sidebar_collapsed()

    def _on_search(self, text: str) -> None:
        page = self.stack.currentWidget()
        # Trang được bọc trong QScrollArea: tìm hàm lọc ở widget bên trong trước.
        inner = page.widget() if isinstance(page, QScrollArea) else page
        handler = getattr(inner, "apply_search", None) or getattr(page, "apply_search", None)
        if callable(handler):
            handler(text)
            return
        if text.strip():
            self._navigate("cases")
            self.page_cases.apply_search(text)

    def _show_jobs(self) -> None:
        jobs = self._ctx.job_runner.active()
        if not jobs:
            self.notify("Không có tác vụ nào đang chạy.", "info")
            return
        self.notify(f"{len(jobs)} tác vụ đang chạy: "
                    + ", ".join(str(j.get("label", j.get("kind"))) for j in jobs), "info")

    def notify(self, text: str, kind: str = "info") -> None:
        self.toast.notify(text, kind)
        self.statusBar().showMessage(text, 6000)

    # ------------------------------------------------------------- geometry
    def resizeEvent(self, event) -> None:
        super().resizeEvent(event)
        self.toast.setGeometry(self.centralWidget().rect())
        # toast là cửa sổ nổi: giữ nó dính mép phải cửa sổ khi đổi kích thước
        self.toast.reflow()

    def moveEvent(self, event) -> None:
        super().moveEvent(event)
        self.toast.reflow()

    def closeEvent(self, event) -> None:
        # Tắt ứng dụng thì thoát phiên đăng nhập: lần sau mở phải đăng nhập lại.
        timer = getattr(self, "_presence_timer", None)
        if timer is not None:
            timer.stop()
        msg_timer = getattr(self, "_message_timer", None)
        if msg_timer is not None:
            msg_timer.stop()
        auth = self._ctx.auth
        sign_out = getattr(auth, "sign_out", None)
        has_session = bool(getattr(auth, "signed_in", False))
        if not has_session:
            checker = getattr(auth, "has_saved_session", None)
            if callable(checker):
                with contextlib.suppress(Exception):
                    has_session = bool(checker())
        if callable(sign_out) and has_session:
            with contextlib.suppress(Exception):
                sign_out()
        # Không lưu được vị trí cửa sổ (settings hỏng) cũng không chặn việc đóng app.
        with contextlib.suppress(Exception):
            self._ctx.settings.set("window_geometry",
                                   bytes(self.saveGeometry().toHex()).decode("ascii"))
        super().closeEvent(event)
