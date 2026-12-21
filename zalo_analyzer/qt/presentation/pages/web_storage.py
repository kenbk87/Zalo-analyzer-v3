"""WebStoragePage: xem kho LevelDB mà Zalo để lại (Local Storage, IndexedDB, kho KV của ứng dụng).

Đây là dữ liệu PHỤ: tin nhắn Zalo nằm trong SQLite, còn LevelDB chỉ chứa token/phiên đăng nhập, cấu hình,
JSON đã cache và các bản ghi KV theo hội thoại (đã xem, hàng đợi gửi lại...). Trang này giúp đối chiếu,
tìm bản ghi đã bị ghi đè và phát hiện token còn sót. Mọi dòng đều hiện tệp nguồn để truy vết.

Chỉ đọc qua CaseRepository, không mở SQLite trực tiếp trong tầng UI.
"""
from __future__ import annotations

from pathlib import Path

from PySide6.QtCore import Qt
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

from ..components.cards import InfoBanner, Panel, StatCard
from ..components.table import SimpleTable
from ..dialogs.detail import RecordDetailDialog

HEADERS = ["Loại kho", "Origin / thư mục", "Khoá", "Giá trị", "Phân loại", "Nguồn"]

KIND_LABELS = {
    "local_storage": "Local Storage",
    "session_storage": "Session Storage",
    "indexeddb": "IndexedDB",
    "app_kv": "KV ứng dụng",
}
CATEGORY_LABELS = {
    "token": "Token/phiên",
    "json": "JSON",
    "url": "URL",
    "text": "Văn bản",
    "empty": "Rỗng",
    "binary": "Nhị phân",
}
FLAG_FILTERS = [
    ("Tất cả bản ghi", ""),
    ("Chỉ token / phiên đăng nhập", "token"),
    ("Chỉ bản ghi đã bị xoá", "deleted"),
]
KIND_FILTERS = [("Tất cả loại kho", "")] + [(label, key) for key, label in KIND_LABELS.items()]


def _fmt_int(value) -> str:
    try:
        return f"{int(value):,}".replace(",", ".")
    except (TypeError, ValueError):
        return str(value)


