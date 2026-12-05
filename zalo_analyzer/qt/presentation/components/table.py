"""Table widgets: SimpleTable (linh hoạt) và CaseTable (chuyên cho case DB).

Bảng cho phép kéo giãn từng cột, sắp xếp bằng cách bấm tiêu đề, và tự nhận diện
khoá sắp xếp số/chuỗi để "1.234" đứng sau "999" thay vì so sánh chữ.
"""
from __future__ import annotations

import re
from collections.abc import Iterable, Sequence

from PySide6.QtCore import QAbstractTableModel, QModelIndex, QSize, Qt, Signal
from PySide6.QtGui import QColor, QPixmap
from PySide6.QtWidgets import (
    QAbstractItemView,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QLineEdit,
    QTableView,
    QVBoxLayout,
    QWidget,
)

from zalo_analyzer.core.recovery.labels import (
    STATUS_ATTR,
    STATUS_DELETED,
    STATUS_EDITED,
    STATUS_SEEN,
    STATUS_SENT,
)

from ..theme.tokens import color

_NUMBER = re.compile(r"^[-+]?\d+$")



def sort_key(value) -> tuple:
    """Khoá sắp xếp: số đứng trước, chữ sau; ô trống luôn xuống cuối."""
    if isinstance(value, (bytes, bytearray)):
        return (3, 0, "")
    text = "" if value is None else str(value).strip()
    if not text:
        return (3, 0, "")
    cleaned = text.replace(".", "").replace(",", "").replace("\u00a0", "")
    if _NUMBER.match(cleaned):
        try:
            return (0, int(cleaned), text)
        except ValueError:
            pass
    stripped = text.rstrip("%")
    cleaned2 = stripped.replace(".", "").replace(",", "")
    if _NUMBER.match(cleaned2):
        try:
            return (1, float(cleaned2), text)
        except ValueError:
            pass
    return (2, 0, text.casefold())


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
        if role == Qt.TextAlignmentRole and orientation == Qt.Horizontal:
            return int(Qt.AlignLeft | Qt.AlignVCenter)
        if role != Qt.DisplayRole:
            return None
        if orientation == Qt.Horizontal:
            return self._headers[section] if section < len(self._headers) else ""
        return str(section + 1)

    def data(self, index, role=Qt.DisplayRole):
        if not index.isValid():
            return None
        try:
            v = self._rows[index.row()][index.column()]
        except IndexError:
            v = ""
        if isinstance(v, (bytes, bytearray)):
            if role == Qt.DecorationRole and v:
                pixmap = QPixmap()
                if pixmap.loadFromData(bytes(v)):
                    return pixmap
            if role in (Qt.DisplayRole, Qt.EditRole, Qt.ToolTipRole):
                return ""
            return None
        if role in (Qt.DisplayRole, Qt.EditRole):
            return "" if v is None else str(v)
        if role == Qt.ToolTipRole:
            text = "" if v is None else str(v)
            return text if len(text) > 40 else None
        if role == Qt.ForegroundRole:
            try:
                status = self._rows[index.row()][2]  # cột 2 thường là status
            except IndexError:
                status = ""
            if status:
                mapping = {
                    STATUS_SENT: "success",
                    STATUS_SEEN: "info",
                    STATUS_DELETED: "danger",
                    STATUS_EDITED: "danger",
                    STATUS_ATTR: "warning",
                    "Phục hồi": "warning",
                }
                key = mapping.get(status)
                if key:
                    return QColor(color(key))
        return None

    def sort(self, column: int, order: Qt.SortOrder = Qt.AscendingOrder) -> None:
        if not self._rows or column < 0:
            return
        self.layoutAboutToBeChanged.emit()
        try:
            self._rows.sort(
                key=lambda r: sort_key(r[column] if column < len(r) else ""),
                reverse=order == Qt.DescendingOrder)
        finally:
            self.layoutChanged.emit()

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
    """Bảng danh sách: lọc nhanh, sắp xếp theo cột, kéo giãn được từng cột."""

    rowSelected = Signal(int)  # người dùng chọn dòng (click hoặc phím)
    rowActivated = Signal(int)  # mở dòng (double-click / Enter)

    def __init__(self, headers: Sequence[str], parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._headers = list(headers)
        self._all_rows: list[tuple] = []
        self._filtered: list[tuple] = []
        self._sort_col = -1
        self._sort_desc = False
        self._stretch_col = -1
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(6)

        bar = QHBoxLayout()
        self.search_input = QLineEdit()
        self.search_input.setPlaceholderText("Lọc nhanh…")
        self.search_input.setClearButtonEnabled(True)
        self.search_input.textChanged.connect(self._apply_filter)
        self.count_lbl = QLabel("0")
        self.count_lbl.setObjectName("CardCaption")
        bar.addWidget(self.search_input)
        bar.addWidget(self.count_lbl)
        layout.addLayout(bar)

        self.table = QTableView()
        self.model = _TupleModel(self._headers)
        self.table.setModel(self.model)
        self.table.setSelectionBehavior(QAbstractItemView.SelectRows)
        self.table.setSelectionMode(QAbstractItemView.SingleSelection)
        self.table.setAlternatingRowColors(True)
        self.table.setShowGrid(False)
        self.table.setWordWrap(False)
        self.table.setTextElideMode(Qt.ElideRight)
        self.table.setHorizontalScrollMode(QAbstractItemView.ScrollPerPixel)
        self.table.setVerticalScrollMode(QAbstractItemView.ScrollPerPixel)
        self.table.verticalHeader().setVisible(False)
        self.table.verticalHeader().setDefaultSectionSize(30)
        self.table.setIconSize(QSize(36, 36))
        header = self.table.horizontalHeader()
        header.setStretchLastSection(True)
        header.setSectionResizeMode(QHeaderView.Interactive)
        header.setDefaultSectionSize(140)
        header.setSortIndicatorShown(True)
        header.setMinimumSectionSize(56)
        header.setHighlightSections(False)
        header.setToolTip("Bấm để sắp xếp · kéo vạch phân cách để đổi độ rộng")
        header.sectionClicked.connect(self._on_header_clicked)
        self.table.doubleClicked.connect(self._on_double_click)
        self.table.clicked.connect(self._on_clicked)
        layout.addWidget(self.table)

    # ------------------------------------------------------------------ api
    def set_stretch_column(self, index: int) -> None:
        """Cột đã chọn co giãn theo bề rộng, các cột khác giữ nguyên."""
        header = self.table.horizontalHeader()
        header.setStretchLastSection(False)
        header.setSectionResizeMode(index, QHeaderView.Stretch)
        self._stretch_col = index

    def set_headers(self, headers: Sequence[str]) -> None:
        self._headers = list(headers)
        self.model.set_headers(self._headers)

    def set_rows(self, rows: Sequence[tuple]) -> None:
        self._all_rows = list(rows)
        self._apply_filter(self.search_input.text())

    def set_column_widths(self, widths: dict[int, int]) -> None:
        """Bề rộng gợi ý cho từng cột; người dùng vẫn kéo lại được."""
        header = self.table.horizontalHeader()
        for col, width in widths.items():
            if 0 <= col < len(self._headers) and col != self._stretch_col:
                header.resizeSection(col, width)

    def sort_by(self, column: int, descending: bool = False) -> None:
        self._sort_col = column
        self._sort_desc = bool(descending)
        self._refresh()

    def row_count(self) -> int:
        return len(self._filtered)

    # ------------------------------------------------------------- internal
    def _on_header_clicked(self, column: int) -> None:
        if column < 0:
            return
        if self._sort_col == column:
            self._sort_desc = not self._sort_desc
        else:
            self._sort_col, self._sort_desc = column, False
        self._refresh()

    def _apply_filter(self, text) -> None:
        needle = (text or "").strip().lower()
        if not needle:
            self._filtered = list(self._all_rows)
        else:
            self._filtered = [r for r in self._all_rows
                              if any(needle in str(c).lower() for c in r)]
        self._refresh()

    def _refresh(self) -> None:
        rows = list(self._filtered)
        if self._sort_col >= 0:
            rows.sort(
                key=lambda r: sort_key(r[self._sort_col]
                                      if self._sort_col < len(r) else ""),
                reverse=self._sort_desc)
        self._filtered = rows
        header = self.table.horizontalHeader()
        if self._sort_col >= 0:
            header.setSortIndicator(
                self._sort_col,
                Qt.DescendingOrder if self._sort_desc else Qt.AscendingOrder)
            header.setSortIndicatorShown(True)
        else:
            header.setSortIndicatorShown(False)
        self.model.replace(rows)
        shown, total = len(rows), len(self._all_rows)
        if (self.search_input.text() or "").strip():
            self.count_lbl.setText(f"{shown:,} / {total:,}")
        else:
            self.count_lbl.setText(f"{total:,}")

    def _on_clicked(self, index) -> None:
        if index.isValid():
            self.rowSelected.emit(index.row())

    def _on_double_click(self, index) -> None:
        if index.isValid():
            self.rowSelected.emit(index.row())
            self.rowActivated.emit(index.row())

    def current_row_index(self) -> int:
        idx = self.table.currentIndex()
        return idx.row() if idx.isValid() else -1

    def get_row(self, row: int) -> tuple | None:
        if 0 <= row < len(self._filtered):
            return self._filtered[row]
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
