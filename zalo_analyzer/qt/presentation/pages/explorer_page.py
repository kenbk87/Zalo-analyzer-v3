"""ExplorerPage: duyệt tin nhắn / danh bạ / cuộc gọi của một vụ việc.

Đây là màn hình làm việc chính: dữ liệu đọc trực tiếp từ case DB qua
CaseRepository (phân trang phía SQLite), nên mở được vụ việc hàng triệu tin
nhắn mà không nạp cả bảng vào RAM. Xuất dữ liệu dùng đúng export_job của
engine cũ (audit + tệp đính kèm).
"""
from __future__ import annotations

from pathlib import Path
from typing import TYPE_CHECKING

from PySide6.QtCore import QEvent, Qt, Signal
from PySide6.QtGui import QFont
from PySide6.QtWidgets import (QAbstractItemView, QComboBox, QFileDialog,
                               QHBoxLayout, QHeaderView, QLabel, QPushButton,
                               QTableWidget, QTableWidgetItem, QTabWidget,
                               QVBoxLayout, QWidget)

from ..components.cards import InfoBanner, Panel
from ..components.inputs import SearchInput
from ..components.table import sort_key
from ..dialogs.detail_dialog import RecordDetailDialog
from ..dialogs.export_dialog import ExportDialog
from ...domain.entities import ExportRequest
from ..qt_job_listener import QtJobListener
from ..theme.icons import make_icon
from ..theme.tokens import COLOR, current_theme

if TYPE_CHECKING:
    from ..app_context import AppContext

PAGE_SIZE = 400


STATUS_CHOICES = [
    ("Tất cả bản ghi", None),
    ("Đã xóa", "Đã xóa"),
    ("Đã sửa", "Đã sửa"),
    ("Đã thu hồi", "Đã thu hồi"),
    ("Đã gửi", "Đã gửi"),
    ("Đã xem", "Đã xem"),
    ("Đổi thuộc tính", "Đổi thuộc tính"),
    ("Chỉ bản phục hồi", "*"),
]


def _c(key: str) -> str:
    return COLOR[current_theme()][key]


def _fmt_int(n: int) -> str:
    return f"{n:,}".replace(",", ".")


class _Col:
    """Một cột của bảng dữ liệu: tiêu đề, độ rộng gợi ý, kiểu canh lề."""

    __slots__ = ("title", "width", "align", "content")

    def __init__(self, title: str, width: int, align: str = "left",
                 *, content: bool = False) -> None:
        self.title = title
        self.width = width
        self.align = align
        self.content = content


MESSAGE_COLUMNS = [
    _Col("STT", 52, "center"),
    _Col("Thời gian", 144),
    _Col("Hướng", 74, "center"),
    _Col("Trạng thái", 98, "center"),
    _Col("Người gửi", 120),
    _Col("Người nhận", 120),
    _Col("Nội dung", 340, content=True),
    _Col("Đính kèm", 78, "center"),
    _Col("Hội thoại", 124),
]

CONTACT_COLUMNS = [
    _Col("STT", 54, "center"),
    _Col("Tên", 240, content=True),
    _Col("Zalo ID", 150),
    _Col("Điện thoại", 130),
    _Col("Tin nhắn", 96, "center"),
    _Col("Đã gửi", 88, "center"),
    _Col("Lần cuối", 150),
]

CALL_COLUMNS = [
    _Col("Thời gian", 146),
    _Col("Hướng", 78, "center"),
    _Col("Tên", 220, content=True),
    _Col("Zalo ID", 150),
    _Col("Loại", 116),
    _Col("Thời lượng", 100, "center"),
    _Col("Kết quả", 116, "center"),
    _Col("Nguồn", 130),
]

MESSAGE_HEADERS = [c.title for c in MESSAGE_COLUMNS]
CONTACT_HEADERS = [c.title for c in CONTACT_COLUMNS]
CALL_HEADERS = [c.title for c in CALL_COLUMNS]


