"""CasesPage: danh sách hồ sơ, bộ lọc trạng thái, panel chi tiết."""
from __future__ import annotations

from pathlib import Path
from typing import TYPE_CHECKING

from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import (QFrame, QHBoxLayout, QLabel, QMessageBox, QPushButton,
                               QVBoxLayout, QWidget)

from ..components.cards import InfoBanner, Panel
from ..components.table import SimpleTable
from ..components.inputs import TagChip
from ..theme.icons import make_icon

if TYPE_CHECKING:
    from ...context import AppContext


def _fmt_int(n: int) -> str:
    return f"{n:,}".replace(",", ".")


class CasesPage(QWidget):
    """Danh sách hồ sơ + panel chi tiết."""

    case_selected = Signal(str)  # path
    case_open_requested = Signal(str)
    case_deleted = Signal(str)  # path đã xóa
    notify = Signal(str, str)  # (thông điệp, loại)

    def __init__(self, ctx, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setObjectName("PageRoot")
        self._ctx = ctx
        self._cases = []
        self._current: Path | None = None

        layout = QHBoxLayout(self)
        layout.setContentsMargins(24, 20, 24, 20)
        layout.setSpacing(16)

        # Cột trái: bảng hồ sơ
        left = QVBoxLayout()
        title = QLabel("Hồ sơ vụ việc")
        title.setObjectName("PageTitle")
        sub = QLabel(
            "Mỗi hồ sơ là một bằng chứng đã phân tích — có thể mở lại "
            "để tra cứu mà không cần phân tích lại.")
        sub.setObjectName("PageSubtitle")
        sub.setWordWrap(True)
        left.addWidget(title)
        left.addWidget(sub)

        # filter bar
        filter_bar = QHBoxLayout()
        filter_bar.setSpacing(8)
        self.btn_all = QPushButton("Tất cả")
        self.btn_all.setCheckable(True)
        self.btn_all.setChecked(True)
        self.btn_active = QPushButton("Đang mở")
        self.btn_active.setCheckable(True)
        self.btn_closed = QPushButton("Đã đóng")
        self.btn_closed.setCheckable(True)
        for b in (self.btn_all, self.btn_active, self.btn_closed):
            b.setObjectName("SidebarItem")
            filter_bar.addWidget(b)
        filter_bar.addStretch(1)
        self.btn_refresh = QPushButton("Làm mới")
        self.btn_refresh.setIcon(make_icon("refresh"))
        filter_bar.addWidget(self.btn_refresh)
        left.addLayout(filter_bar)

        self.banner = InfoBanner()
        left.addWidget(self.banner)

        headers = ["Tên", "Nền tảng", "Tin nhắn", "Phục hồi", "Cập nhật",
                   "Trạng thái"]
        self.table = SimpleTable(headers)
        self.table.set_stretch_column(0)
        self.table.set_column_widths({1: 110, 2: 96, 3: 96, 4: 150, 5: 110})
        self.table.rowActivated.connect(self._on_row_activated)
        left.addWidget(self.table, 1)
        layout.addLayout(left, 2)

        # Cột phải: panel chi tiết
        self.detail_panel = Panel("Chi tiết hồ sơ")
        self.detail_panel.setMinimumWidth(280)
        self.detail_panel.setMaximumWidth(380)
        layout.addWidget(self.detail_panel, 1)
        self._show_placeholder()

        # signals
        self.btn_all.clicked.connect(lambda: self._set_filter("all"))
        self.btn_active.clicked.connect(lambda: self._set_filter("active"))
        self.btn_closed.clicked.connect(lambda: self._set_filter("closed"))
        self.btn_refresh.clicked.connect(self.refresh)

        self._filter = "all"
        self.refresh()

    # -------------------------------------------------------- public
    def refresh(self) -> None:
        try:
            self._cases = self._ctx.case_repo.list_cases()
        except Exception as exc:  # noqa: BLE001
            self.banner.setText(f"Không đọc được danh sách hồ sơ: {exc}")
            self.banner.setVisible(True)
            self._cases = []
            return
        if not self._cases:
            self.banner.setText(
                "Chưa có hồ sơ nào. Hãy phân tích một bằng chứng ở trang "
                "Phân tích ảnh để tạo hồ sơ đầu tiên.")
            self.banner.setVisible(True)
        else:
            self.banner.setVisible(False)
        self._apply_filter()

    def apply_search(self, text: str) -> None:
        self.table.search_input.setText(text)

    def set_current_case(self, path: str | Path) -> None:
        """Đánh dấu hồ sơ đang mở trong bảng và hiện chi tiết."""
        self._current = Path(path)
        self._apply_filter()

    def open_case(self, path: str) -> None:
        self.set_current_case(path)

    # -------------------------------------------------------- internal
    def _set_filter(self, name: str) -> None:
        self._filter = name
        for b, n in ((self.btn_all, "all"), (self.btn_active, "active"),
                     (self.btn_closed, "closed")):
            b.setChecked(n == name)
        self._apply_filter()

    def _visible_cases(self) -> list:
        out = []
        for c in self._cases:
            if self._filter == "active" and c.state in ("closed", "archived"):
                continue
            if self._filter == "closed" and c.state not in ("closed", "archived"):
                continue
            out.append(c)
        return out

    def _visible_rows(self) -> list[tuple]:
        return [(c.name, c.platform, _fmt_int(c.messages), _fmt_int(c.recovered),
                 c.updated_at, c.state or "active")
                for c in self._visible_cases()]

    def _apply_filter(self) -> None:
        visible = self._visible_cases()
        self.table.set_rows(self._visible_rows())
        if not self._current:
            return
        for i, c in enumerate(visible):
            if str(c.case_path) == str(self._current):
                self.table.table.selectRow(i)
                self._show_detail(c)
                return

    def _on_row_activated(self, row: int) -> None:
        visible = self._visible_cases()
        if 0 <= row < len(visible):
            c = visible[row]
            self._current = Path(c.case_path)
            self._show_detail(c)
            self.case_open_requested.emit(str(c.case_path))

    def _clear_detail(self) -> None:
        while self.detail_panel.body_layout.count():
            item = self.detail_panel.body_layout.takeAt(0)
            w = item.widget()
            if w is not None:
                w.setParent(None)
                w.deleteLater()

    def _show_placeholder(self) -> None:
        self._clear_detail()
        hint = QLabel("Chọn một hồ sơ ở danh sách bên trái để xem chi tiết.")
        hint.setObjectName("CardCaption")
        hint.setWordWrap(True)
        self.detail_panel.add(hint)
        self.detail_panel.body_layout.addStretch(1)

    def _show_detail(self, c) -> None:
        self._clear_detail()
        self.detail_panel.add(self._kv("Tên", c.name))
        self.detail_panel.add(self._kv("Nền tảng", c.platform or "—"))
        self.detail_panel.add(self._kv("Tin nhắn", _fmt_int(c.messages)))
        self.detail_panel.add(self._kv("Phục hồi", _fmt_int(c.recovered)))
        self.detail_panel.add(self._kv("Hội thoại", _fmt_int(c.conversations)))
        self.detail_panel.add(self._kv("Danh bạ", _fmt_int(c.contacts)))
        self.detail_panel.add(self._kv("Cuộc gọi", _fmt_int(c.calls)))
        self.detail_panel.add(self._kv("SHA-256",
                                       c.sha256[:16] + "..." if c.sha256 else "—"))
        self.detail_panel.add(self._kv("Tệp hồ sơ", Path(c.case_path).name))
        chip = TagChip("Đang mở" if c.state not in ("closed", "archived")
                       else "Đã đóng",
                       "success" if c.state not in ("closed", "archived")
                       else "muted")
        chip_row = QHBoxLayout()
        chip_row.addWidget(chip)
        chip_row.addStretch(1)
        self.detail_panel.addLayout(chip_row)
        btn_open = QPushButton("Mở trong trang Dữ liệu")
        btn_open.setObjectName("PrimaryButton")
        btn_open.clicked.connect(
            lambda: self.case_open_requested.emit(str(c.case_path)))
        self.detail_panel.add(btn_open)
        btn_delete = QPushButton("Xóa hồ sơ…")
        btn_delete.setObjectName("DangerButton")
        btn_delete.clicked.connect(self._delete_current)
        self.detail_panel.add(btn_delete)
        self.detail_panel.body_layout.addStretch(1)

    def _delete_current(self) -> None:
        """Xác nhận rồi xóa hồ sơ đang chọn (DB + dữ liệu giải nén do app tạo)."""
        if self._current is None:
            return
        current = Path(self._current)
        case = next((c for c in self._cases if str(c.case_path) == str(current)), None)
        name = case.name if case is not None else current.stem
        box = QMessageBox(self)
        box.setIcon(QMessageBox.Warning)
        box.setWindowTitle("Xóa hồ sơ")
        box.setText(f"Xóa hồ sơ \"{name}\"?")
        box.setInformativeText(
            "Toàn bộ dữ liệu của hồ sơ sẽ bị xóa và không thể khôi phục. "
            "Ảnh bằng chứng gốc không bị xóa.")
        btn_delete = box.addButton("Xóa hồ sơ", QMessageBox.DestructiveRole)
        btn_cancel = box.addButton("Hủy", QMessageBox.RejectRole)
        box.setDefaultButton(btn_cancel)
        box.exec()
        if box.clickedButton() is not btn_delete:
            return
        try:
            result = self._ctx.case_repo.delete_case(current)
        except Exception as exc:  # noqa: BLE001 - báo lỗi cho người dùng
            self.notify.emit(f"Không xóa được hồ sơ: {exc}", "danger")
            return
        self._current = None
        self.refresh()
        self._show_placeholder()
        errors = list(result.get("errors") or [])
        if errors:
            self.notify.emit("Đã xóa hồ sơ nhưng còn lỗi: " + "; ".join(errors), "warning")
        else:
            self.notify.emit("Đã xóa hồ sơ: " + name, "success")
        self.case_deleted.emit(str(current))

    def _kv(self, label: str, value: str) -> QFrame:
        row = QFrame()
        layout = QVBoxLayout(row)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(2)
        l = QLabel(label)
        l.setObjectName("CardCaption")
        v = QLabel(value)
        v.setWordWrap(True)
        v.setTextInteractionFlags(Qt.TextSelectableByMouse)
        layout.addWidget(l)
        layout.addWidget(v)
        return row
