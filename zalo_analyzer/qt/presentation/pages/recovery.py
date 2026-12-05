"""RecoveryPage: xem kết quả phục hồi dữ liệu của một case.

Bố cục: thẻ tổng hợp ở trên, bảng tin nhắn phục hồi chiếm phần lớn diện tích,
bản kê phục hồi nằm ở cột phải (chọn/sao chép được, ẩn/hiện được) để không
đẩy bảng dữ liệu xuống quá nhỏ.

Chỉ đọc qua CaseRepository (không mở SQLite trực tiếp trong tầng UI).
"""
from __future__ import annotations

from pathlib import Path
from typing import TYPE_CHECKING

from PySide6.QtCore import Qt, QTimer
from PySide6.QtGui import QGuiApplication
from PySide6.QtWidgets import (
    QComboBox,
    QFileDialog,
    QHBoxLayout,
    QLabel,
    QPlainTextEdit,
    QPushButton,
    QSplitter,
    QVBoxLayout,
    QWidget,
)

from zalo_analyzer.core.recovery.coverage import RecoveryCoverage
from zalo_analyzer.core.recovery.labels import STATUS_ATTR, STATUS_DELETED, STATUS_EDITED

from ..components.cards import InfoBanner, Panel, StatCard
from ..components.table import SimpleTable
from ..dialogs.detail import RecordDetailDialog

if TYPE_CHECKING:
    pass


def _fmt_int(n) -> str:
    try:
        return f"{int(n):,}".replace(",", ".")
    except (TypeError, ValueError):
        return str(n)


# Nhãn hiển thị có thể khác, nhưng giá trị lọc phải đúng chuỗi CaseStore lưu.
STATUS_FILTERS = [
    ("Chỉ bản ghi phục hồi", "*"),
    ("Tất cả bản ghi trong case", None),
    ("Chỉ bản ghi đã xóa", STATUS_DELETED),
    ("Bản ghi đã sửa/thu hồi", STATUS_EDITED),
    ("Đổi thuộc tính", STATUS_ATTR),
]

