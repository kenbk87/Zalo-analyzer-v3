"""RecoveryPage: xem kết quả phục hồi dữ liệu của một case.

Chỉ đọc qua CaseRepository (không mở SQLite trực tiếp trong tầng UI).
"""
from __future__ import annotations

from pathlib import Path
from typing import TYPE_CHECKING

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (QComboBox, QFileDialog, QHBoxLayout, QLabel,
                               QPlainTextEdit, QPushButton, QVBoxLayout, QWidget)

from ..components.cards import InfoBanner, Panel, StatCard
from ..components.table import SimpleTable
from ..dialogs.detail import RecordDetailDialog
from zalo_analyzer.core.recovery.coverage import RecoveryCoverage

if TYPE_CHECKING:
    from ...context import AppContext


def _fmt_int(n) -> str:
    try:
        return f"{int(n):,}".replace(",", ".")
    except (TypeError, ValueError):
        return str(n)


STATUS_FILTERS = [
    ("Chỉ bản ghi phục hồi", "*"),
    ("Tất cả bản ghi trong case", None),
    ("Chỉ bản ghi đã xóa", "Đã xóa"),
    ("Bản ghi đã sửa", "Đã sửa"),
    ("Bản ghi đã thu hồi", "Đã thu hồi"),
    ("Đổi thuộc tính", "Đổi thuộc tính"),
]


