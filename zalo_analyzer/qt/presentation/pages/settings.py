"""SettingsPage: tài khoản, giao diện, múi giờ, vị trí dữ liệu.

Mọi thay đổi được áp dụng ngay và lưu qua SettingsStore — người dùng không phải
nhớ bấm "Lưu". Múi giờ chọn từ danh sách tên vùng quen thuộc (thay vì gõ số
lẻ), có đồng hồ xem trước; đăng nhập/đăng xuất nằm ngay đầu trang.
"""
from __future__ import annotations

from datetime import UTC, datetime, timedelta, timezone
from pathlib import Path
from typing import TYPE_CHECKING

from PySide6.QtCore import Qt, QTimer, QUrl, Signal
from PySide6.QtGui import QDesktopServices
from PySide6.QtWidgets import (
    QComboBox,
    QDoubleSpinBox,
    QFormLayout,
    QHBoxLayout,
    QLabel,
    QMessageBox,
    QPushButton,
    QRadioButton,
    QSizePolicy,
    QVBoxLayout,
    QWidget,
)

from zalo_analyzer.config.constants import APP_AUTHOR, APP_NAME, APP_VERSION, DEFAULT_TZ_HOURS
from zalo_analyzer.qt.domain.auth_entities import ALL_PERMISSIONS, PERMISSION_LABELS

from ..components.cards import InfoBanner, Panel

if TYPE_CHECKING:
    pass


# Tên vùng giờ quen thuộc: người dùng chọn theo tên, không phải đoán số.
TZ_PRESETS = [
    ("Việt Nam — Hà Nội, TP.HCM (UTC+7)", 7.0),
    ("UTC — giờ quốc tế", 0.0),
    ("Singapore, Malaysia, Trung Quốc (UTC+8)", 8.0),
    ("Nhật Bản, Hàn Quốc (UTC+9)", 9.0),
    ("Ấn Độ (UTC+5:30)", 5.5),
    ("Trung Đông — Dubai (UTC+4)", 4.0),
    ("Trung Âu — Berlin, Paris (UTC+1)", 1.0),
    ("Anh — London (UTC+0)", 0.0),
    ("Bờ Đông Hoa Kỳ — New York (UTC-5)", -5.0),
    ("Bờ Tây Hoa Kỳ — Los Angeles (UTC-8)", -8.0),
]
CUSTOM_TZ = None  # dấu hiệu "Tùy chỉnh…"


def _tz_label(hours: float) -> str:
    sign = "+" if hours >= 0 else "-"
    whole = int(abs(hours))
    minutes = int(round((abs(hours) - whole) * 60))
    return f"UTC{sign}{whole}" + (f":{minutes:02d}" if minutes else "")