class _SortItem(QTableWidgetItem):
    """Ô bảng có khoá sắp xếp riêng (số so với số, chữ so với chữ)."""

    __slots__ = ("sort_value",)

    def __init__(self, text: str, key) -> None:
        super().__init__(text)
        self.sort_value = sort_key(key)

    def __lt__(self, other) -> bool:  # noqa: D105 - Qt dùng để sort
        if isinstance(other, _SortItem):
            return self.sort_value < other.sort_value
        return super().__lt__(other)


class _DatasetTab(QWidget):
    """Một tab dữ liệu: ô tìm kiếm, bộ lọc, bảng và nút tải thêm.

    Bảng cho phép kéo giãn mọi cột, bấm tiêu đề để sắp xếp, và tự nới rộng cột
    "Nội dung" cho tới khi người dùng tự đặt độ rộng cho nó.
    """

    MIN_CONTENT_WIDTH = 260

    def __init__(self, columns: list[_Col], *, with_status: bool = False,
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
            self.count_lbl.setText(f"{_fmt_int(shown)} / {_fmt_int(self.total)}")
        else:
            self.count_lbl.setText(_fmt_int(shown))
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
                    item = _SortItem(text, value)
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



class ExplorerPage(QWidget):
    """Trang duyệt dữ liệu vụ việc (tin nhắn / danh bạ / cuộc gọi)."""

    notify = Signal(str, str)          # (thông điệp, loại: info/success/danger)
    case_opened = Signal(str)          # đường dẫn case đang mở

    # MainWindow gán hàm này: trả True nếu đã đăng nhập (hoặc vừa đăng nhập).
    require_auth = None

    def __init__(self, ctx, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setObjectName("PageRoot")
        self._ctx = ctx
        self._case: Path | None = None
        self._meta: dict = {}
        self._busy = False
        self._listener = QtJobListener(self)
        self._listener.event.connect(self._on_job_event)

        layout = QVBoxLayout(self)
        layout.setContentsMargins(24, 20, 24, 20)
        layout.setSpacing(14)

        title = QLabel("Dữ liệu vụ việc")
        title.setObjectName("PageTitle")
        layout.addWidget(title)
        sub = QLabel("Đọc trực tiếp từ case DB: tin nhắn, danh bạ và lịch sử cuộc gọi, "
                     "kể cả bản ghi phục hồi từ WAL / journal.")
        sub.setObjectName("PageSubtitle")
        sub.setWordWrap(True)
        layout.addWidget(sub)

        pick = QHBoxLayout()
        pick.setSpacing(8)
        lbl = QLabel("Hồ sơ")
        self.case_box = QComboBox()
        self.case_box.setMinimumWidth(360)
        self.case_box.currentIndexChanged.connect(self._on_case_changed)
        self.btn_refresh = QPushButton("Làm mới")
        self.btn_refresh.setIcon(make_icon("refresh"))
        self.btn_refresh.clicked.connect(self.refresh_cases)
        self.btn_open = QPushButton("Mở case…")
        self.btn_open.clicked.connect(self._browse_case)
        pick.addWidget(lbl)
        pick.addWidget(self.case_box, 1)
        pick.addWidget(self.btn_refresh)
        pick.addWidget(self.btn_open)
        layout.addLayout(pick)

        self.summary = QLabel("Chưa mở hồ sơ nào.")
        self.summary.setObjectName("AppBreadcrumb")
        self.summary.setWordWrap(True)
        layout.addWidget(self.summary)

        self.banner = InfoBanner()
        self.banner.setVisible(False)
        layout.addWidget(self.banner)

        self.tabs = QTabWidget()
        self.tab_messages = _DatasetTab(MESSAGE_COLUMNS, with_status=True)
        self.tab_contacts = _DatasetTab(CONTACT_COLUMNS)
        self.tab_calls = _DatasetTab(CALL_COLUMNS)
        self.tabs.addTab(self.tab_messages, "Tin nhắn")
        self.tabs.addTab(self.tab_contacts, "Danh bạ")
        self.tabs.addTab(self.tab_calls, "Cuộc gọi")
        layout.addWidget(self.tabs, 1)

        for tab in (self.tab_messages, self.tab_contacts, self.tab_calls):
            tab.loadMoreRequested.connect(lambda: self._load(append=True))
            tab.exportRequested.connect(self._export_current)
        self.tab_messages.rowActivated.connect(self._show_message)
        self.tab_contacts.rowActivated.connect(self._show_contact)
        self.tab_calls.rowActivated.connect(self._show_call)
        self.tab_messages.search.textChangedDebounced.connect(lambda _t: self._reload())
        self.tab_contacts.search.textChangedDebounced.connect(lambda _t: self._reload())
        self.tab_calls.search.textChangedDebounced.connect(lambda _t: self._reload())
        self.tab_messages.status.currentIndexChanged.connect(lambda _i: self._reload())
        self.tabs.currentChanged.connect(lambda _i: self._load(append=False))

        self.refresh_cases()

    # ------------------------------------------------------------------ API
    def current_case(self) -> Path | None:
        return self._case

    def open_case(self, path: str | Path) -> None:
        """Mở một case từ trang khác (dashboard, danh sách hồ sơ)."""
        p = Path(path)
        idx = self.case_box.findData(str(p))
        if idx < 0:
            self.case_box.blockSignals(True)
            self.case_box.addItem(p.stem, str(p))
            idx = self.case_box.count() - 1
            self.case_box.blockSignals(False)
        self.case_box.setCurrentIndex(idx)
        self._activate(p)

    def refresh_cases(self) -> None:
        current = str(self._case) if self._case else ""
        cases = self._ctx.case_repo.list_cases()
        self.case_box.blockSignals(True)
        self.case_box.clear()
        for c in cases:
            platform = c.platform or "?"
            self.case_box.addItem(f"{c.name} · {platform} · {_fmt_int(c.messages)} tin",
                                  str(c.case_path))
        self.case_box.blockSignals(False)
        if not cases:
            self._case = None
            self._meta = {}
            self.summary.setText("Chưa có hồ sơ nào. Hãy phân tích một ảnh bằng chứng trước.")
            self.banner.setVisible(False)
            for tab in (self.tab_messages, self.tab_contacts, self.tab_calls):
                tab.reset()
            return
        idx = self.case_box.findData(current)
        self.case_box.setCurrentIndex(idx if idx >= 0 else 0)
        self._activate(Path(self.case_box.currentData()))

    def apply_search(self, text: str) -> None:
        """Áp dụng tìm kiếm từ ô tìm kiếm toàn cục (Ctrl+K) ngay lập tức."""
        tab = self._current_tab()
        tab.search.blockSignals(True)
        tab.search.setText(text)
        tab.search.blockSignals(False)
        self._reload()

    # -------------------------------------------------------------- internal
    def _current_tab(self) -> _DatasetTab:
        return (self.tab_messages, self.tab_contacts, self.tab_calls)[
            max(0, self.tabs.currentIndex())]

    def _on_case_changed(self, _index: int) -> None:
        data = self.case_box.currentData()
        if data:
            self._activate(Path(data))

    def _activate(self, path: Path) -> None:
        self._case = path
        self.case_opened.emit(str(path))
        try:
            self._meta = self._ctx.case_repo.meta(path)
        except Exception as exc:  # noqa: BLE001
            self._meta = {}
            self.banner.setText(f"Không đọc được case: {exc}")
            self.banner.setVisible(True)
            return
        self._update_summary()
        for tab in (self.tab_messages, self.tab_contacts, self.tab_calls):
            tab.reset()
        self._load(append=False)

    def _update_summary(self) -> None:
        meta = self._meta
        sha = (meta.get("sha256") or "")[:24]
        platform = meta.get("platform") or "?"
        recovered = _fmt_int(meta.get("recovered_total", 0))
        deleted = _fmt_int(meta.get("recovered_deleted", 0))
        edited = _fmt_int(meta.get("recovered_edited", 0))
        parts = [
            "Nền tảng: " + platform,
            "Tin nhắn: " + _fmt_int(meta.get("message_count", 0)),
            "Phục hồi: " + recovered,
            "Liên hệ: " + _fmt_int(meta.get("contacts_total", 0)),
            "Cuộc gọi: " + _fmt_int(meta.get("call_total", 0)),
            "SHA-256: " + (sha + "…" if sha else "(không có)"),
        ]
        self.summary.setText("   ·   ".join(parts))
        source = meta.get("source_dir") or "—"
        self.banner.setText(
            f"Nguồn: {source}. Bản ghi phục hồi gồm {deleted} đã xóa, "
            f"{edited} đã sửa — lọc ở cột Trạng thái.")
        self.banner.setVisible(True)

    def _reload(self) -> None:
        self._load(append=False)

    def _load(self, *, append: bool) -> None:
        if self._case is None or self._busy:
            return
        tab = self._current_tab()
        kind = ("messages", "contacts", "calls")[max(0, self.tabs.currentIndex())]
        offset = len(tab.rows) if append else 0
        text = tab.search.text().strip()
        status = tab.status.currentData() if kind == "messages" else None
        tz = self._ctx.tz_hours
        self._busy = True
        tab.set_busy(True)
        try:
            repo = self._ctx.case_repo
            if kind == "messages":
                result = repo.messages_page(self._case, offset, PAGE_SIZE, text, status, tz)
            elif kind == "contacts":
                result = repo.contacts_page(self._case, offset, PAGE_SIZE, text, tz)
            else:
                result = repo.calls_page(self._case, offset, PAGE_SIZE, text, tz)
        except Exception as exc:  # noqa: BLE001
            self.notify.emit(f"Lỗi đọc dữ liệu: {exc}", "danger")
            self._busy = False
            tab.set_busy(False)
            return
        finally:
            tab.set_busy(False)
            self._busy = False

        if not append:
            tab.reset()
        tab.total = result.total
        if kind == "messages":
            tab.append_rows(result.rows, _message_cells)
        elif kind == "contacts":
            tab.append_rows(result.rows, _contact_cells)
        else:
            tab.append_rows(result.rows, _call_cells)
        tab.update_count()
        if not result.rows and not append:
            self.notify.emit("Không có bản ghi phù hợp bộ lọc.", "info")

    # -------------------------------------------------------------- details
    def _show_message(self, row: int) -> None:
        rows = self.tab_messages.rows
        if not (0 <= row < len(rows)):
            return
        (_rid, time, direction, status, sender, receiver, content,
         attachment, note, conv, sender_id, origin) = rows[row]
        fields = [
            ("Thời gian", time), ("Hướng", direction), ("Trạng thái", status or "Còn trong DB"),
            ("Người gửi", f"{sender} ({sender_id})" if sender_id else sender),
            ("Người nhận", receiver), ("Hội thoại", conv),
            ("Đính kèm", attachment), ("Vị trí phục hồi", origin), ("Ghi chú", note),
        ]
        RecordDetailDialog("Chi tiết tin nhắn", fields, content, self).exec()

    def _show_contact(self, row: int) -> None:
        rows = self.tab_contacts.rows
        if not (0 <= row < len(rows)):
            return
        uid, name, phone, messages, sent, last, source = rows[row]
        fields = [("Zalo ID", uid), ("Tên", name), ("Điện thoại", phone),
                  ("Tin nhắn 1-1", _fmt_int(int(messages))),
                  ("Đã gửi", _fmt_int(int(sent))), ("Lần cuối", last),
                  ("Nguồn", source)]
        dlg = RecordDetailDialog(f"Liên hệ: {name or uid}", fields, "", self)
        if dlg.exec():
            name = (name or "").strip()
            if name:
                self.tabs.setCurrentIndex(0)
                self.tab_messages.search.setText(name)

    def _show_call(self, row: int) -> None:
        rows = self.tab_calls.rows
        if not (0 <= row < len(rows)):
            return
        ts, direction, peer_name, peer_id, call_type, duration, outcome, source = rows[row]
        fields = [("Thời gian", ts), ("Hướng", direction), ("Tên", peer_name),
                  ("Zalo ID", peer_id), ("Loại", call_type), ("Thời lượng", duration),
                  ("Kết quả", outcome), ("Nguồn", source)]
        RecordDetailDialog("Chi tiết cuộc gọi", fields, "", self).exec()

    # --------------------------------------------------------------- export
    def set_signed_in(self, signed_in: bool) -> None:
        """Hiện/ẩn nhắc đăng nhập cạnh nút Xuất trên cả ba tab."""
        for tab in (self.tab_messages, self.tab_contacts, self.tab_calls):
            tab.lock_hint.setVisible(not signed_in)

    def _export_current(self) -> None:
        if self._case is None:
            self.notify.emit("Chưa mở hồ sơ nào.", "warning")
            return
        if self.require_auth is not None and not self.require_auth():
            return
        kind = ("messages", "contacts", "calls")[max(0, self.tabs.currentIndex())]
        dest = self._ctx.paths.data_dir / "exports" / self._case.stem
        dlg = ExportDialog(kind, dest, self)
        if not dlg.exec():
            return
        audit = list(self._meta.get("audit") or [])
        req = ExportRequest(
            case_path=self._case,
            dest=dlg.dest(),
            fmt=dlg.fmt(),
            dataset=dlg.dataset(),
            tz_hours=self._ctx.tz_hours,
            with_attachments=dlg.with_attachments(),
            log_text="",
            user=self._ctx.auth.email,
        )
        self.banner.setText(f"Đang xuất {dlg.dataset()} ({dlg.fmt()})…")
        self.banner.setVisible(True)
        self._ctx.use_export.execute(req, audit, self._listener)

    def _on_job_event(self, event: str, payload) -> None:
        if event == "log":
            return
        if event == "progress":
            try:
                self.banner.setText(f"Đang xuất dữ liệu… {int(float(payload))}%")
            except (TypeError, ValueError):
                pass
        elif event == "done":
            data = payload if isinstance(payload, dict) else {}
            path = str(data.get("file") or data.get("path") or "")
            created = list(data.get("audit_new") or [])
            if created:
                self._meta.setdefault("audit", [])
                self._meta["audit"].extend(created)
                if self._case is not None:
                    try:  # audit phải nằm trong case DB, không chỉ trong RAM
                        self._ctx.case_repo.append_audit(self._case, created)
                    except Exception:  # noqa: BLE001
                        pass
            self.banner.setText("Đã xuất: " + (path or "xong"))
            name = Path(path).name if path else "xong"
            self.notify.emit("Đã xuất dữ liệu: " + name, "success")
        elif event == "error":
            self.banner.setText("Xuất dữ liệu thất bại — xem chi tiết trong nhật ký.")
            self.notify.emit("Xuất dữ liệu thất bại.", "danger")

    def _browse_case(self) -> None:
        path, _ = QFileDialog.getOpenFileName(
            self, "Mở case DB", str(self._ctx.paths.case_dir),
            "Case (*.zalocase.sqlite);;SQLite (*.sqlite *.db)")
        if path:
            self.open_case(path)


def _message_cells(row: tuple) -> list[str]:
    (rid, time, direction, status, sender, receiver, content,
     attachment, note, conv, _sid, _origin) = row
    return [str(rid), time, direction, status or "—", sender, receiver,
            content.replace("\n", " "), attachment, conv]


def _contact_cells(row: tuple) -> list[str]:
    uid, name, phone, messages, sent, last, _source = row
    return [uid, name, uid, phone, _fmt_int(int(messages)), _fmt_int(int(sent)), last]


def _call_cells(row: tuple) -> list[str]:
    return [str(v) if v is not None else "" for v in row]