HEADERS = ["Thời gian", "Chiều", "Trạng thái", "Người gửi", "Người nhận",
           "Nội dung", "Ghi chú", "Nguồn"]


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
        pick_row.setSpacing(8)
        self.case_lbl = QLabel("Chưa chọn hồ sơ")
        self.case_lbl.setObjectName("AppBreadcrumb")
        self.btn_pick = QPushButton("Mở case DB…")
        self.btn_pick.clicked.connect(self._pick_case)
        self.btn_refresh = QPushButton("Làm mới")
        self.btn_refresh.clicked.connect(self._reload)
        pick_row.addWidget(self.case_lbl, 1)
        pick_row.addWidget(self.btn_refresh)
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

        ctrl_row = QHBoxLayout()
        ctrl_row.setSpacing(8)
        ctrl_row.addWidget(QLabel("Lọc"))
        self.filter_combo = QComboBox()
        for label, value in STATUS_FILTERS:
            self.filter_combo.addItem(label, value)
        self.filter_combo.currentIndexChanged.connect(self._reload)
        ctrl_row.addWidget(self.filter_combo)
        ctrl_row.addStretch(1)
        self._extra_count = QLabel("")
        self._extra_count.setObjectName("AppBreadcrumb")
        ctrl_row.addWidget(self._extra_count)
        self.btn_toggle_cov = QPushButton("Ẩn bản kê")
        self.btn_toggle_cov.setObjectName("GhostButton")
        self.btn_toggle_cov.setCheckable(True)
        self.btn_toggle_cov.setChecked(True)
        self.btn_toggle_cov.toggled.connect(self._toggle_coverage)
        ctrl_row.addWidget(self.btn_toggle_cov)
        layout.addLayout(ctrl_row)

        self.table = SimpleTable(HEADERS)
        self.table.set_stretch_column(5)
        self.table.set_column_widths({0: 150, 1: 90, 2: 120, 3: 140,
                                      4: 120, 6: 190, 7: 120})
        self.table.rowActivated.connect(self._open_detail)

        table_panel = Panel("Tin nhắn phục hồi")
        table_panel.layout().setStretch(1, 1)  # body chiếm hết panel, bảng không bị bóp
        table_panel.body_layout.addWidget(self.table, 1)
        table_panel.setMinimumHeight(300)

        cov_panel = Panel("Bản kê phục hồi")
        cov_panel.layout().setStretch(1, 1)
        self.coverage_view = QPlainTextEdit()
        self.coverage_view.setReadOnly(True)
        self.coverage_view.setPlaceholderText(
            "Bản kê cho biết đã quét gì và giới hạn ở đâu. "
            "Bôi đen để chọn, Ctrl+C hoặc nút Sao chép để lấy toàn bộ.")
        self.coverage_view.setMinimumHeight(150)
        cov_panel.body_layout.addWidget(self.coverage_view, 1)
        copy_row = QHBoxLayout()
        copy_row.addStretch(1)
        self.btn_copy_cov = QPushButton("Sao chép bản kê")
        self.btn_copy_cov.setObjectName("GhostButton")
        self.btn_copy_cov.clicked.connect(self._copy_coverage)
        copy_row.addWidget(self.btn_copy_cov)
        cov_panel.body_layout.addLayout(copy_row)

        notes_panel = Panel("Ghi chú kỹ thuật")
        self.notes = QPlainTextEdit()
        self.notes.setReadOnly(True)
        self.notes.setMaximumHeight(150)
        notes_panel.body_layout.addWidget(self.notes)

        self.side_panel = QWidget()
        side_layout = QVBoxLayout(self.side_panel)
        side_layout.setContentsMargins(0, 0, 0, 0)
        side_layout.setSpacing(12)
        side_layout.addWidget(cov_panel, 1)
        side_layout.addWidget(notes_panel)
        self.side_panel.setMinimumWidth(300)

        splitter = QSplitter(Qt.Horizontal)
        splitter.addWidget(table_panel)
        splitter.addWidget(self.side_panel)
        splitter.setStretchFactor(0, 4)
        splitter.setStretchFactor(1, 1)
        splitter.setChildrenCollapsible(False)
        splitter.setSizes([900, 340])
        layout.addWidget(splitter, 1)

    # ------------------------------------------------------------------ API
    def set_case(self, path: Path) -> None:
        self._case = Path(path)
        self.case_lbl.setText(self._case.name)
        self._reload()

    def current_case(self) -> Path | None:
        return self._case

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

    def _toggle_coverage(self, shown: bool) -> None:
        self.side_panel.setVisible(bool(shown))
        self.btn_toggle_cov.setText("Ẩn bản kê" if shown else "Hiện bản kê")

    def _copy_coverage(self) -> None:
        text = self.coverage_view.toPlainText()
        QGuiApplication.clipboard().setText(text)
        self.btn_copy_cov.setText("Đã sao chép")
        QTimer.singleShot(1200, lambda: self.btn_copy_cov.setText("Sao chép bản kê"))

    def _clear_view(self, message: str) -> None:
        for card in (self.card_total, self.card_deleted,
                     self.card_sent, self.card_attr):
            card.set_value("0")
        self._rows = []
        self.table.set_rows([])
        self._extra_count.setText("0 bản ghi")
        self.coverage_view.setPlainText(message)
        self.notes.clear()

    def _reload(self) -> None:
        if self._case is None or not self._case.exists():
            self.banner.setText("Hãy chọn một case DB đã phân tích trước.")
            self.banner.setVisible(True)
            self._clear_view("Chưa chọn case DB.")
            return
        status = self.filter_combo.currentData()
        try:
            meta = self._ctx.case_repo.meta(self._case)
            page = self._ctx.case_repo.messages_page(
                self._case, 0, 3000, self._search, status, self._ctx.tz_hours)
        except Exception as exc:  # noqa: BLE001
            self.banner.setText(f"Không đọc được case: {exc}")
            self.banner.setVisible(True)
            self._clear_view("Không đọc được dữ liệu phục hồi.")
            return
        self.banner.setVisible(False)
        self.card_total.set_value(_fmt_int(meta.get("recovered_total", 0)))
        self.card_deleted.set_value(_fmt_int(meta.get("recovered_deleted", 0)))
        self.card_sent.set_value(_fmt_int(meta.get("recovered_sent", 0)))
        self.card_attr.set_value(_fmt_int(meta.get("recovered_attr", 0)))
        raw_cov = meta.get("recovery")
        if raw_cov:
            self.coverage_view.setPlainText(
                "\n".join(RecoveryCoverage.from_meta(raw_cov).ui_lines()))
        else:
            self.coverage_view.setPlainText(
                "Case được tạo bởi phiên bản cũ: chưa có bản kê phục hồi. "
                "Hãy phân tích lại để có số liệu phạm vi quét và giới hạn.")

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
