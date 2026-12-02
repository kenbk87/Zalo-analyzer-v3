"""SettingsPage: giao diện, múi giờ, vị trí dữ liệu và mẫu báo cáo."""
from __future__ import annotations

from pathlib import Path
from typing import TYPE_CHECKING

from PySide6.QtCore import QUrl, Signal
from PySide6.QtGui import QDesktopServices
from PySide6.QtWidgets import (QComboBox, QDoubleSpinBox, QFormLayout,
                               QHBoxLayout, QLabel, QMessageBox, QPushButton,
                               QVBoxLayout, QWidget)

from zalo_analyzer.config.constants import APP_AUTHOR, APP_NAME, APP_VERSION

from ..components.cards import InfoBanner, Panel
from ..theme.tokens import FONT_SIZE

if TYPE_CHECKING:
    from ..app_context import AppContext


class SettingsPage(QWidget):
    """Cấu hình ứng dụng; mọi thay đổi được lưu qua SettingsStore."""

    themePreview = Signal(str)   # đổi ngay khi chọn (chưa lưu)
    saved = Signal()

    def __init__(self, ctx, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setObjectName("PageRoot")
        self._ctx = ctx

        layout = QVBoxLayout(self)
        layout.setContentsMargins(24, 20, 24, 20)
        layout.setSpacing(14)

        title = QLabel("Cài đặt")
        title.setObjectName("PageTitle")
        layout.addWidget(title)
        sub = QLabel("Tùy chỉnh giao diện và vị trí lưu dữ liệu. Cấu hình được giữ "
                     "giữa các lần chạy (QSettings).")
        sub.setObjectName("PageSubtitle")
        layout.addWidget(sub)

        self.banner = InfoBanner()
        self.banner.setVisible(False)
        layout.addWidget(self.banner)

        ui = Panel("Giao diện và thời gian")
        form = QFormLayout()
        form.setSpacing(10)
        self.theme_box = QComboBox()
        self.theme_box.addItem("Sáng", "light")
        self.theme_box.addItem("Tối", "dark")
        idx = self.theme_box.findData(self._ctx.theme)
        self.theme_box.setCurrentIndex(max(0, idx))
        self.theme_box.currentIndexChanged.connect(self._preview_theme)
        form.addRow("Chủ đề", self.theme_box)

        self.tz_spin = QDoubleSpinBox()
        self.tz_spin.setRange(-12.0, 14.0)
        self.tz_spin.setSingleStep(0.5)
        self.tz_spin.setDecimals(1)
        self.tz_spin.setSuffix(" giờ")
        self.tz_spin.setValue(float(self._ctx.tz_hours))
        form.addRow("Múi giờ hiển thị", self.tz_spin)
        ui.body_layout.addLayout(form)
        layout.addWidget(ui)

        storage = Panel("Vị trí dữ liệu")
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
            btn = QPushButton("Mở")
            btn.setMaximumWidth(64)
            btn.clicked.connect(lambda _=False, p=path: self._open_path(p))
            row.addWidget(key)
            row.addWidget(value, 1)
            row.addWidget(btn)
            storage.body_layout.addLayout(row)
        layout.addWidget(storage)

        actions = QHBoxLayout()
        self.btn_save = QPushButton("Lưu cài đặt")
        self.btn_save.setObjectName("PrimaryButton")
        self.btn_save.clicked.connect(self._save)
        self.btn_regen = QPushButton("Tạo lại mẫu báo cáo")
        self.btn_regen.clicked.connect(self._rebuild_template)
        self.btn_clean = QPushButton("Dọn cache")
        self.btn_clean.setObjectName("DangerButton")
        self.btn_clean.clicked.connect(self._clean_cache)
        actions.addWidget(self.btn_save)
        actions.addWidget(self.btn_regen)
        actions.addStretch(1)
        actions.addWidget(self.btn_clean)
        layout.addLayout(actions)

        about = Panel("Về ứng dụng")
        text = QLabel(
            APP_NAME + " " + APP_VERSION + " — " + APP_AUTHOR + "\n"
            "Kiến trúc: PySide6 (presentation) → use case (application) → "
            "protocol (domain) ← adapter (infrastructure).\n"
            "Engine trích xuất và phục hồi dùng lại zalo_analyzer.core: đọc SQLite, "
            "quét WAL / rollback journal, phục hồi bản ghi đã xóa, giải mã BinNet.")
        text.setWordWrap(True)
        text.setObjectName("AppBreadcrumb")
        about.body_layout.addWidget(text)
        layout.addWidget(about)
        layout.addStretch(1)

    # ------------------------------------------------------------- internal
    def _template_path(self) -> Path:
        from ...infrastructure.report_template import user_template_path
        return user_template_path()

    def _preview_theme(self, _index: int) -> None:
        self.themePreview.emit(self.theme_box.currentData())

    def _save(self) -> None:
        theme = self.theme_box.currentData()
        self._ctx.theme = theme
        self._ctx.tz_hours = float(self.tz_spin.value())
        self._ctx.save_theme()
        self._ctx.save_tz()
        self.banner.setText("Đã lưu cài đặt.")
        self.banner.setVisible(True)
        self.saved.emit()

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
            self.banner.setText("Không tạo được mẫu: " + str(exc))
            self.banner.setVisible(True)
            return
        self.banner.setText("Đã tạo mẫu báo cáo: " + str(target))
        self.banner.setVisible(True)

    def _clean_cache(self) -> None:
        root = self._ctx.paths.cache_dir
        if not root.is_dir():
            return
        files = [p for p in root.rglob("*") if p.is_file()]
        size = sum(p.stat().st_size for p in files)
        if not files:
            self.banner.setText("Cache đang trống.")
            self.banner.setVisible(True)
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
        self.banner.setText("Đã xóa " + str(removed) + " tệp cache.")
        self.banner.setVisible(True)


def _human_size(n: int) -> str:
    value = float(n)
    for unit in ("B", "KB", "MB", "GB"):
        if value < 1024:
            return f"{value:,.1f} {unit}".replace(",", ".")
        value /= 1024
    return f"{value:,.1f} TB".replace(",", ".")

