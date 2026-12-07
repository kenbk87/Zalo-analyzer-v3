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

from .components.header import AppHeader
from .components.sidebar import Sidebar
from .components.toast import ToastHost
from .dialogs import LoginDialog, NewCaseDialog
from .navigation import NAV_ITEMS, page_meta
from .pages import (
    AnalyzePage,
    CasesPage,
    DashboardPage,
    DesktopPage,
    EvidencePage,
    ExplorerPage,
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
        self.page_settings.themePreview.connect(self._preview_theme)
        self.page_settings.saved.connect(self._on_settings_saved)
        self.page_settings.loginRequested.connect(self._open_login)
        self.page_settings.logoutRequested.connect(self._sign_out)
        self.header.accountRequested.connect(self._on_account_clicked)

        # Xuất Word / Excel (và báo cáo .docx) chỉ chạy khi đã đăng nhập.
        self.page_data.require_auth = self._require_export_auth
        self.page_reports.require_auth = self._require_export_auth
        self._ctx.auth.changed.connect(self._sync_account)
        self._sync_account()
        # Khôi phục phiên đã lưu sau khi cửa sổ hiện ra (gọi mạng nên để trễ).
        QTimer.singleShot(300, self._restore_session)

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

    def _on_analyzed(self, case_path: str) -> None:
        self.page_dashboard.refresh()
        self.page_cases.refresh()
        self.page_data.refresh_cases()
        self.notify("Đã tạo hồ sơ: " + Path(case_path).name, "success")
        # Hồ sơ là kết quả đã xử lý nên chỉ nằm ở Hồ sơ vụ việc / Dữ liệu,
        # không trộn vào sổ vật chứng gốc.
        if Path(case_path).is_file():
            self._open_case(case_path)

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
                self.notify("Đã đăng nhập: " + self._ctx.auth.email, "success")
                return True
        self.notify("Cần đăng nhập để xuất dữ liệu Word / Excel. "
                    "Chưa đăng nhập thì chỉ xem được dữ liệu.", "warning")
        return False

    def _require_export_auth(self) -> bool:
        return self._ensure_signed_in("export")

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
        act_logout = menu.addAction("Đăng xuất")
        anchor = self.header.account_btn
        chosen = menu.exec(anchor.mapToGlobal(anchor.rect().bottomLeft()))
        if chosen is act_logout:
            self._sign_out()
        elif chosen is act_settings:
            self._navigate("settings")

    def _restore_session(self) -> None:
        auth = self._ctx.auth
        if auth.signed_in or not hasattr(auth, "has_saved_session"):
            return
        try:
            if not auth.has_saved_session():
                return
            if auth.restore():
                self.notify("Đã khôi phục phiên đăng nhập: " + auth.email, "info")
        except Exception:  # noqa: BLE001 - mạng lỗi thì chỉ cần đăng nhập lại
            self.notify("Không khôi phục được phiên đăng nhập.", "warning")
        self._sync_account()

    def _sign_out(self) -> None:
        email = self._ctx.auth.email
        self._ctx.auth.sign_out()
        self.notify("Đã đăng xuất" + (f" ({email})" if email else ""), "info")

    def _sync_account(self) -> None:
        auth = self._ctx.auth
        self.header.set_account(auth.email, auth.signed_in)
        page = getattr(self, "page_settings", None)
        if page is not None:
            page.refresh_account()
        for name in ("page_data", "page_reports"):
            page = getattr(self, name, None)
            if page is not None and hasattr(page, "set_signed_in"):
                page.set_signed_in(auth.signed_in)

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
        # Không lưu được vị trí cửa sổ (settings hỏng) cũng không chặn việc đóng app.
        with contextlib.suppress(Exception):
            self._ctx.settings.set("window_geometry",
                                   bytes(self.saveGeometry().toHex()).decode("ascii"))
        super().closeEvent(event)