class WebStoragePage(QWidget):
    """Tra cứu kho LevelDB đã thu được từ ảnh trích xuất Zalo."""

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

        title = QLabel("Lưu trữ web & KV")
        title.setObjectName("PageTitle")
        layout.addWidget(title)
        sub = QLabel("Kho LevelDB mà Zalo để lại: Local Storage/Session Storage của WebView, IndexedDB và các "
                     "kho KV của chính ứng dụng (đã xem, cấu hình hội thoại, hàng đợi gửi lại). Đây là dữ liệu "
                     "phụ để đối chiếu — tin nhắn vẫn nằm trong SQLite.")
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
        self.card_total = StatCard("Tổng số mục", "0")
        self.card_token = StatCard("Token / phiên", "0")
        self.card_json = StatCard("JSON đã cache", "0")
        self.card_deleted = StatCard("Đã bị xoá", "0")
        for card in (self.card_total, self.card_token, self.card_json, self.card_deleted):
            cards.addWidget(card)
        layout.addLayout(cards)

        ctrl_row = QHBoxLayout()
        ctrl_row.setSpacing(8)
        ctrl_row.addWidget(QLabel("Lọc"))
        self.flag_combo = QComboBox()
        for label, value in FLAG_FILTERS:
            self.flag_combo.addItem(label, value)
        self.flag_combo.currentIndexChanged.connect(self._reload)
        ctrl_row.addWidget(self.flag_combo)
        self.kind_combo = QComboBox()
        for label, value in KIND_FILTERS:
            self.kind_combo.addItem(label, value)
        self.kind_combo.currentIndexChanged.connect(self._reload)
        ctrl_row.addWidget(self.kind_combo)
        ctrl_row.addStretch(1)
        self._count_lbl = QLabel("")
        self._count_lbl.setObjectName("AppBreadcrumb")
        ctrl_row.addWidget(self._count_lbl)
        layout.addLayout(ctrl_row)

        self.table = SimpleTable(HEADERS)
        self.table.set_stretch_column(3)
        self.table.set_column_widths({0: 120, 1: 190, 2: 220, 4: 110, 5: 200})
        self.table.rowActivated.connect(self._open_detail)

        table_panel = Panel("Bản ghi trong kho LevelDB")
        table_panel.layout().setStretch(1, 1)
        table_panel.body_layout.addWidget(self.table, 1)
        table_panel.setMinimumHeight(300)

        notes_panel = Panel("Ghi chú kỹ thuật")
        notes_panel.layout().setStretch(1, 1)
        self.notes = QPlainTextEdit()
        self.notes.setReadOnly(True)
        self.notes.setMinimumHeight(240)
        notes_panel.body_layout.addWidget(self.notes, 1)

        splitter = QSplitter(Qt.Horizontal)
        splitter.addWidget(table_panel)
        splitter.addWidget(notes_panel)
        splitter.setStretchFactor(0, 4)
        splitter.setStretchFactor(1, 1)
        splitter.setChildrenCollapsible(False)
        splitter.setSizes([900, 340])
        layout.addWidget(splitter, 1)

        self._reload()      # mở trang là thấy ngay hướng dẫn khi chưa chọn hồ sơ

    # ------------------------------------------------------------------ API
    def set_case(self, path: Path) -> None:
        self._case = Path(path)
        self.case_lbl.setText(self._case.name)
        self._reload()

    def clear_case(self) -> None:
        """Bỏ hồ sơ đang xem (dùng khi đổi/đăng xuất tài khoản)."""
        self._case = None
        self.case_lbl.setText("Chưa chọn hồ sơ")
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

    def _clear_view(self, message: str) -> None:
        for card in (self.card_total, self.card_token, self.card_json, self.card_deleted):
            card.set_value("0")
        self._rows = []
        self.table.set_rows([])
        self._count_lbl.setText("0 bản ghi")
        self.notes.setPlainText(message)

    def _reload(self) -> None:
        if self._case is None or not self._case.exists():
            self.banner.setText("Hãy chọn một case DB đã phân tích để xem kho LevelDB.")
            self.banner.setVisible(True)
            self._clear_view("Chưa chọn case DB.")
            return
        flag = self.flag_combo.currentData() or ""
        kind = self.kind_combo.currentData() or ""
        try:
            meta = self._ctx.case_repo.meta(self._case)
            page = self._ctx.case_repo.web_storage_page(
                self._case, 0, 3000, self._search, kind, flag)
        except Exception as exc:  # noqa: BLE001
            self.banner.setText(f"Không đọc được case: {exc}")
            self.banner.setVisible(True)
            self._clear_view("Không đọc được kho LevelDB.")
            return
        self.banner.setVisible(False)

        summary = meta.get("web_storage") or {}
        counts = (summary.get("counts") or {}) if isinstance(summary, dict) else {}
        total = meta.get("web_storage_total", counts.get("total", 0))
        self.card_total.set_value(_fmt_int(total))
        self.card_token.set_value(_fmt_int(counts.get("token", 0)))
        self.card_json.set_value(_fmt_int(counts.get("json", 0)))
        self.card_deleted.set_value(_fmt_int(counts.get("deleted", 0)))

        self._rows = [tuple(row) for row in page.rows]
        display = []
        for row in self._rows:
            kind_key, origin, key, value, category, _seq, deleted, source = row
            where = origin or _folder_of(source)
            label = KIND_LABELS.get(kind_key, kind_key or "?")
            if deleted:
                label += " (đã xoá)"
            display.append((label, where, _one_line(key), _clip(value),
                             CATEGORY_LABELS.get(category, category or "-"), _file_of(source)))
        self.table.set_rows(display)
        self._count_lbl.setText(f"{_fmt_int(len(display))} / {_fmt_int(page.total)} bản ghi")
        self.notes.setPlainText(self._note_text(meta, summary, counts))

    def _note_text(self, meta: dict, summary: dict, counts: dict) -> str:
        lines: list[str] = []
        if not meta.get("web_storage_total"):
            lines.append("Case này không có bản ghi LevelDB: ảnh trích xuất có thể không kèm thư mục "
                         "app_webview/Local Storage hoặc Documents/KVChat của Zalo. Hãy phân tích lại bằng "
                         "bản sao đầy đủ, có cả tệp CURRENT/MANIFEST của thư mục LevelDB.")
        else:
            lines.append(f"Đã thu {_fmt_int(meta.get('web_storage_total'))} mục từ kho LevelDB của Zalo.")
            if counts.get("token"):
                lines.append(f"{_fmt_int(counts.get('token'))} mục giống token/phiên đăng nhập: coi như "
                             "thông tin xác thực, hạn chế sao chép và không đưa vào báo cáo công khai.")
            if counts.get("deleted"):
                lines.append(f"{_fmt_int(counts.get('deleted'))} mục đã bị xoá nhưng còn trong tệp .log "
                             "(chưa compaction): giá trị có thể là dữ liệu cũ đã bị ghi đè.")
        dirs = summary.get("dirs") if isinstance(summary, dict) else None
        if dirs:
            lines.append("")
            lines.append("Thư mục LevelDB đã đọc:")
            lines.extend(f"• {item}" for item in dirs[:12])
            if len(dirs) > 12:
                lines.append(f"• … và {len(dirs) - 12} thư mục khác")
        kinds = (summary.get("kinds") or {}) if isinstance(summary, dict) else {}
        if kinds:
            lines.append("")
            lines.append("Số mục theo loại kho: " + ", ".join(
                f"{KIND_LABELS.get(key, key)}: {_fmt_int(value)}" for key, value in sorted(kinds.items())))
        for note in ((summary.get("notes") or []) if isinstance(summary, dict) else []):
            lines.append("")
            lines.append(str(note))
        lines.append("")
        lines.append("Lưu ý: sự có mặt của một mục không chứng minh tin nhắn đã gửi hay đã nhận; hãy đối "
                     "chiếu với bảng tin nhắn trong SQLite trước khi kết luận.")
        return "\n".join(lines)

    def _open_detail(self, index: int) -> None:
        if not (0 <= index < len(self._rows)):
            return
        kind_key, origin, key, value, category, seq, deleted, source = self._rows[index]
        fields = [
            ("Loại kho", KIND_LABELS.get(kind_key, kind_key or "")),
            ("Origin", origin or ""),
            ("Khoá", key or ""),
            ("Phân loại", CATEGORY_LABELS.get(category, category or "")),
            ("Trạng thái", "Đã bị xoá (còn trong log)" if deleted else "Còn hiệu lực"),
            ("Sequence", "" if seq is None else str(seq)),
            ("Tệp nguồn", source or ""),
            ("Giá trị", value or ""),
        ]
        RecordDetailDialog("Bản ghi LevelDB", fields, self).exec()


def _one_line(text: str) -> str:
    return " ".join((text or "").split())[:160]


def _clip(value: str) -> str:
    text = " ".join((value or "").split())
    return text[:200] + ("…" if len(text) > 200 else "")


def _file_of(source: str) -> str:
    return Path(source).name if source else ""


def _folder_of(source: str) -> str:
    return Path(source).parent.name if source else ""
