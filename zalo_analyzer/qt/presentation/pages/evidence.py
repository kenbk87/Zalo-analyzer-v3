"""EvidencePage: sổ đăng ký vật chứng gốc và cửa ngõ vào luồng phân tích.

Trang này không trực tiếp tạo hồ sơ. Nó làm ba việc:
- Đăng ký nguồn bằng chứng (ảnh nén / thư mục) và băm SHA-256.
- Chọn một nguồn đã đăng ký để chuyển sang trang Phân tích.
- Mở lại case DB có sẵn trong trang Dữ liệu.

Hồ sơ do phân tích tạo ra nằm ở menu "Hồ sơ vụ việc", không trộn vào danh
sách vật chứng gốc. Nhờ vậy người dùng luôn phân biệt được đâu là dữ liệu đầu
vào và đâu là kết quả đã xử lý.
"""
from __future__ import annotations

import hashlib
from datetime import datetime, timezone
from pathlib import Path
from threading import Thread
from typing import TYPE_CHECKING

from PySide6.QtCore import QTimer, Signal
from PySide6.QtWidgets import (QFileDialog, QHBoxLayout, QLabel, QPlainTextEdit,
                               QPushButton, QVBoxLayout, QWidget)

from ..components.cards import InfoBanner, Panel, StatCard
from ..components.table import SimpleTable
from ..theme.icons import make_icon
from ...domain.entities import Evidence
from zalo_analyzer.core.timeutil import format_iso

if TYPE_CHECKING:
    from ...context import AppContext


def _fmt_int(n: int) -> str:
    return f"{n:,}".replace(",", ".")


def _format_size(n: int) -> str:
    if n <= 0:
        return "—"
    value = float(n)
    for unit in ("B", "KB", "MB", "GB", "TB"):
        if value < 1024:
            return f"{value:,.1f} {unit}".replace(",", ".")
        value /= 1024
    return f"{value:,.1f} PB".replace(",", ".")


