"""AccountsPage: quản lý tài khoản và phân quyền (chỉ quản trị viên).

Tài khoản đăng nhập bằng Firebase; trang này quản lý vai trò của từng email
và cho phép khóa tài khoản. Tài khoản quản trị toàn quyền cố định theo email
(xem domain/auth_entities.ADMIN_EMAIL) nên không có nút đổi vai trò / khóa.

Mọi thao tác có gọi Firebase (đồng bộ, thêm/sửa/khóa/xóa/duyệt) chạy trên
luồng nền qua JobRunner; trong lúc chờ, các nút và bảng bị khóa để tránh bấm
lặp và giao diện không bị treo khi mạng chậm.
"""
from __future__ import annotations

from PySide6.QtCore import Signal
from PySide6.QtWidgets import (
    QCheckBox,
    QComboBox,
    QDialog,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QLineEdit,
    QPushButton,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
    QWidget,
)

from ...domain.auth_entities import (
    ADMIN_EMAIL,
    PERM_ANALYZE_DESKTOP,
    PERM_ANALYZE_MOBILE,
    PERM_EXTRACT_DATA,
    PERM_MESSAGE_ADMIN,
    PERMISSION_LABELS,
    ROLE_LABELS,
)
from ...domain.protocols import AccountError
from ..components.cards import InfoBanner, Panel
from ..job_listener import QtJobListener

_HEADERS = ["Email", "Tên hiển thị", "Vai trò", "Trực tuyến", "Online gần nhất",
            "Trạng thái", "Lịch sử phân tích", ""]


def _fmt_stamp(stamp: str) -> str:
    """Hiển thị mốc ISO-8601 UTC dạng YYYY-MM-DD HH:MM."""
    text = str(stamp or "").strip()
    return text[:16].replace("T", " ") if text else "—"


class AnalysisHistoryDialog(QDialog):
    """Hộp thoại lịch sử phân tích của một tài khoản (chỉ quản trị viên xem)."""

    def __init__(self, email: str, entries: list[dict], parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setWindowTitle("Lịch sử phân tích — " + email)
        self.setMinimumSize(680, 420)
        self.setObjectName("PageRoot")
        layout = QVBoxLayout(self)
        layout.setContentsMargins(20, 18, 20, 18)
        layout.setSpacing(12)
        title = QLabel("Lịch sử phân tích — " + email)
        title.setObjectName("PageTitle")
        layout.addWidget(title)
        ordered = sorted(entries, key=lambda e: str(e.get("time") or ""), reverse=True)
        sub = QLabel(f"{len(ordered)} lần phân tích" if ordered else "Tài khoản chưa có lịch sử phân tích.")
        sub.setObjectName("PageSubtitle")
        layout.addWidget(sub)
        table = QTableWidget(len(ordered), 3)
        table.setHorizontalHeaderLabels(["Thời gian", "Tên hồ sơ", "Tệp hồ sơ"])
        table.setEditTriggers(QTableWidget.EditTrigger.NoEditTriggers)
        table.verticalHeader().setVisible(False)
        table.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeMode.Stretch)
        for row, entry in enumerate(ordered):
            table.setItem(row, 0, QTableWidgetItem(_fmt_stamp(str(entry.get("time") or ""))))
            table.setItem(row, 1, QTableWidgetItem(str(entry.get("case_name") or "—")))
            table.setItem(row, 2, QTableWidgetItem(str(entry.get("case") or entry.get("case_path") or "—")))
        layout.addWidget(table, 1)
        buttons = QHBoxLayout()
        buttons.addStretch(1)
        btn_close = QPushButton("Đóng")
        btn_close.setObjectName("PrimaryButton")
        btn_close.clicked.connect(self.accept)
        buttons.addWidget(btn_close)
        layout.addLayout(buttons)
_REFRESH_TEXT = "Đồng bộ & làm mới"