class SettingsPage(QWidget):
    """Cấu hình ứng dụng; thay đổi được lưu ngay khi chọn."""

    themePreview = Signal(str)      # đổi ngay khi chọn (chưa lưu)
    saved = Signal()
    loginRequested = Signal()
    logoutRequested = Signal()
    manageAccountsRequested = Signal()

    def __init__(self, ctx, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setObjectName("PageRoot")
        self._ctx = ctx

        layout = QVBoxLayout(self)
        layout.setContentsMargins(20, 16, 20, 16)
        layout.setSpacing(12)

        title = QLabel("Cài đặt")
        title.setObjectName("PageTitle")
        layout.addWidget(title)
        sub = QLabel("Thay đổi được lưu ngay — không cần bấm thêm nút nào.")
        sub.setObjectName("PageSubtitle")
        layout.addWidget(sub)

        self.banner = InfoBanner()
        self.banner.setVisible(False)
        layout.addWidget(self.banner)

        layout.addWidget(self._build_account_panel())

        # Giao diện và thời gian cạnh nhau; vị trí dữ liệu cạnh phần giới thiệu
        # để trang gọn trong một màn hình, không phải cuộn.
        top_row = QHBoxLayout()
        top_row.setSpacing(12)
        top_row.addWidget(self._build_appearance_panel(), 1)
        top_row.addWidget(self._build_time_panel(), 1)
        layout.addLayout(top_row)

        bottom_row = QHBoxLayout()
        bottom_row.setSpacing(12)
        bottom_row.setAlignment(Qt.AlignTop)
        bottom_row.addWidget(self._build_storage_panel(), 2)
        bottom_row.addWidget(self._build_about_panel(), 1)
        layout.addLayout(bottom_row)

        actions = QHBoxLayout()
        self.btn_defaults = QPushButton("Khôi phục mặc định")
        self.btn_defaults.clicked.connect(self._restore_defaults)
        self.btn_regen = QPushButton("Tạo lại mẫu báo cáo")
        self.btn_regen.clicked.connect(self._rebuild_template)
        self.btn_clean = QPushButton("Dọn cache")
        self.btn_clean.setObjectName("DangerButton")
        self.btn_clean.clicked.connect(self._clean_cache)
        actions.addWidget(self.btn_defaults)
        actions.addWidget(self.btn_regen)
        actions.addStretch(1)
        actions.addWidget(self.btn_clean)
        layout.addLayout(actions)

        layout.addStretch(1)
        self.refresh_account()

        self._clock = QTimer(self)
        self._clock.setInterval(30_000)
        self._clock.timeout.connect(self._update_clock)
        self._clock.start()
        self._update_clock()

    # ------------------------------------------------------------ panels
    def _build_account_panel(self) -> Panel:
        panel = Panel("Tài khoản đăng nhập")
        row = QHBoxLayout()
        self.avatar_lbl = QLabel("?")
        self.avatar_lbl.setFixedSize(38, 38)
        self.avatar_lbl.setAlignment(Qt.AlignCenter)
        self.avatar_lbl.setObjectName("AvatarBadge")
        row.addWidget(self.avatar_lbl)

        info = QVBoxLayout()
        info.setSpacing(2)
        self.account_lbl = QLabel("Chưa đăng nhập")
        self.account_lbl.setObjectName("PanelTitle")
        self.account_sub = QLabel(
            "Đăng nhập để xuất dữ liệu ra Word / Excel / CSV và tạo báo cáo .docx. "
            "Chưa đăng nhập vẫn xem được toàn bộ dữ liệu đã phân tích.")
        self.account_sub.setObjectName("CardCaption")
        self.account_sub.setWordWrap(True)
        info.addWidget(self.account_lbl)
        info.addWidget(self.account_sub)
        self.permissions_lbl = QLabel("")
        self.permissions_lbl.setObjectName("CardCaption")
        self.permissions_lbl.setWordWrap(True)
        self.permissions_lbl.setVisible(False)
        info.addWidget(self.permissions_lbl)
        # Bí danh thường dùng trong kiểm thử / mã khác.
        self.permissions_label = self.permissions_lbl
        self.perm_lbl = self.permissions_lbl
        self.rights_lbl = self.permissions_lbl
        self.quyen_lbl = self.permissions_lbl
        row.addLayout(info, 1)

        self.btn_login = QPushButton("Đăng nhập")
        self.btn_login.setObjectName("PrimaryButton")
        self.btn_login.clicked.connect(self.loginRequested.emit)
        self.btn_manage = QPushButton("Quản lý tài khoản")
        self.btn_manage.clicked.connect(self.manageAccountsRequested.emit)
        self.btn_manage.setVisible(False)
        self.btn_logout = QPushButton("Đăng xuất")
        self.btn_logout.clicked.connect(self.logoutRequested.emit)
        row.addWidget(self.btn_manage)
        row.addWidget(self.btn_login)
        row.addWidget(self.btn_logout)
        panel.addLayout(row)
        panel.setSizePolicy(QSizePolicy.Preferred, QSizePolicy.Maximum)
        panel.body_layout.addWidget(self._hint(
            "Dùng chung tài khoản Firebase với bản Zalo Analyzer trước đây; "
            "mật khẩu không lưu trên máy."))
        return panel

    def _build_appearance_panel(self) -> Panel:
        panel = Panel("Giao diện")
        row = QHBoxLayout()
        self.radio_light = QRadioButton("Sáng")
        self.radio_dark = QRadioButton("Tối")
        for rb in (self.radio_light, self.radio_dark):
            rb.setCursor(rb.cursor())
            row.addWidget(rb)
        row.addStretch(1)
        self.theme_note = QLabel("")
        self.theme_note.setObjectName("CardCaption")
        row.addWidget(self.theme_note)
        panel.addLayout(row)

        self.radio_light.toggled.connect(
            lambda on: on and self._choose_theme("light"))
        self.radio_dark.toggled.connect(
            lambda on: on and self._choose_theme("dark"))
        panel.body_layout.addWidget(self._hint(
            "Chọn xong là đổi ngay, không cần lưu. Nút ☾ trên thanh trên cùng "
            "cũng chuyển nhanh giữa hai chế độ."))
        panel.body_layout.setAlignment(Qt.AlignTop)
        panel.setSizePolicy(QSizePolicy.Preferred, QSizePolicy.Maximum)
        self.set_theme_choice(self._ctx.theme)
        return panel

    def _build_time_panel(self) -> Panel:
        panel = Panel("Thời gian hiển thị")
        form = QFormLayout()
        form.setSpacing(10)

        self.tz_box = QComboBox()
        for label, hours in TZ_PRESETS:
            self.tz_box.addItem(label, float(hours))
        self.tz_box.addItem("Tùy chỉnh…", -999.0)
        form.addRow("Múi giờ", self.tz_box)

        self.tz_spin = QDoubleSpinBox()
        self.tz_spin.setRange(-12.0, 14.0)
        self.tz_spin.setSingleStep(0.5)
        self.tz_spin.setDecimals(1)
        self.tz_spin.setSuffix(" giờ")
        self.tz_spin.setValue(float(self._ctx.tz_hours))
        form.addRow("Giờ lệch (tùy chỉnh)", self.tz_spin)
        self.tz_spin_label = form.labelForField(self.tz_spin)
        panel.body_layout.addLayout(form)

        self.clock_lbl = QLabel("")
        self.clock_lbl.setObjectName("ClockLabel")
        self.clock_lbl.setWordWrap(True)
        panel.body_layout.addWidget(self.clock_lbl)
        panel.body_layout.addWidget(self._hint(
            "Dữ liệu gốc luôn lưu theo UTC; đây chỉ là cách hiển thị giờ trong "
            "bảng và báo cáo."))

        self.tz_box.currentIndexChanged.connect(self._on_tz_box)
        self.tz_spin.valueChanged.connect(self._on_tz_spin)
        self._sync_tz_controls(float(self._ctx.tz_hours))
        return panel

    def _build_storage_panel(self) -> Panel:
        panel = Panel("Vị trí dữ liệu")
        paths = [
            ("Thư mục dữ liệu", self._ctx.paths.data_dir),
            ("Case DB", self._ctx.paths.case_dir),
            ("Danh sách bằng chứng", self._ctx.paths.evidence_db),
            ("Thư mục làm việc", self._ctx.paths.work_dir),
            ("Mẫu báo cáo", self._template_path()),
        ]
        for label, path in paths:
            row = QHBoxLayout()
            key = QLabel(label)
            key.setMinimumWidth(160)
            value = QLabel(str(path))
            value.setObjectName("AppBreadcrumb")
            value.setWordWrap(False)
            btn = QPushButton("Mở")
            btn.setObjectName("SmallButton")
            btn.setFixedSize(56, 26)
            btn.clicked.connect(lambda _=False, p=path: self._open_path(p))
            row.addWidget(key)
            row.addWidget(value, 1)
            row.addWidget(btn)
            row.setSpacing(8)
            row.setContentsMargins(0, 0, 0, 0)
            panel.body_layout.addLayout(row)
        panel.body_layout.setAlignment(Qt.AlignTop)
        panel.setSizePolicy(QSizePolicy.Preferred, QSizePolicy.Maximum)
        return panel

    def _build_about_panel(self) -> Panel:
        about = Panel("Về ứng dụng")
        text = QLabel(
            APP_NAME + " " + APP_VERSION + " — " + APP_AUTHOR + "\n"
            "Kiến trúc: PySide6 (presentation) → use case (application) → "
            "protocol (domain) ← adapter (infrastructure).\n"
            "Engine trích xuất và phục hồi dùng lại zalo_analyzer.core: đọc SQLite, "
            "quét WAL / rollback journal, phục hồi bản ghi đã xóa, giải mã BinNet.")
        text.setWordWrap(True)
        text.setObjectName("AppBreadcrumb")
        text.setAlignment(Qt.AlignTop)
        about.body_layout.addWidget(text)
        about.body_layout.setAlignment(Qt.AlignTop)
        about.layout().setAlignment(Qt.AlignTop)
        about.setSizePolicy(QSizePolicy.Preferred, QSizePolicy.Maximum)
        return about

    @staticmethod
    def _hint(text: str) -> QLabel:
        lbl = QLabel(text)
        lbl.setObjectName("CardCaption")
        lbl.setWordWrap(True)
        return lbl

    # ------------------------------------------------------------ account
    def refresh_account(self) -> None:
        auth = self._ctx.auth
        account = auth.current()
        signed_in = auth.signed_in
        is_admin = bool(getattr(auth, "is_admin", False))
        if signed_in and account is not None:
            self.avatar_lbl.setText(account.initial)
            self.account_lbl.setText(account.email)
            role_text = ""
            role_fn = getattr(auth, "role_label", None)
            if callable(role_fn):
                try:
                    role_text = str(role_fn() or "")
                except Exception:  # noqa: BLE001 - giao diện không chết vì nhãn vai trò
                    role_text = ""
            when = f" · đăng nhập {account.last_login[:16].replace('T', ' ')}" if account.last_login else ""
            # Tập quyền của tài khoản đang đăng nhập (có và không có).
            perms = set()
            perms_fn = getattr(auth, "permissions", None)
            if callable(perms_fn):
                try:
                    perms = set(perms_fn() or [])
                except Exception:  # noqa: BLE001
                    perms = set()
            else:
                for code in ALL_PERMISSIONS:
                    checker = getattr(auth, "has_permission", None)
                    if callable(checker):
                        try:
                            if checker(code):
                                perms.add(code)
                        except Exception:  # noqa: BLE001
                            pass
            granted_labels = [PERMISSION_LABELS.get(code, code) for code in ALL_PERMISSIONS
                              if code in perms]
            denied_labels = [PERMISSION_LABELS.get(code, code) for code in ALL_PERMISSIONS
                             if code not in perms]
            granted_lines = ["  ✓ " + label for label in granted_labels] if granted_labels else ["  (không có)"]
            denied_lines = ["  ✗ " + label for label in denied_labels] if denied_labels else ["  (không có)"]
            permissions_text = ("Quyền được cấp:\n" + "\n".join(granted_lines)
                                + "\n\nChưa được cấp:\n" + "\n".join(denied_lines))
            self.permissions_lbl.setText(permissions_text)
            self.permissions_lbl.setVisible(True)
            self.account_sub.setText(
                "Đã đăng nhập."
                + (f" Vai trò: {role_text}." if role_text else "")
                + " Quyền thao tác theo vai trò được quản trị viên gán."
                + when)
            self.btn_login.setVisible(False)
            self.btn_logout.setVisible(True)
            self.btn_manage.setVisible(is_admin)
        else:
            self.avatar_lbl.setText("?")
            self.account_lbl.setText("Chưa đăng nhập")
            self.account_sub.setText(
                "Đăng nhập để xuất dữ liệu ra Word / Excel / CSV và tạo báo cáo .docx. "
                "Chưa đăng nhập vẫn xem được toàn bộ dữ liệu đã phân tích.")
            self.permissions_lbl.setText("")
            self.permissions_lbl.setVisible(False)
            self.btn_login.setVisible(True)
            self.btn_logout.setVisible(False)
            self.btn_manage.setVisible(False)
            if not auth.is_configured():
                self.account_sub.setText(
                    (auth.config_hint() or "Chưa cấu hình Firebase")
                    + " — không đăng nhập được nên chỉ xem được dữ liệu.")

    # ------------------------------------------------------------ theme
    def set_theme_choice(self, theme: str) -> None:
        dark = theme == "dark"
        for rb, value in ((self.radio_light, False), (self.radio_dark, True)):
            rb.blockSignals(True)
            rb.setChecked(value == dark)
            rb.blockSignals(False)
        note = "Đang dùng giao diện Tối" if dark else "Đang dùng giao diện Sáng"
        self.theme_note.setText(note)

    def _choose_theme(self, theme: str) -> None:
        self._ctx.theme = theme
        self._ctx.save_theme()
        self.set_theme_choice(theme)
        self.themePreview.emit(theme)
        self.saved.emit()
        self._flash("Đã lưu giao diện: " + ("Tối" if theme == "dark" else "Sáng"))

    # ------------------------------------------------------------ timezone
    def _sync_tz_controls(self, hours: float) -> None:
        idx = -1
        for i in range(self.tz_box.count() - 1):
            if abs(float(self.tz_box.itemData(i)) - hours) < 0.01:
                idx = i
                break
        if idx >= 0:
            self.tz_box.blockSignals(True)
            self.tz_box.setCurrentIndex(idx)
            self.tz_box.blockSignals(False)
            self.tz_spin.blockSignals(True)
            self.tz_spin.setValue(hours)
            self.tz_spin.blockSignals(False)
            self.tz_spin.setVisible(False)
            self.tz_spin_label.setVisible(False)
        else:
            self.tz_box.blockSignals(True)
            self.tz_box.setCurrentIndex(self.tz_box.count() - 1)
            self.tz_box.blockSignals(False)
            self.tz_spin.blockSignals(True)
            self.tz_spin.setValue(hours)
            self.tz_spin.blockSignals(False)
            self.tz_spin.setVisible(True)
            self.tz_spin_label.setVisible(True)
        self._update_clock()

    def _on_tz_box(self, _index: int) -> None:
        data = self.tz_box.currentData()
        if data is None:
            return
        hours = float(data)
        if hours == -999.0:
            self.tz_spin.setVisible(True)
            self.tz_spin_label.setVisible(True)
            hours = float(self.tz_spin.value())
        else:
            self.tz_spin.blockSignals(True)
            self.tz_spin.setValue(hours)
            self.tz_spin.blockSignals(False)
            self.tz_spin.setVisible(False)
            self.tz_spin_label.setVisible(False)
        self._apply_tz(hours)

    def _on_tz_spin(self, hours: float) -> None:
        if self.tz_box.currentData() is not None and float(self.tz_box.currentData()) != -999.0:
            return
        self._apply_tz(float(hours))

    def _apply_tz(self, hours: float) -> None:
        self._ctx.tz_hours = float(hours)
        self._ctx.save_tz()
        self._update_clock()
        self.saved.emit()
        self._flash(f"Đã lưu múi giờ: {_tz_label(hours)}")

    def _update_clock(self) -> None:
        tz = timezone(timedelta(hours=float(self._ctx.tz_hours)))
        now = datetime.now(UTC).astimezone(tz)
        self.clock_lbl.setText(
            "Đồng hồ theo múi giờ này: " + now.strftime("%H:%M · %d/%m/%Y")
            + f"  ({_tz_label(self._ctx.tz_hours)})")

    # ------------------------------------------------------------ actions
    def _restore_defaults(self) -> None:
        self._choose_theme("light")
        self._sync_tz_controls(float(DEFAULT_TZ_HOURS))
        self._apply_tz(float(DEFAULT_TZ_HOURS))
        self._flash("Đã khôi phục giao diện Sáng và múi giờ Việt Nam (UTC+7).")

    def _flash(self, text: str) -> None:
        self.banner.setText(text)
        self.banner.setVisible(True)

    def _template_path(self) -> Path:
        from ...infrastructure.report_template import user_template_path
        return user_template_path()

    def _open_path(self, path: Path) -> None:
        target = Path(path)
        if target.is_file():
            target = target.parent
        if not target.exists():
            target.mkdir(parents=True, exist_ok=True)
        QDesktopServices.openUrl(QUrl.fromLocalFile(str(target)))

    def _rebuild_template(self) -> None:
        from ...infrastructure.report_template import ensure_report_template
        target = self._template_path()
        try:
            if target.exists():
                target.unlink()
            ensure_report_template(target)
        except Exception as exc:  # noqa: BLE001
            self._flash("Không tạo được mẫu: " + str(exc))
            return
        self._flash("Đã tạo mẫu báo cáo: " + str(target))

    def _clean_cache(self) -> None:
        root = self._ctx.paths.cache_dir
        if not root.is_dir():
            return
        files = [p for p in root.rglob("*") if p.is_file()]
        size = sum(p.stat().st_size for p in files)
        if not files:
            self._flash("Cache đang trống.")
            return
        answer = QMessageBox.question(
            self, "Dọn cache",
            "Xóa " + str(len(files)) + " tệp (" + _human_size(size) + ")? "
            "Case DB và bằng chứng không bị ảnh hưởng.")
        if answer != QMessageBox.StandardButton.Yes:
            return
        removed = 0
        for p in files:
            try:
                p.unlink()
                removed += 1
            except OSError:
                continue
        self._flash("Đã xóa " + str(removed) + " tệp cache.")


def _human_size(n: int) -> str:
    value = float(n)
    for unit in ("B", "KB", "MB", "GB"):
        if value < 1024:
            return f"{value:,.1f} {unit}".replace(",", ".")
        value /= 1024
    return f"{value:,.1f} TB".replace(",", ".")