class EvidencePage(QWidget):
    """Sổ vật chứng: đăng ký, băm toàn vẹn và chuyển tiếp sang phân tích."""

    analyze_requested = Signal(str)  # đường dẫn nguồn cần phân tích
    case_open_requested = Signal(str)  # case DB cần mở trong trang Dữ liệu

    def __init__(self, ctx, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setObjectName("PageRoot")
        self._ctx = ctx
        # path -> {"thread": Thread, "sha": str, "err": Exception | None}
        self._pending: dict = {}
        self._selected: Path | None = None
        self.setAcceptDrops(True)

        layout = QVBoxLayout(self)
        layout.setContentsMargins(24, 20, 24, 20)
        layout.setSpacing(14)

        title = QLabel("Bằng chứng")
        title.setObjectName("PageTitle")
        sub = QLabel(
            "Sổ đăng ký vật chứng gốc. Đăng ký ảnh nén hoặc thư mục để băm "
            "SHA-256, sau đó chuyển sang Phân tích để tạo hồ sơ vụ việc. "
            "Kết quả phân tích nằm ở Hồ sơ vụ việc, Dữ liệu và Báo cáo.")
        sub.setObjectName("PageSubtitle")
        sub.setWordWrap(True)
        layout.addWidget(title)
        layout.addWidget(sub)

        flow = QLabel(
            "Luồng giám định: Đăng ký vật chứng → Băm SHA-256 → "
            "Phân tích → Hồ sơ vụ việc → Dữ liệu / Báo cáo")
        flow.setObjectName("CardCaption")
        flow.setWordWrap(True)
        layout.addWidget(flow)

        cards = QHBoxLayout()
        cards.setSpacing(12)
        self.card_total = StatCard("Tổng bằng chứng", "0")
        self.card_archives = StatCard("Ảnh nén", "0")
        self.card_folders = StatCard("Thư mục", "0")
        self.card_ready = StatCard("Sẵn sàng phân tích", "0")
        for card in (self.card_total, self.card_archives,
                     self.card_folders, self.card_ready):
            cards.addWidget(card)
        layout.addLayout(cards)

        act_row = QHBoxLayout()
        act_row.setSpacing(8)
        self.btn_add_file = QPushButton("Đăng ký ảnh nén…")
        self.btn_add_file.setIcon(make_icon("plus"))
        self.btn_add_file.setToolTip(
            "Thêm .zip / .tar / .tar.gz vào sổ vật chứng và băm SHA-256. "
            "Chưa phân tích ở bước này.")
        self.btn_add_file.clicked.connect(lambda: self._browse("archive"))
        self.btn_add_folder = QPushButton("Đăng ký thư mục…")
        self.btn_add_folder.setToolTip(
            "Thêm thư mục Zalo đã giải nén vào sổ vật chứng và băm SHA-256.")
        self.btn_add_folder.clicked.connect(lambda: self._browse("folder"))
        self.btn_open_case = QPushButton("Mở case DB…")
        self.btn_open_case.setToolTip(
            "Mở hồ sơ đã phân tích trước đây trong trang Dữ liệu. "
            "Không thêm case DB vào sổ vật chứng gốc.")
        self.btn_open_case.clicked.connect(self._browse_case_db)
        self.btn_next = QPushButton("Phân tích bằng chứng…")
        self.btn_next.setObjectName("PrimaryButton")
        self.btn_next.setIcon(make_icon("analyze"))
        self.btn_next.setEnabled(False)
        self.btn_next.clicked.connect(self._run_primary)
        self.btn_remove = QPushButton("Xóa khỏi sổ")
        self.btn_remove.setObjectName("DangerButton")
        self.btn_remove.setEnabled(False)
        self.btn_remove.clicked.connect(self._remove)
        act_row.addWidget(self.btn_add_file)
        act_row.addWidget(self.btn_add_folder)
        act_row.addWidget(self.btn_open_case)
        act_row.addWidget(self.btn_next)
        act_row.addStretch(1)
        act_row.addWidget(self.btn_remove)
        layout.addLayout(act_row)

        self.banner = InfoBanner()
        self.banner.setVisible(False)
        layout.addWidget(self.banner)

        headers = ["Tên", "Loại", "Kích thước", "SHA-256", "Thêm lúc",
                   "Bước tiếp theo"]
        self.table = SimpleTable(headers)
        self.table.set_stretch_column(0)
        self.table.set_column_widths({1: 120, 2: 110, 3: 300, 4: 150,
                                      5: 165})
        self.table.rowSelected.connect(self._on_row_selected)
        self.table.rowActivated.connect(self._on_row_activated)
        layout.addWidget(self.table, 1)

        log_panel = Panel("Nhật ký kiểm tra")
        self.log = QPlainTextEdit()
        self.log.setReadOnly(True)
        self.log.setMaximumHeight(110)
        log_panel.body_layout.addWidget(self.log)
        layout.addWidget(log_panel)

        self.refresh()
        self.timer = QTimer(self)
        self.timer.setInterval(500)
        self.timer.timeout.connect(self._check_pending)
        self.timer.start()

    # ------------------------------------------------------------------ API
    def refresh(self, select_path: Path | str | None = None) -> None:
        """Nạp lại sổ vật chứng, giữ dòng đang chọn nếu còn tồn tại."""
        if select_path is not None:
            self._selected = Path(select_path)
        try:
            items = self._ctx.evidence_repo.list_evidence()
        except Exception as exc:  # noqa: BLE001
            self.banner.setText(f"Không đọc được sổ vật chứng: {exc}")
            self.banner.setVisible(True)
            items = []
        else:
            self.banner.setVisible(False)

        archives = sum(1 for e in items if e.kind == "archive")
        folders = sum(1 for e in items if e.kind == "folder")
        ready = sum(1 for e in items
                    if e.kind != "case_db" and bool(e.sha256))
        self.card_total.set_value(_fmt_int(len(items)))
        self.card_archives.set_value(_fmt_int(archives))
        self.card_folders.set_value(_fmt_int(folders))
        self.card_ready.set_value(_fmt_int(ready))

        rows = []
        for e in items:
            sha_short = (e.sha256[:18] + "…") if e.sha256 else "(đang băm)"
            rows.append((Path(e.path).name, e.kind or "—",
                         _format_size(e.size_bytes), sha_short,
                         format_iso(e.added_at, self._tz_hours()),
                         self._next_step(e)))
        self.table.set_rows(rows)
        self._restore_selection(items)

    def add_path(self, path: Path, kind: str | None = None) -> None:
        """Đăng ký một đường dẫn vào sổ vật chứng (dùng cho kéo thả)."""
        if not path.exists():
            self.banner.setText(f"Không tìm thấy: {path}")
            self.banner.setVisible(True)
            return
        kind = kind or _guess_kind(path)
        if kind == "case_db" and path.is_file():
            # Case DB là kết quả đã xử lý, không phải vật chứng gốc.
            self.case_open_requested.emit(str(path))
            return
        size = path.stat().st_size if path.is_file() else 0
        existing = {Path(e.path): e for e in
                    self._ctx.evidence_repo.list_evidence()}
        old = existing.get(path)
        self._ctx.evidence_repo.add_evidence(Evidence(
            path=path, kind=kind, size_bytes=size,
            sha256=old.sha256 if old else "",
            added_at=old.added_at if old else datetime.now(
                timezone.utc).isoformat(timespec="seconds"),
        ))
        self.log.appendPlainText(f"Đã đăng ký: {path}")
        self._selected = Path(path)
        if path.is_file():
            self._spawn_hash(path)
        self.refresh()

    def select_path(self, path: Path | str) -> None:
        """Chọn một mục trong sổ (dùng khi điều hướng từ trang khác)."""
        self._selected = Path(path)
        self.refresh()

    # ------------------------------------------------------------- browsing
    def _browse(self, kind: str) -> None:
        if kind == "folder":
            path = QFileDialog.getExistingDirectory(self, "Chọn thư mục")
        else:
            path, _ = QFileDialog.getOpenFileName(
                self, "Chọn ảnh nén", "",
                "Ảnh nén (*.zip *.tar *.tar.gz *.tgz);;Tất cả (*.*)")
        if path:
            self.add_path(Path(path), kind)

    def _browse_case_db(self) -> None:
        path, _ = QFileDialog.getOpenFileName(
            self, "Mở case DB", str(self._ctx.paths.case_dir),
            "Case (*.zalocase.sqlite);;SQLite (*.sqlite *.db)")
        if path:
            self.case_open_requested.emit(path)

    def _tz_hours(self) -> float:
        return float(getattr(self._ctx, "tz_hours", 7.0))

    # -------------------------------------------------------------- actions
    def _selected_evidence(self) -> Evidence | None:
        if self._selected is None:
            return None
        try:
            items = self._ctx.evidence_repo.list_evidence()
        except Exception:  # noqa: BLE001
            return None
        for e in items:
            if Path(e.path) == self._selected:
                return e
        return None

    @staticmethod
    def _next_step(evidence: Evidence) -> str:
        if evidence.kind == "case_db":
            return "Mở trong Dữ liệu"
        if evidence.sha256:
            return "Sẵn sàng phân tích"
        return "Đang băm…"

    def _on_row_selected(self, row: int) -> None:
        try:
            items = self._ctx.evidence_repo.list_evidence()
        except Exception:  # noqa: BLE001
            items = []
        self._selected = (Path(items[row].path)
                          if 0 <= row < len(items) else None)
        self._update_actions()

    def _on_row_activated(self, row: int) -> None:
        self._on_row_selected(row)
        self._run_primary()

    def _run_primary(self) -> None:
        evidence = self._selected_evidence()
        if evidence is None:
            return
        path = Path(evidence.path)
        if not path.exists():
            self.banner.setText(f"Không tìm thấy vật chứng: {path}")
            self.banner.setVisible(True)
            return
        if evidence.kind == "case_db":
            self.case_open_requested.emit(str(path))
            return
        self.analyze_requested.emit(str(path))

    def _update_actions(self) -> None:
        evidence = self._selected_evidence()
        self.btn_remove.setEnabled(evidence is not None)
        self.btn_next.setEnabled(evidence is not None)
        if evidence is not None and evidence.kind == "case_db":
            self.btn_next.setText("Mở hồ sơ trong Dữ liệu")
            self.btn_next.setIcon(make_icon("cases"))
            self.btn_next.setToolTip(
                "Mở case DB này trong trang Dữ liệu để tra cứu.")
        else:
            self.btn_next.setText("Phân tích bằng chứng…")
            self.btn_next.setIcon(make_icon("analyze"))
            self.btn_next.setToolTip(
                "Chuyển sang trang Phân tích với nguồn đang chọn.")

    def _restore_selection(self, items: list[Evidence]) -> None:
        if self._selected is not None:
            for i, e in enumerate(items):
                if Path(e.path) == self._selected:
                    self.table.table.selectRow(i)
                    self._update_actions()
                    return
            self._selected = None
        self.table.table.clearSelection()
        self._update_actions()

    def _remove(self) -> None:
        evidence = self._selected_evidence()
        if evidence is None:
            return
        try:
            self._ctx.evidence_repo.remove_evidence(evidence.path)
        except Exception as exc:  # noqa: BLE001
            self.notify(f"Không xóa được khỏi sổ: {exc}", "danger")
            return
        self.log.appendPlainText(f"Đã xóa khỏi sổ: {evidence.path}")
        self._selected = None
        self.refresh()

    # --------------------------------------------------------------- hashing
    def _spawn_hash(self, path: Path) -> None:
        if path in self._pending:
            return
        state: dict = {"thread": None, "sha": "", "err": None}

        def run() -> None:
            try:
                digest = hashlib.sha256()
                with path.open("rb") as fh:
                    for chunk in iter(lambda: fh.read(1024 * 1024), b""):
                        digest.update(chunk)
                state["sha"] = digest.hexdigest()
            except Exception as exc:  # noqa: BLE001
                state["err"] = exc

        thread = Thread(target=run, daemon=True, name="sha256-" + path.name)
        state["thread"] = thread
        self._pending[path] = state
        thread.start()
        self.log.appendPlainText(f"Đang băm: {path.name}")

    def _check_pending(self) -> None:
        finished = [p for p, st in self._pending.items()
                    if not st["thread"].is_alive()]
        if not finished:
            return
        for path in finished:
            state = self._pending.pop(path)
            if state["err"] is not None:
                self.log.appendPlainText(
                    "Lỗi băm " + path.name + ": " + str(state["err"]))
                continue
            sha = state["sha"]
            for ev in self._ctx.evidence_repo.list_evidence():
                if Path(ev.path) == path:
                    self._ctx.evidence_repo.add_evidence(Evidence(
                        path=path, kind=ev.kind, sha256=sha,
                        size_bytes=ev.size_bytes, added_at=ev.added_at,
                    ))
                    break
            self.log.appendPlainText(f"SHA-256: {path.name} = {sha}")
            if self._selected == path:
                self.banner.setText(
                    "Đã băm SHA-256. Bước tiếp theo: bấm "
                    "\"Phân tích bằng chứng…\" để tạo hồ sơ vụ việc.")
                self.banner.setVisible(True)
        self.refresh()

    # ------------------------------------------------------------- drag&drop
    def dragEnterEvent(self, event) -> None:
        if event.mimeData().hasUrls():
            event.acceptProposedAction()

    def dropEvent(self, event) -> None:
        for url in event.mimeData().urls():
            path = Path(url.toLocalFile())
            if path.exists():
                self.add_path(path)
        event.acceptProposedAction()


def _guess_kind(path: Path) -> str:
    if path.is_dir():
        return "folder"
    name = path.name.lower()
    if name.endswith((".zalocase.sqlite", ".sqlite", ".db")):
        return "case_db"
    if name.endswith((".zip", ".tar", ".gz", ".tgz", ".7z")):
        return "archive"
    return "file"
