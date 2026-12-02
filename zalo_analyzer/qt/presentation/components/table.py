"""Table widgets: SimpleTable (linh hoạt) và CaseTable (chuyên cho case DB)."""
from __future__ import annotations

from typing import Iterable, Sequence

from PySide6.QtCore import (QAbstractTableModel, QModelIndex, QSize, Qt,
                            Signal)
from PySide6.QtGui import QColor
from PySide6.QtWidgets import (QAbstractItemView, QHBoxLayout, QHeaderView,
                                QLabel, QLineEdit, QPushButton, QTableWidget,
                                QTableWidgetItem, QVBoxLayout, QWidget)

from ..theme.tokens import COLOR, FONT_FAMILY, FONT_SIZE, current_theme


def _c(key: str) -> str:
    return COLOR[current_theme()][key]


# --------------------------------------------------------------------------- #
# Model đơn giản: chỉ hiển thị dữ liệu tuple; header truyền vào.
# --------------------------------------------------------------------------- #
class _TupleModel(QAbstractTableModel):
    def __init__(self, headers: Sequence[str], rows: Sequence[tuple] = ()):
        super().__init__()
        self._headers = list(headers)
        self._rows = list(rows)

    def rowCount(self, parent=QModelIndex()) -> int:
        return 0 if parent.isValid() else len(self._rows)

    def columnCount(self, parent=QModelIndex()) -> int:
        return 0 if parent.isValid() else len(self._headers)

    def headerData(self, section, orientation, role=Qt.DisplayRole):
        if role != Qt.DisplayRole:
            return None
        if orientation == Qt.Horizontal:
            return self._headers[section] if section < len(self._headers) else ""
        return str(section + 1)

    def data(self, index, role=Qt.DisplayRole):
        if not index.isValid():
            return None
        if role in (Qt.DisplayRole, Qt.EditRole, Qt.ToolTipRole):
            try:
                v = self._rows[index.row()][index.column()]
            except IndexError:
                return ""
            return "" if v is None else str(v)
        if role == Qt.ForegroundRole:
            # tô màu nhẹ cho cột trạng thái (nếu có)
            try:
                status = self._rows[index.row()][2]  # cột 2 thường là status
            except IndexError:
                status = ""
            if status:
                mapping = {
                    "Đã gửi":  "success",
                    "Đã xem":  "info",
                    "Đã xóa":  "danger",
                    "Đã thu hồi": "danger",
                    "Đổi thuộc tính": "warning",
                    "Phục hồi": "warning",
                }
                key = mapping.get(status)
                if key:
                    return QColor(_c(key))
        return None

    def replace(self, rows: Iterable[tuple]) -> None:
        self.beginResetModel()
        self._rows = list(rows)
        self.endResetModel()

    def set_headers(self, headers: Sequence[str]) -> None:
        self.beginResetModel()
        self._headers = list(headers)
        self.endResetModel()


# --------------------------------------------------------------------------- #
# SimpleTable: QTableView + filter ô tìm kiếm phía trên.
# --------------------------------------------------------------------------- #
class SimpleTable(QWidget):
    """Bảng đơn giản, có ô tìm kiếm và phân trang lazy (toàn bộ data làm một mảng)."""

    rowActivated = Signal(int)  # row index trong bảng hiện tại

    def __init__(self, headers: Sequence[str], parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._headers = list(headers)
        self._all_rows: list[tuple] = []
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(6)

        bar = QHBoxLayout()
        self.search_input = QLineEdit()
        self.search_input.setPlaceholderText("Lọc nhanh…")
        self.search_input.setClearButtonEnabled(True)
        self.search_input.textChanged.connect(self._apply_filter)
        self.count_lbl = QLabel("0")
        self.count_lbl.setStyleSheet(f"color: {_c('text_muted')};")
        bar.addWidget(self.search_input)
        bar.addWidget(self.count_lbl)
        layout.addLayout(bar)

        from PySide6.QtWidgets import QTableView
        self.table = QTableView()
        self.model = _TupleModel(self._headers)
        self.table.setModel(self.model)
        self.table.setSelectionBehavior(QAbstractItemView.SelectRows)
        self.table.setSelectionMode(QAbstractItemView.SingleSelection)
        self.table.setAlternatingRowColors(True)
        self.table.setShowGrid(False)
        self.table.verticalHeader().setVisible(False)
        self.table.horizontalHeader().setStretchLastSection(True)
        self.table.horizontalHeader().setSectionResizeMode(QHeaderView.Interactive)
        self.table.doubleClicked.connect(self._on_double_click)
        layout.addWidget(self.table)

    def set_stretch_column(self, index: int) -> None:
        """Cột đã chọn co giãn theo bề rộng, các cột khác giữ nguyên."""
        header = self.table.horizontalHeader()
        header.setStretchLastSection(False)
        header.setSectionResizeMode(index, QHeaderView.Stretch)

    def set_headers(self, headers: Sequence[str]) -> None:
        self._headers = list(headers)
        self.model.set_headers(self._headers)

    def set_rows(self, rows: Sequence[tuple]) -> None:
        self._all_rows = list(rows)
        self._apply_filter(self.search_input.text())

    def _apply_filter(self, text: str) -> None:
        needle = (text or "").strip().lower()
        if not needle:
            self.model.replace(self._all_rows)
            self.count_lbl.setText(f"{len(self._all_rows):,}")
            return
        rows = [r for r in self._all_rows
                if any(needle in str(c).lower() for c in r)]
        self.model.replace(rows)
        self.count_lbl.setText(f"{len(rows):,} / {len(self._all_rows):,}")

    def _on_double_click(self, index) -> None:
        if index.isValid():
            self.rowActivated.emit(index.row())

    def current_row_index(self) -> int:
        idx = self.table.currentIndex()
        return idx.row() if idx.isValid() else -1

    def get_row(self, row: int) -> tuple | None:
        if 0 <= row < len(self._all_rows):
            return self._all_rows[row]
        return None


# --------------------------------------------------------------------------- #
# CaseTable: bảng chuyên cho Case DB, có header và nhãn "Tổng".
# --------------------------------------------------------------------------- #
class CaseTable(SimpleTable):
    def __init__(self, headers: Sequence[str],
                 title: str = "Hồ sơ",
                 parent: QWidget | None = None) -> None:
        super().__init__(headers, parent)
        self._title = title

    def set_total(self, total: int) -> None:
        text = self.search_input.text()
        self._apply_filter(text)
        self.count_lbl.setToolTip(f"Tổng: {total:,}")
