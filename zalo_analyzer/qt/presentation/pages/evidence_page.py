"""EvidencePage: danh sách bằng chứng, thêm/xóa, băm SHA-256 ở luồng nền."""
from __future__ import annotations

import hashlib
from datetime import datetime
from pathlib import Path
from threading import Thread
from typing import TYPE_CHECKING

from PySide6.QtCore import QTimer
from PySide6.QtWidgets import (QFileDialog, QHBoxLayout, QLabel, QPlainTextEdit,
                               QPushButton, QVBoxLayout, QWidget)

from ..components.cards import InfoBanner, Panel, StatCard
from ..components.table import SimpleTable
from ..theme.icons import make_icon
from ...domain.entities import Evidence

if TYPE_CHECKING:
    from ..app_context import AppContext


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
    """Quản lý danh sách bằng chứng kèm băm toàn vẹn."""

    def __init__(self, ctx, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setObjectName("PageRoot")
        self._ctx = ctx
        # path -> {"thread": Thread, "sha": str, "err": Exception | None}
        self._pending: dict = {}
        self.setAcceptDrops(True)

        layout = QVBoxLayout(self)
        layout.setContentsMargins(24, 20, 24, 20)
        layout.setSpacing(14)

        title = QLabel("Bằng chứng")
        title.setObjectName("PageTitle")
        sub = QLabel("Kéo thả ảnh nén, thư mục hoặc case DB vào đây. Công cụ tự băm "
                     "SHA-256 để chứng minh tính toàn vẹn của vật chứng.")
        sub.setObjectName("PageSubtitle")
        sub.setWordWrap(True)
        layout.addWidget(title)
        layout.addWidget(sub)

        cards = QHBoxLayout()
        cards.setSpacing(12)
        self.card_total = StatCard("Tổng bằng chứng", "0")
        self.card_archives = StatCard("Ảnh nén", "0")
        self.card_folders = StatCard("Thư mục", "0")
        self.card_cases = StatCard("Case DB", "0")
        for card in (self.card_total, self.card_archives,
                     self.card_folders, self.card_cases):
            cards.addWidget(card)
        layout.addLayout(cards)

        act_row = QHBoxLayout()
        self.btn_add_file = QPushButton("Thêm ảnh nén…")
        self.btn_add_file.setIcon(make_icon("plus"))
        self.btn_add_file.clicked.connect(lambda: self._browse("archive"))
        self.btn_add_folder = QPushButton("Thêm thư mục…")
        self.btn_add_folder.clicked.connect(lambda: self._browse("folder"))
        self.btn_add_case = QPushButton("Thêm case DB…")
        self.btn_add_case.clicked.connect(lambda: self._browse("case_db"))
        self.btn_remove = QPushButton("Xóa")
        self.btn_remove.setObjectName("DangerButton")
        self.btn_remove.clicked.connect(self._remove)
        act_row.addWidget(self.btn_add_file)
        act_row.addWidget(self.btn_add_folder)
        act_row.addWidget(self.btn_add_case)
        act_row.addStretch(1)
        act_row.addWidget(self.btn_remove)
        layout.addLayout(act_row)

        self.banner = InfoBanner()
        self.banner.setVisible(False)
        layout.addWidget(self.banner)

        headers = ["Tên", "Loại", "Kích thước", "SHA-256", "Thêm lúc"]
        self.table = SimpleTable(headers)
        self.table.set_stretch_column(0)
        self.table.set_column_widths({1: 130, 2: 120, 3: 300, 4: 160})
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
    def refresh(self) -> None:
        items = self._ctx.evidence_repo.list_evidence()
        archives = sum(1 for e in items if e.kind == "archive")
        folders = sum(1 for e in items if e.kind == "folder")
        cases = sum(1 for e in items if e.kind == "case_db")
        self.card_total.set_value(_fmt_int(len(items)))
        self.card_archives.set_value(_fmt_int(archives))
        self.card_folders.set_value(_fmt_int(folders))
        self.card_cases.set_value(_fmt_int(cases))
        rows = []
        for e in items:
            sha_short = (e.sha256[:18] + "…") if e.sha256 else "(đang băm)"
            rows.append((Path(e.path).name, e.kind or "—",
                         _format_size(e.size_bytes), sha_short, e.added_at or ""))
        self.table.set_rows(rows)

    # --------------------------------------------------------------- adding
    def _browse(self, kind: str) -> None:
        if kind == "folder":
            path = QFileDialog.getExistingDirectory(self, "Chọn thư mục")
        elif kind == "case_db":
            path, _ = QFileDialog.getOpenFileName(
                self, "Chọn case DB", str(self._ctx.paths.case_dir),
                "Case (*.zalocase.sqlite);;SQLite (*.sqlite *.db)")
        else:
            path, _ = QFileDialog.getOpenFileName(
                self, "Chọn ảnh nén", "",
                "Ảnh nén (*.zip *.tar *.tar.gz *.tgz);;Tất cả (*.*)")
        if path:
            self.add_path(Path(path), kind)

    def add_path(self, path: Path, kind: str | None = None) -> None:
        """Thêm một đường dẫn vào danh sách bằng chứng (dùng cho kéo thả)."""
        if not path.exists():
            self.banner.setText(f"Không tìm thấy: {path}")
            self.banner.setVisible(True)
            return
        kind = kind or _guess_kind(path)
        size = path.stat().st_size if path.is_file() else 0
        existing = {Path(e.path): e for e in self._ctx.evidence_repo.list_evidence()}
        old = existing.get(path)
        self._ctx.evidence_repo.add_evidence(Evidence(
            path=path, kind=kind, size_bytes=size,
            sha256=old.sha256 if old else "",
            added_at=old.added_at if old else datetime.now().isoformat(timespec="seconds"),
        ))
        self.log.appendPlainText(f"Đã thêm: {path}")
        if path.is_file():
            self._spawn_hash(path)
        self.refresh()

    def _remove(self) -> None:
        row = self.table.current_row_index()
        if row < 0:
            return
        items = self._ctx.evidence_repo.list_evidence()
        if row >= len(items):
            return
        self._ctx.evidence_repo.remove_evidence(items[row].path)
        self.log.appendPlainText(f"Đã xóa: {items[row].path}")
        self.refresh()

    # ---------------------------------------------------------------- hashing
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
        finished = [p for p, st in self._pending.items() if not st["thread"].is_alive()]
        if not finished:
            return
        for path in finished:
            state = self._pending.pop(path)
            if state["err"] is not None:
                self.log.appendPlainText("Lỗi băm " + path.name + ": " + str(state["err"]))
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
        self.refresh()

    # ------------------------------------------------------------ drag&drop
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