class RecoveryPage(QWidget):
    """Thống kê và tra cứu các bản ghi đã phục hồi."""

    def __init__(self, ctx, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setObjectName("PageRoot")
        self._ctx = ctx
        self._case: Path | None = None
        self._search = ""
        self._rows: list[tuple] = []

        layout = QVBoxLayout(self)
        layout.setContentsMargins(24, 20, 24, 20)
        layout.setSpacing(14)

        title = QLabel("Phục hồi dữ liệu")
        title.setObjectName("PageTitle")
        layout.addWidget(title)
        sub = QLabel("Các bản ghi đã xóa, đã sửa hoặc đổi thuộc tính được công cụ "
                     "khôi phục từ WAL, journal, freeblock và freelist của SQLite.")
        sub.setObjectName("PageSubtitle")
        sub.setWordWrap(True)
        layout.addWidget(sub)

        pick_row = QHBoxLayout()
        self.case_lbl = QLabel("Chưa chọn hồ sơ")
        self.case_lbl.setObjectName("AppBreadcrumb")
        self.btn_pick = QPushButton("Mở case DB…")
        self.btn_pick.clicked.connect(self._pick_case)
        pick_row.addWidget(self.case_lbl, 1)
        pick_row.addWidget(self.btn_pick)
        layout.addLayout(pick_row)

        self.banner = InfoBanner()
        self.banner.setVisible(False)
        layout.addWidget(self.banner)

        cards = QHBoxLayout()
        cards.setSpacing(12)
        self.card_total = StatCard("Tổng phục hồi", "0")
        self.card_deleted = StatCard("Đã xóa", "0")
        self.card_sent = StatCard("Gửi lại / khôi phục", "0")
        self.card_attr = StatCard("Đổi thuộc tính", "0")
        for card in (self.card_total, self.card_deleted,
                     self.card_sent, self.card_attr):
            cards.addWidget(card)
        layout.addLayout(cards)

        coverage_panel = Panel("Bản kê phục hồi")
        self.coverage_lbl = QLabel("")
        self.coverage_lbl.setWordWrap(True)
        self.coverage_lbl.setObjectName("AppBreadcrumb")
        coverage_panel.body_layout.addWidget(self.coverage_lbl)
        layout.addWidget(coverage_panel)

        self.count_lbl = QLabel("")
        self.count_lbl.setObjectName("AppBreadcrumb")

        ctrl_row = QHBoxLayout()
        ctrl_row.addWidget(QLabel("Lọc"))
        self.filter_combo = QComboBox()
        for label, _value in STATUS_FILTERS:
            self.filter_combo.addItem(label)
        self.filter_combo.currentIndexChanged.connect(self._reload)
        ctrl_row.addWidget(self.filter_combo)
        ctrl_row.addStretch(1)
        layout.addLayout(ctrl_row)

        headers = ["Thời gian", "Chiều", "Trạng thái", "Người gửi", "Người nhận",
                   "Nội dung", "Ghi chú", "Nguồn"]
        self.table = SimpleTable(headers)
        self.table.set_stretch_column(5)
        self.table.set_column_widths({0: 150, 1: 90, 2: 120, 3: 140, 4: 120, 6: 190, 7: 120})
        self.table.rowActivated.connect(self._open_detail)
        self._extra_count = QLabel("")
        self._extra_count.setObjectName("AppBreadcrumb")
        row = self.table.layout().itemAt(0).layout()
        row.addWidget(QLabel("·"))
        row.addWidget(self._extra_count)
        layout.addWidget(self.table, 1)

        log_panel = Panel("Ghi chú kỹ thuật")
        self.notes = QPlainTextEdit()
        self.notes.setReadOnly(True)
        self.notes.setMaximumHeight(110)
        log_panel.body_layout.addWidget(self.notes)
        layout.addWidget(log_panel)

    # ------------------------------------------------------------------ API
    def set_case(self, path: Path) -> None:
        self._case = Path(path)
        self.case_lbl.setText(self._case.name)
        self._reload()

    def apply_search(self, text: str) -> None:
        self._search = (text or "").strip()
        self._reload()

    # ------------------------------------------------------------- internal
    def _pick_case(self) -> None:
        path, _ = QFileDialog.getOpenFileName(
            self, "Mở case DB", str(self._ctx.paths.case_dir),
            "Case Zalo (*.zalocase.sqlite);;SQLite (*.sqlite *.db)")
        if path:
            self.set_case(Path(path))

    def _reload(self) -> None:
        if self._case is None or not self._case.exists():
            self.banner.setText("Hãy chọn một case DB đã phân tích trước.")
            self.banner.setVisible(True)
            return
        index = self.filter_combo.currentIndex()
        status = STATUS_FILTERS[index][1] if 0 <= index < len(STATUS_FILTERS) else None
        try:
            meta = self._ctx.case_repo.meta(self._case)
            page = self._ctx.case_repo.messages_page(
                self._case, 0, 3000, self._search, status, self._ctx.tz_hours)
        except Exception as exc:  # noqa: BLE001
            self.banner.setText(f"Không đọc được case: {exc}")
            self.banner.setVisible(True)
            return
        self.banner.setVisible(False)
        self.card_total.set_value(_fmt_int(meta.get("recovered_total", 0)))
        self.card_deleted.set_value(_fmt_int(meta.get("recovered_deleted", 0)))
        self.card_sent.set_value(_fmt_int(meta.get("recovered_sent", 0)))
        self.card_attr.set_value(_fmt_int(meta.get("recovered_attr", 0)))
        raw_cov = meta.get("recovery")
        if raw_cov:
            self.coverage_lbl.setText(
                chr(10).join(RecoveryCoverage.from_meta(raw_cov).ui_lines()))
        else:
            self.coverage_lbl.setText(
                "Case được tạo bởi phiên bản cũ: chưa có bản kê phục hồi. Hãy phân tích lại để có số liệu.")

        self._rows = list(page.rows)
        table_rows = []
        for r in self._rows:
            table_rows.append((r[1], r[2], r[3], r[4], r[5],
                               (r[6] or "").replace("\n", " ")[:160], r[8], r[11]))
        self.table.set_rows(table_rows)
        self._extra_count.setText(_fmt_int(len(self._rows)) + " bản ghi")
        self.notes.setPlainText(
            "Nguồn phục hồi:\n"
            "- Nền tảng: " + str(meta.get("platform", "?")) + "\n"
            "- SHA-256 ảnh gốc: " + str(meta.get("sha256", "—"))[:32] + "\n"
            "- Tổng tin nhắn (kể cả phục hồi): "
            + _fmt_int(meta.get("message_count", 0)) + "\n"
            "- Tổng bản ghi phục hồi: " + _fmt_int(meta.get("recovered_total", 0)))

    def _open_detail(self, row: int) -> None:
        if 0 <= row < len(self._rows):
            RecordDetailDialog(self._rows[row], parent=self).exec()

