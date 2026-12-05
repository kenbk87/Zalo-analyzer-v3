"""Bảng dữ liệu của trang vụ việc: sắp xếp theo cột, kéo giãn, menu ngữ cảnh."""
from __future__ import annotations

from PySide6.QtCore import QEvent, Qt, Signal
from PySide6.QtGui import QFont
from PySide6.QtWidgets import (QAbstractItemView, QComboBox, QHeaderView,
                               QHBoxLayout, QLabel, QPushButton, QTableWidget,
                               QTableWidgetItem, QVBoxLayout, QWidget)

from ...components.inputs import SearchInput
from ...components.table import sort_key
from ...theme.icons import make_icon
from .cells import fmt_int
from .columns import STATUS_CHOICES, Column


class SortItem(QTableWidgetItem):
    """Ô bảng có khoá sắp xếp riêng (số so với số, chữ so với chữ)."""

    __slots__ = ("sort_value",)

    def __init__(self, text: str, key) -> None:
        super().__init__(text)
        self.sort_value = sort_key(key)

    def __lt__(self, other) -> bool:  # noqa: D105 - Qt dùng để sort
        if isinstance(other, SortItem):
            return self.sort_value < other.sort_value
        return super().__lt__(other)


class DatasetTab(QWidget):
    """Một tab dữ liệu: ô tìm kiếm, bộ lọc, bảng và nút tải thêm.

    Bảng cho phép kéo giãn mọi cột, bấm tiêu đề để sắp xếp, và tự nới rộng cột
    "Nội dung" cho tới khi người dùng tự đặt độ rộng cho nó.
    """

    MIN_CONTENT_WIDTH = 260

    def __init__(self, columns: list[Column], *, with_status: bool = False,
                 parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setObjectName("PageRoot")
        self.rows: list[tuple] = []
        self.total = 0
        self._columns = list(columns)
        self._raw: list[tuple] = []
        self._sort_col = -1
        self._sort_desc = False
        self._content_manual = False
        self._fitting = False
        self._content_col = next((i for i, c in enumerate(self._columns) if c.content), -1)

        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 12, 0, 0)
        layout.setSpacing(8)

        bar = QHBoxLayout()
        bar.setSpacing(8)
        self.search = SearchInput("Tìm trong bảng này…")
        self.search.setMinimumWidth(260)
        bar.addWidget(self.search, 1)
        self.status = QComboBox()
        for label, value in STATUS_CHOICES:
            self.status.addItem(label, value)
        self.status.setVisible(with_status)
        bar.addWidget(self.status)
        self.count_lbl = QLabel("0")
        self.count_lbl.setObjectName("AppBreadcrumb")
        bar.addWidget(self.count_lbl)
        self.btn_more = QPushButton("Tải thêm")
        self.btn_more.setToolTip("Nạp thêm bản ghi từ case DB")
        self.btn_more.clicked.connect(self.loadMoreRequested.emit)
        bar.addWidget(self.btn_more)
        self.btn_export = QPushButton("Xuất…")
        self.btn_export.setIcon(make_icon("download"))
        self.btn_export.setToolTip(
            "Xuất Word / Excel / CSV — cần đăng nhập.\n"
            "Chưa đăng nhập vẫn xem và tra cứu bình thường.")
        self.btn_export.clicked.connect(self.exportRequested.emit)
        bar.addWidget(self.btn_export)

        # Logo ổ khoá nhỏ: người dùng biết ngay vì sao cần đăng nhập.
        self.lock_hint = QLabel("🔒 Cần đăng nhập")
        self.lock_hint.setObjectName("LockHint")
        self.lock_hint.setToolTip("Đăng nhập để xuất dữ liệu ra Word / Excel / CSV")
        bar.addWidget(self.lock_hint)
        layout.addLayout(bar)

        self.table = QTableWidget(0, len(self._columns))
        self.table.setHorizontalHeaderLabels([c.title for c in self._columns])
        self.table.setAlternatingRowColors(True)
        self.table.setShowGrid(False)
        self.table.setWordWrap(False)
        self.table.setTextElideMode(Qt.ElideRight)
        self.table.setSelectionBehavior(QAbstractItemView.SelectRows)
        self.table.setSelectionMode(QAbstractItemView.SingleSelection)
        self.table.setEditTriggers(QAbstractItemView.NoEditTriggers)
        self.table.setHorizontalScrollMode(QAbstractItemView.ScrollPerPixel)
        self.table.setVerticalScrollMode(QAbstractItemView.ScrollPerPixel)
        self.table.verticalHeader().setVisible(False)
        self.table.verticalHeader().setDefaultSectionSize(30)
        self.table.setSortingEnabled(False)

        head = self.table.horizontalHeader()
        head.setSectionResizeMode(QHeaderView.Interactive)
        head.setStretchLastSection(False)
        head.setMinimumSectionSize(48)
        head.setFixedHeight(36)
        head.setHighlightSections(False)
        head.setDefaultAlignment(Qt.AlignLeft | Qt.AlignVCenter)
        head.setSortIndicatorShown(False)
        head.setToolTip("Bấm tiêu đề để sắp xếp · kéo vạch phân cách để đổi độ rộng")
        for col, spec in enumerate(self._columns):
            head.resizeSection(col, spec.width)
            if spec.content:
                head.resizeSection(col, max(spec.width, self.MIN_CONTENT_WIDTH))
        head.sectionClicked.connect(self._on_header_clicked)
        head.sectionResized.connect(self._on_section_resized)
        head.setContextMenuPolicy(Qt.CustomContextMenu)
        head.customContextMenuRequested.connect(self._header_menu)

        self.table.doubleClicked.connect(self._on_double_click)
        self.table.setContextMenuPolicy(Qt.CustomContextMenu)
        self.table.customContextMenuRequested.connect(self._context_menu)
        # viewport đổi bề rộng (hiện/ẩn thanh cuộn dọc) thì canh lại cột nội dung
        self.table.viewport().installEventFilter(self)
        self.table.setMinimumHeight(160)
        layout.addWidget(self.table, 1)

    loadMoreRequested = Signal()
    exportRequested = Signal()
    rowActivated = Signal(int)

    # ------------------------------------------------------------- helpers
    def set_busy(self, busy: bool) -> None:
        self.btn_more.setEnabled(not busy)
        self.btn_more.setText("Đang tải…" if busy else "Tải thêm")

    def reset(self) -> None:
        self.table.setRowCount(0)
        self.rows.clear()
        self._raw.clear()
        self.total = 0
        self.update_count()

    def update_count(self) -> None:
        shown = len(self.rows)
        if self.total:
            self.count_lbl.setText(f"{fmt_int(shown)} / {fmt_int(self.total)}")
        else:
            self.count_lbl.setText(fmt_int(shown))
        self.btn_more.setEnabled(shown < self.total)

    def append_rows(self, rows: list[tuple], formatter) -> None:
        """Thêm dòng vào bảng; formatter(row) -> list[str | None]."""
        if not rows:
            return
        table = self.table
        start = table.rowCount()
        table.setUpdatesEnabled(False)
        table.setRowCount(start + len(rows))
        try:
            for i, row in enumerate(rows):
                base = start + i
                cells = formatter(row)
                for col, value in enumerate(cells):
                    if col >= len(self._columns):
                        break
                    text = "" if value is None else str(value)
                    item = SortItem(text, value)
                    if self._columns[col].align == "center":
                        item.setTextAlignment(Qt.AlignCenter)
                    if len(text) > 60:
                        item.setToolTip(text)
                    # giữ vị trí gốc để đồng bộ lại thứ tự sau khi sắp xếp
                    item.setData(Qt.UserRole, len(self._raw))
                    table.setItem(base, col, item)
                self._raw.append(row)
        finally:
            table.setUpdatesEnabled(True)
        if self._sort_col >= 0:
            self._apply_sort()
        else:
            self.rows.extend(rows)
        self.update_count()
        self._fit_content()

    # ------------------------------------------------------------ sắp xếp
    def _on_header_clicked(self, column: int) -> None:
        if column < 0:
            return
        if self._sort_col == column:
            self._sort_desc = not self._sort_desc
        else:
            self._sort_col, self._sort_desc = column, False
        self._apply_sort()

    def _apply_sort(self) -> None:
        if self._sort_col < 0:
            return
        table = self.table
        table.setUpdatesEnabled(False)
        try:
            table.sortItems(self._sort_col,
                            Qt.DescendingOrder if self._sort_desc else Qt.AscendingOrder)
        finally:
            table.setUpdatesEnabled(True)
        self._sync_rows()
        self._paint_sort_headers()

    def _paint_sort_headers(self) -> None:
        """Gắn mũi tên ▲/▼ ngay sau tiêu đề cột đang sắp xếp."""
        for col, spec in enumerate(self._columns):
            item = self.table.horizontalHeaderItem(col)
            if item is None:
                continue
            if col == self._sort_col:
                arrow = "▼" if self._sort_desc else "▲"
                item.setText(f"{spec.title}  {arrow}")
            else:
                item.setText(spec.title)

    def _sync_rows(self) -> None:
        """Đồng bộ self.rows theo đúng thứ tự đang hiển thị trong bảng."""
        ordered: list[tuple] = []
        for r in range(self.table.rowCount()):
            item = self.table.item(r, 0)
            idx = item.data(Qt.UserRole) if item is not None else r
            try:
                idx = int(idx)
            except (TypeError, ValueError):
                idx = r
            if 0 <= idx < len(self._raw):
                ordered.append(self._raw[idx])
        self.rows = ordered

    # --------------------------------------------------------- độ rộng cột
    def eventFilter(self, obj, event) -> bool:
        if obj is self.table.viewport() and event.type() == QEvent.Resize:
            self._fit_content()
        return super().eventFilter(obj, event)

    def resizeEvent(self, event) -> None:
        super().resizeEvent(event)
        self._fit_content()

    def _fit_content(self) -> None:
        """Nới cột nội dung cho lấp hết chỗ trống (khi người dùng chưa tự đặt)."""
        if self._content_col < 0 or self._content_manual:
            return
        head = self.table.horizontalHeader()
        if not head.isVisible() or head.length() <= 0:
            return

        others = sum(head.sectionSize(c)
                     for c in range(self.table.columnCount())
                     if c != self._content_col)
        # trừ 4px để không sinh thanh cuộn ngang vì lệch làm tròn
        avail = self.table.viewport().width() - 4
        target = max(self.MIN_CONTENT_WIDTH, avail - others)
        if head.sectionSize(self._content_col) != target:
            self._fitting = True
            head.resizeSection(self._content_col, target)
            self._fitting = False

    def _on_section_resized(self, column: int, _old: int, new: int) -> None:
        if column == self._content_col and not self._fitting and new > 0:
            self._content_manual = True

    def _reset_widths(self) -> None:
        self._content_manual = False
        head = self.table.horizontalHeader()
        for col, spec in enumerate(self._columns):
            head.resizeSection(col, spec.width)
        self._fit_content()

    def _header_menu(self, pos) -> None:
        from PySide6.QtWidgets import QMenu
        head = self.table.horizontalHeader()
        menu = QMenu(self)
        act_fit = menu.addAction("Vừa nội dung các cột")
        act_reset = menu.addAction("Độ rộng mặc định")
        act_clear = menu.addAction("Bỏ sắp xếp")
        if self._sort_col >= 0:
            act_clear.setEnabled(True)
        chosen = menu.exec(head.mapToGlobal(pos))
        if chosen is act_fit:
            self.table.resizeColumnsToContents()
            self._content_manual = True
        elif chosen is act_reset:
            self._reset_widths()
        elif chosen is act_clear:
            self._sort_col = -1
            self._sort_desc = False
            self._paint_sort_headers()
            self.table.sortItems(0, Qt.AscendingOrder)
            self._sync_rows()

    def _context_menu(self, pos) -> None:
        item = self.table.itemAt(pos)
        if item is None:
            return
        row = item.row()
        from PySide6.QtWidgets import QMenu, QApplication
        menu = QMenu(self)
        act_detail = menu.addAction("Xem chi tiết")
        act_copy = menu.addAction("Sao chép dòng")
        chosen = menu.exec(self.table.viewport().mapToGlobal(pos))
        if chosen is act_detail:
            self.rowActivated.emit(row)
        elif chosen is act_copy:
            cells = []
            for col in range(self.table.columnCount()):
                cell = self.table.item(row, col)
                cells.append(cell.text() if cell else "")
            QApplication.clipboard().setText("\t".join(cells))

    def _on_double_click(self, index) -> None:
        if index.isValid():
            self.rowActivated.emit(index.row())