class AccountsPage(QWidget):
    """Bảng tài khoản: đổi vai trò, khóa/mở khóa, thêm và xóa tài khoản."""

    notify = Signal(str, str)

    def __init__(self, ctx, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setObjectName("PageRoot")
        self._ctx = ctx
        self._busy = False
        self._action = ""
        self._pending_email = ""
        self._pending_password = False
        self._presence: dict[str, dict] = {}
        self._history: dict[str, list[dict]] = {}
        self._listener = QtJobListener(self)
        self._listener.event.connect(self._on_job_event)

        layout = QVBoxLayout(self)
        layout.setContentsMargins(24, 20, 24, 20)
        layout.setSpacing(12)

        title = QLabel("Tài khoản & phân quyền")
        title.setObjectName("PageTitle")
        layout.addWidget(title)
        sub = QLabel("Quản lý tài khoản đăng nhập Firebase: vai trò quyết định quyền phân tích, "
                     "sửa hồ sơ, xuất dữ liệu và tạo báo cáo. Danh sách và vai trò được "
                     "đồng bộ chung qua Firebase giữa mọi máy; bấm Đồng bộ & làm mới để tải "
                     "thay đổi mới nhất. Cột Trực tuyến và Online gần nhất cho biết tài khoản "
                     "nào đang mở ứng dụng (đóng ứng dụng là thoát phiên đăng nhập); nút Xem "
                     "hiện lịch sử phân tích của từng tài khoản. Tài khoản tự đăng ký phải chờ "
                     "quản trị viên duyệt; tài khoản do quản trị viên thêm thì dùng được ngay. "
                     "Tài khoản quản trị toàn quyền: " + ADMIN_EMAIL)
        sub.setObjectName("PageSubtitle")
        sub.setWordWrap(True)
        layout.addWidget(sub)

        self.banner = InfoBanner()
        self.banner.setVisible(False)
        layout.addWidget(self.banner)

        layout.addWidget(self._build_add_panel())
        layout.addWidget(self._build_table_panel(), 1)
        self.refresh()

    # ------------------------------------------------------------ dựng giao diện
    def _build_add_panel(self) -> Panel:
        panel = Panel("Thêm tài khoản")
        row = QHBoxLayout()
        row.addWidget(QLabel("Email"))
        self.email_edit = QLineEdit()
        self.email_edit.setPlaceholderText("ten@vidu.com")
        self.email_edit.setClearButtonEnabled(True)
        row.addWidget(self.email_edit, 1)
        row.addWidget(QLabel("Mật khẩu"))
        self.password_edit = QLineEdit()
        self.password_edit.setPlaceholderText("Tối thiểu 6 ký tự")
        self.password_edit.setEchoMode(QLineEdit.EchoMode.Password)
        self.password_edit.setClearButtonEnabled(True)
        row.addWidget(self.password_edit, 1)
        row.addWidget(QLabel("Vai trò"))
        self.role_box = QComboBox()
        row.addWidget(self.role_box)
        self.btn_add = QPushButton("Thêm tài khoản")
        self.btn_add.setObjectName("PrimaryButton")
        self.btn_add.clicked.connect(self._on_add)
        row.addWidget(self.btn_add)
        panel.addLayout(row)
        hint = QLabel("Nhập email và mật khẩu để tạo tài khoản đăng nhập mới dùng được ngay; "
                      "người đó đăng nhập bằng email này với mật khẩu quản trị viên đặt. "
                      "Bỏ trống mật khẩu nếu chỉ muốn gán sẵn vai trò cho tài khoản đã có trên Firebase. "
                      "Tài khoản do quản trị viên thêm được dùng ngay, không cần duyệt. "
                      "Người tự đăng ký bằng chức năng Đăng ký sẽ hiện ở trạng thái chờ duyệt "
                      "cho tới khi quản trị viên bấm Duyệt. Mọi thay đổi được lưu lên "
                      "Firebase nên các máy khác dùng chung danh sách này.")
        hint.setObjectName("CardCaption")
        hint.setWordWrap(True)
        panel.body_layout.addWidget(hint)
        return panel

    def _build_table_panel(self) -> Panel:
        panel = Panel("Danh sách tài khoản")
        bar = QHBoxLayout()
        self.count_lbl = QLabel("")
        self.count_lbl.setObjectName("CardCaption")
        bar.addWidget(self.count_lbl)
        bar.addStretch(1)
        self.btn_refresh = QPushButton(_REFRESH_TEXT)
        self.btn_refresh.setToolTip("Tải lại danh sách tài khoản và vai trò mới nhất từ Firebase")
        self.btn_refresh.clicked.connect(self._on_refresh)
        bar.addWidget(self.btn_refresh)
        self.btn_matrix = QPushButton("Ma trận phân quyền")
        self.btn_matrix.setToolTip("Cấp riêng các quyền cho từng tài khoản")
        self.btn_matrix.clicked.connect(self._open_permission_matrix)
        bar.addWidget(self.btn_matrix)
        panel.body_layout.addLayout(bar)

        self.table = QTableWidget(0, len(_HEADERS))
        self.table.setHorizontalHeaderLabels(_HEADERS)
        self.table.setEditTriggers(QTableWidget.EditTrigger.NoEditTriggers)
        self.table.setSelectionBehavior(QTableWidget.SelectionBehavior.SelectRows)
        self.table.verticalHeader().setVisible(False)
        self.table.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeMode.Stretch)
        self.table.horizontalHeader().setSectionResizeMode(0, QHeaderView.ResizeMode.Stretch)
        self.table.setMinimumHeight(240)
        panel.body_layout.addWidget(self.table)
        return panel

    # ------------------------------------------------------------ dữ liệu
    def _use_case(self):
        return getattr(self._ctx, "use_accounts", None)

    def _is_admin(self) -> bool:
        use = self._use_case()
        try:
            return bool(use is not None and use.is_admin())
        except Exception:  # noqa: BLE001 - lỗi quyền không được làm treo giao diện
            return False

    def _set_busy(self, busy: bool, label: str = "") -> None:
        self._busy = busy
        admin = self._is_admin()
        self.btn_refresh.setEnabled(not busy)
        self.btn_refresh.setText(label if busy and label else _REFRESH_TEXT)
        self.btn_matrix.setEnabled(not busy and admin)
        self.email_edit.setEnabled(not busy and admin)
        self.password_edit.setEnabled(not busy and admin)
        self.role_box.setEnabled(not busy and admin)
        self.btn_add.setEnabled(not busy and admin)
        self.table.setEnabled(not busy)

    def _run_background(self, action: str, label: str, runner_call, fallback) -> None:
        """Chạy thao tác trên luồng nền; khóa nút trong lúc chờ."""
        if self._busy:
            return
        self._action = action
        use = self._use_case()
        if use is None:
            return
        self._set_busy(True, label)
        job_id = None
        if callable(runner_call):
            try:
                job_id = runner_call()
            except Exception as exc:  # noqa: BLE001 - không để lỗi khởi chạy làm treo trang
                self._set_busy(False)
                self._flash(str(exc), error=True)
                return
        if job_id is None:
            # Không có JobRunner (use case giả trong test): chạy trực tiếp.
            self._set_busy(False)
            fallback()

    def _on_refresh(self) -> None:
        use = self._use_case()
        if use is None:
            return
        if not self._is_admin():
            self.refresh()
            return
        self._run_background(
            "refresh", "Đang đồng bộ…",
            lambda: getattr(use, "sync_accounts_async", lambda _l: None)(self._listener),
            self._sync_now,
        )

    def _sync_now(self) -> None:
        use = self._use_case()
        if use is None:
            return
        try:
            synced = use.sync_accounts()
        except AccountError as exc:
            self._flash(str(exc), error=True)
        else:
            if synced:
                self._flash("Đã đồng bộ danh sách tài khoản từ Firebase.")
        self.refresh()

    def refresh(self) -> None:
        use = self._use_case()
        self.role_box.clear()
        if use is None or not self._is_admin():
            self.table.setRowCount(0)
            self.count_lbl.setText("Chỉ quản trị viên mới xem được danh sách tài khoản.")
            self.email_edit.setEnabled(False)
            self.password_edit.setEnabled(False)
            self.btn_add.setEnabled(False)
            self.btn_refresh.setEnabled(False)
            self.btn_matrix.setEnabled(False)
            return
        for role, label in use.role_options():
            self.role_box.addItem(label, role)
        self._set_busy(self._busy, self.btn_refresh.text() if self._busy else "")
        try:
            users = use.list_users()
        except AccountError as exc:
            self._flash(str(exc), error=True)
            return
        self._presence = {}
        self._history = {}
        activity_fn = getattr(use, "activity", None)
        if callable(activity_fn):
            try:
                activity = activity_fn() or {}
            except AccountError:
                activity = {}
            if isinstance(activity, dict):
                self._presence = activity.get("presence") or {}
                self._history = activity.get("history") or {}
        self._fill(users)

    def _fill(self, users) -> None:
        self.table.setRowCount(len(users))
        options = self._use_case().role_options()
        online_count = 0
        for row, record in enumerate(users):
            email_item = QTableWidgetItem(record.email)
            if record.is_admin:
                email_item.setText(record.email + "  (quản trị)")
            self.table.setItem(row, 0, email_item)
            self.table.setItem(row, 1, QTableWidgetItem(record.display_name or "—"))

            info = self._presence.get(record.email) or {}
            online = bool(info.get("online"))
            if online:
                online_count += 1
            online_lbl = QLabel("Đang online" if online else "Offline")
            online_lbl.setObjectName("CardCaption")
            self.table.setCellWidget(row, 3, online_lbl)
            last_seen = str(info.get("last_seen") or record.last_login or "")
            self.table.setItem(row, 4, QTableWidgetItem(_fmt_stamp(last_seen)))

            history_btn = QPushButton("Xem")
            history_btn.setObjectName("SmallButton")
            history_btn.setToolTip("Xem lịch sử phân tích của tài khoản")
            history_btn.clicked.connect(
                lambda _=False, em=record.email: self._show_history(em))
            self.table.setCellWidget(row, 6, history_btn)

            if record.is_admin:
                role_lbl = QLabel(ROLE_LABELS["admin"])
                role_lbl.setObjectName("CardCaption")
                self.table.setCellWidget(row, 2, role_lbl)
                state_lbl = QLabel("Đang hoạt động")
                state_lbl.setObjectName("CardCaption")
                self.table.setCellWidget(row, 5, state_lbl)
                self.table.setItem(row, 7, QTableWidgetItem(""))
                self.table.setRowHeight(row, 40)
                continue

            combo = QComboBox()
            for code, label in options:
                combo.addItem(label, code)
            idx = combo.findData(record.effective_role)
            combo.setCurrentIndex(idx if idx >= 0 else 0)
            combo.currentIndexChanged.connect(
                lambda _i, cb=combo, em=record.email: self._on_role_changed(em, cb))
            self.table.setCellWidget(row, 2, combo)

            if not record.approved:
                btn_state = QPushButton("Duyệt")
                btn_state.setObjectName("SmallButton")
                btn_state.setToolTip("Tài khoản tự đăng ký đang chờ duyệt: bấm để cho phép sử dụng")
                btn_state.clicked.connect(
                    lambda _=False, em=record.email: self._on_approve(em))
            else:
                btn_state = QPushButton("Mở khóa" if record.disabled else "Khóa")
                btn_state.setObjectName("SmallButton")
                btn_state.setToolTip("Mở khóa tài khoản" if record.disabled else "Khóa tài khoản")
                btn_state.clicked.connect(
                    lambda _=False, em=record.email, off=not record.disabled:
                    self._on_toggle_disabled(em, off))
            self.table.setCellWidget(row, 5, btn_state)

            btn_remove = QPushButton("Xóa")
            btn_remove.setObjectName("SmallButton")
            btn_remove.clicked.connect(lambda _=False, em=record.email: self._on_remove(em))
            self.table.setCellWidget(row, 7, btn_remove)
            self.table.setRowHeight(row, 40)
        pending = sum(1 for r in users if not r.is_admin and not r.approved)
        pending_text = f" · {pending} chờ duyệt" if pending else ""
        online_text = f" · {online_count} đang online" if online_count else ""
        self.count_lbl.setText(
            f"{len(users)} tài khoản{online_text}{pending_text} · quản trị toàn quyền: {ADMIN_EMAIL}")

    def _show_history(self, email: str) -> None:
        entries = list(self._history.get(email) or [])
        AnalysisHistoryDialog(email, entries, self).exec()

    # ------------------------------------------------------------ thao tác nền
    def _on_job_event(self, event: str, payload: object) -> None:
        if event not in ("done", "error"):
            return
        action = self._action
        email = self._pending_email
        with_password = self._pending_password
        self._action = ""
        self._pending_email = ""
        self._pending_password = False
        self._set_busy(False)
        if event == "error":
            self._flash("Không thực hiện được thao tác tài khoản. Thử lại sau.", error=True)
            self.refresh()
            return
        result = payload if isinstance(payload, dict) else {}
        if not result.get("ok"):
            self._flash(str(result.get("error") or "Thao tác tài khoản thất bại"), error=True)
            self.refresh()
            return
        self._on_action_done(action, email, result.get("result"), with_password)

    def _on_action_done(self, action: str, email: str, value: object,
                        with_password: bool = False) -> None:
        if action == "refresh":
            if value:
                self._flash("Đã đồng bộ danh sách tài khoản từ Firebase.")
            self.refresh()
            return
        if action == "add" and value is not None:
            record = value
            self.email_edit.clear()
            self.password_edit.clear()
            extra = " và đặt mật khẩu" if with_password else ""
            self._flash("Đã tạo tài khoản " + record.email + extra + " (" + record.role_label + ").")
            self.notify.emit("Đã lưu tài khoản " + record.email, "success")
        elif action == "role" and value is not None:
            record = value
            self._flash("Đã đổi vai trò " + record.email + " thành " + record.role_label + ".")
            self.notify.emit("Đã cập nhật vai trò " + record.email, "success")
        elif action == "disabled" and value is not None:
            record = value
            word = "khóa" if record.disabled else "mở khóa"
            self._flash("Đã " + word + " tài khoản " + record.email + ".")
            self.notify.emit("Đã " + word + " tài khoản " + record.email, "info")
        elif action == "approve" and value is not None:
            record = value
            self._flash("Đã duyệt tài khoản " + record.email + ".")
            self.notify.emit("Đã duyệt tài khoản " + record.email, "success")
        elif action == "remove":
            self._flash("Đã bỏ " + email + " khỏi danh sách tài khoản.")
            self.notify.emit("Đã xóa tài khoản " + email, "info")
        self.refresh()

    # ------------------------------------------------------------ thao tác
    def _on_add(self) -> None:
        use = self._use_case()
        if use is None or self._busy:
            return
        email = self.email_edit.text().strip()
        password = self.password_edit.text()
        role = str(self.role_box.currentData() or "user")
        if not email or "@" not in email:
            self._flash("Nhập email hợp lệ.", error=True)
            return
        if password and len(password) < 6:
            self._flash("Mật khẩu phải có ít nhất 6 ký tự.", error=True)
            return
        with_password = bool(password)

        def fallback() -> None:
            try:
                record = use.add_user(email, role, password)
            except AccountError as exc:
                self._flash(str(exc), error=True)
                return
            self._on_action_done("add", email, record, with_password)

        self._pending_password = with_password
        self._run_background(
            "add", "Đang lưu…",
            lambda: getattr(use, "add_user_async",
                            lambda _e, _r, _l: None)(email, role, self._listener,
                                                     password=password),
            fallback,
        )

    def _on_role_changed(self, email: str, combo: QComboBox) -> None:
        use = self._use_case()
        if use is None or self._busy:
            return
        role = str(combo.currentData() or "user")

        def fallback() -> None:
            try:
                record = use.set_role(email, role)
            except AccountError as exc:
                self._flash(str(exc), error=True)
                self.refresh()
                return
            self._on_action_done("role", email, record)

        self._pending_email = email
        self._run_background(
            "role", "Đang lưu…",
            lambda: getattr(use, "set_role_async",
                            lambda _e, _r, _l: None)(email, role, self._listener),
            fallback,
        )

    def _on_toggle_disabled(self, email: str, disabled: bool) -> None:
        use = self._use_case()
        if use is None or self._busy:
            return

        def fallback() -> None:
            try:
                record = use.set_disabled(email, disabled)
            except AccountError as exc:
                self._flash(str(exc), error=True)
                return
            self._on_action_done("disabled", email, record)

        self._pending_email = email
        self._run_background(
            "disabled", "Đang lưu…",
            lambda: getattr(use, "set_disabled_async",
                            lambda _e, _d, _l: None)(email, disabled, self._listener),
            fallback,
        )

    def _on_approve(self, email: str) -> None:
        use = self._use_case()
        if use is None or self._busy:
            return
        approver = getattr(use, "approve_user", None)
        if not callable(approver):
            return

        def fallback() -> None:
            try:
                record = use.approve_user(email)
            except AccountError as exc:
                self._flash(str(exc), error=True)
                return
            self._on_action_done("approve", email, record)

        self._pending_email = email
        self._run_background(
            "approve", "Đang duyệt…",
            lambda: getattr(use, "approve_user_async",
                            lambda _e, _l: None)(email, self._listener),
            fallback,
        )

    def _on_remove(self, email: str) -> None:
        use = self._use_case()
        if use is None or self._busy:
            return

        def fallback() -> None:
            try:
                use.remove_user(email)
            except AccountError as exc:
                self._flash(str(exc), error=True)
                return
            self._on_action_done("remove", email, None)

        self._pending_email = email
        self._run_background(
            "remove", "Đang xóa…",
            lambda: getattr(use, "remove_user_async",
                            lambda _e, _l: None)(email, self._listener),
            fallback,
        )

    _MATRIX_PERMISSIONS = (
        PERM_ANALYZE_MOBILE,
        PERM_ANALYZE_DESKTOP,
        PERM_EXTRACT_DATA,
        PERM_MESSAGE_ADMIN,
    )

    def _open_permission_matrix(self) -> None:
        use = self._use_case()
        if use is None or not self._is_admin():
            return
        try:
            users = use.list_users()
        except Exception as exc:  # noqa: BLE001
            self._flash(str(exc), error=True)
            return
        dialog = QDialog(self)
        dialog.setWindowTitle("Ma trận phân quyền")
        dialog.setMinimumSize(760, 420)
        dialog.setObjectName("PageRoot")
        layout = QVBoxLayout(dialog)
        layout.setContentsMargins(20, 18, 20, 18)
        layout.setSpacing(12)
        title = QLabel("Ma trận phân quyền")
        title.setObjectName("PageTitle")
        layout.addWidget(title)
        sub = QLabel("Tài khoản quản trị toàn quyền luôn có mọi quyền. Các ô đánh dấu "
                     "cấp thêm quyền cho tài khoản người dùng.")
        sub.setObjectName("PageSubtitle")
        sub.setWordWrap(True)
        layout.addWidget(sub)

        table = QTableWidget(len(users), 1 + len(self._MATRIX_PERMISSIONS))
        headers = ["Tài khoản"] + [PERMISSION_LABELS[p] for p in self._MATRIX_PERMISSIONS]
        table.setHorizontalHeaderLabels(headers)
        table.verticalHeader().setVisible(False)
        table.horizontalHeader().setSectionResizeMode(0, QHeaderView.ResizeMode.Stretch)
        for col in range(1, 1 + len(self._MATRIX_PERMISSIONS)):
            table.horizontalHeader().setSectionResizeMode(col, QHeaderView.ResizeMode.ResizeToContents)
        table.horizontalHeader().setMinimumSectionSize(110)
        checks: dict[str, dict[str, QCheckBox]] = {}
        for row, record in enumerate(users):
            label = record.email + ("  (quản trị)" if record.is_admin else "")
            table.setItem(row, 0, QTableWidgetItem(label))
            checks[record.email] = {}
            for col, perm in enumerate(self._MATRIX_PERMISSIONS, start=1):
                cb = QCheckBox()
                cb.setChecked(perm in record.permissions)
                if record.is_admin:
                    cb.setEnabled(False)
                    cb.setChecked(True)
                checks[record.email][perm] = cb
                cell = QWidget()
                cell_layout = QHBoxLayout(cell)
                cell_layout.setContentsMargins(0, 0, 0, 0)
                cell_layout.addStretch(1)
                cell_layout.addWidget(cb)
                cell_layout.addStretch(1)
                table.setCellWidget(row, col, cell)
            table.setRowHeight(row, 36)
        layout.addWidget(table, 1)

        buttons = QHBoxLayout()
        buttons.addStretch(1)
        btn_save = QPushButton("Lưu")
        btn_save.setObjectName("PrimaryButton")
        btn_cancel = QPushButton("Đóng")
        btn_cancel.setObjectName("SmallButton")

        def _save() -> None:
            for record in users:
                if record.is_admin:
                    continue
                selected = {perm for perm in self._MATRIX_PERMISSIONS
                            if checks[record.email][perm].isChecked()}
                try:
                    use.set_permissions(record.email, selected)
                except Exception as exc:  # noqa: BLE001
                    self._flash(str(exc), error=True)
                    return
            self._flash("Đã lưu ma trận phân quyền.")
            dialog.accept()

        btn_save.clicked.connect(_save)
        btn_cancel.clicked.connect(dialog.reject)
        buttons.addWidget(btn_save)
        buttons.addWidget(btn_cancel)
        layout.addLayout(buttons)
        self._permission_matrix_dialog = dialog
        self._permission_matrix_save = _save
        self._permission_matrix_checks = checks
        dialog._matrix_save = _save
        dialog.exec()

    def _flash(self, text: str, error: bool = False) -> None:
        self.banner.setText(text)
        self.banner.setVisible(True)
        if error:
            self.notify.emit(text, "danger")
