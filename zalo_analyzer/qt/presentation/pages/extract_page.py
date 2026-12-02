"""ExtractPage: trích xuất tệp / thư mục trực tiếp từ ảnh nén.

Dùng đúng engine cũ qua JobRunner: extract_file_job (một tệp) và
ArchiveReader.extract_prefix (một thư mục). Không giải nén cả ảnh nên thao
tác trên ảnh hàng chục GB vẫn nhanh.
"""
from __future__ import annotations

from pathlib import Path
from typing import TYPE_CHECKING

from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import (QComboBox, QFileDialog, QHBoxLayout, QLabel,
                               QLineEdit, QPlainTextEdit, QProgressBar,
                               QPushButton, QVBoxLayout, QWidget)

from ..components.cards import InfoBanner, Panel
from ..qt_job_listener import QtJobListener
from ..theme.icons import make_icon

if TYPE_CHECKING:
    from ..app_context import AppContext


class ExtractPage(QWidget):
    """Trích xuất tệp đính kèm khỏi ảnh nén bằng engine cũ."""

    notify = Signal(str, str)

    def __init__(self, ctx, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setObjectName("PageRoot")
        self._ctx = ctx
        self._listener = QtJobListener(self)
        self._listener.event.connect(self._on_event)
        self._job: int | None = None
        self.setAcceptDrops(True)

        layout = QVBoxLayout(self)
        layout.setContentsMargins(24, 20, 24, 20)
        layout.setSpacing(14)

        title = QLabel("Trích xuất tệp đính kèm")
        title.setObjectName("PageTitle")
        layout.addWidget(title)
        sub = QLabel("Lấy một tệp hoặc cả thư mục ra khỏi ảnh nén mà không cần giải "
                     "nén toàn bộ. Đường dẫn bên trong ảnh là đường dẫn tương đối, "
                     "ví dụ Pictures/Zalo/IMG_001.jpg.")
        sub.setObjectName("PageSubtitle")
        sub.setWordWrap(True)
        layout.addWidget(sub)

        self.banner = InfoBanner()
        self.banner.setVisible(False)
        layout.addWidget(self.banner)

        src = Panel("Ảnh nén nguồn")
        row = QHBoxLayout()
        self.archive_edit = QLineEdit()
        self.archive_edit.setPlaceholderText("Kéo thả hoặc chọn ảnh nén (.zip/.tar/.tar.gz)…")
        self.btn_pick = QPushButton("Chọn ảnh…")
        self.btn_pick.setIcon(make_icon("folder"))
        self.btn_pick.clicked.connect(self._pick_archive)
        row.addWidget(self.archive_edit, 1)
        row.addWidget(self.btn_pick)
        src.body_layout.addLayout(row)
        layout.addWidget(src)

        target = Panel("Nội dung cần lấy")
        mode_row = QHBoxLayout()
        mode_row.addWidget(QLabel("Chế độ"))
        self.mode_box = QComboBox()
        self.mode_box.addItem("Một tệp", "file")
        self.mode_box.addItem("Cả thư mục", "prefix")
        self.mode_box.currentIndexChanged.connect(self._update_mode)
        mode_row.addWidget(self.mode_box)
        mode_row.addStretch(1)
        target.body_layout.addLayout(mode_row)

        m_row = QHBoxLayout()
        self.member_label = QLabel("Tệp trong ảnh")
        self.member_edit = QLineEdit()
        self.member_edit.setPlaceholderText("Pictures/Zalo/IMG_001.jpg")
        m_row.addWidget(self.member_label)
        m_row.addWidget(self.member_edit, 1)
        target.body_layout.addLayout(m_row)

        d_row = QHBoxLayout()
        self.dest_label = QLabel("Lưu thành")
        self.dest_edit = QLineEdit()
        self.dest_edit.setPlaceholderText("Chọn nơi lưu tệp…")
        self.btn_dest = QPushButton("Chọn…")
        self.btn_dest.clicked.connect(self._pick_dest)
        d_row.addWidget(self.dest_label)
        d_row.addWidget(self.dest_edit, 1)
        d_row.addWidget(self.btn_dest)
        target.body_layout.addLayout(d_row)
        layout.addWidget(target)

        run = QHBoxLayout()
        self.progress = QProgressBar()
        self.progress.setRange(0, 100)
        self.progress.setValue(0)
        self.btn_run = QPushButton("Trích xuất")
        self.btn_run.setObjectName("PrimaryButton")
        self.btn_run.setIcon(make_icon("download"))
        self.btn_run.clicked.connect(self._extract)
        run.addWidget(self.progress, 1)
        run.addWidget(self.btn_run)
        layout.addLayout(run)

        log_panel = Panel("Kết quả")
        self.log = QPlainTextEdit()
        self.log.setReadOnly(True)
        log_panel.body_layout.addWidget(self.log)
        layout.addWidget(log_panel, 1)

    # ------------------------------------------------------------------ API
    def set_archive(self, path: str | Path) -> None:
        self.archive_edit.setText(str(path))

    def _update_mode(self, _index: int) -> None:
        prefix = self.mode_box.currentData() == "prefix"
        self.member_label.setText("Thư mục trong ảnh" if prefix else "Tệp trong ảnh")
        self.member_edit.setPlaceholderText(
            "Pictures/Zalo/" if prefix else "Pictures/Zalo/IMG_001.jpg")
        self.dest_label.setText("Lưu vào thư mục" if prefix else "Lưu thành")

    # ------------------------------------------------------------- internal
    def _pick_archive(self) -> None:
        path, _ = QFileDialog.getOpenFileName(
            self, "Chọn ảnh nén", "",
            "Ảnh nén (*.zip *.tar *.tar.gz *.tgz);;Tất cả (*.*)")
        if path:
            self.archive_edit.setText(path)

    def _pick_dest(self) -> None:
        if self.mode_box.currentData() == "prefix":
            path = QFileDialog.getExistingDirectory(self, "Chọn thư mục lưu")
            if path:
                self.dest_edit.setText(path)
        else:
            suggested = Path(self.member_edit.text().strip()).name or "trich_xuat"
            path, _ = QFileDialog.getSaveFileName(self, "Lưu tệp", suggested)
            if path:
                self.dest_edit.setText(path)

    def _extract(self) -> None:
        archive = Path(self.archive_edit.text().strip())
        member = self.member_edit.text().strip()
        dest_text = self.dest_edit.text().strip()
        if not archive.is_file():
            self._warn("Chưa chọn ảnh nén hợp lệ.")
            return
        if not member:
            self._warn("Chưa nhập đường dẫn bên trong ảnh.")
            return
        if not dest_text:
            self._warn("Chưa chọn nơi lưu.")
            return
        dest = Path(dest_text)
        self.log.clear()
        self.progress.setValue(0)
        self.btn_run.setEnabled(False)
        if self.mode_box.currentData() == "prefix":
            self._job = self._ctx.job_runner.extract_prefix(
                archive, member, dest, self._listener)
        else:
            self._job = self._ctx.job_runner.extract_file(
                archive, member, dest, self._listener)

    def _warn(self, text: str) -> None:
        self.banner.setText(text)
        self.banner.setVisible(True)
        self.notify.emit(text, "warning")

    def _on_event(self, event: str, payload) -> None:
        if event == "log":
            self.log.appendPlainText(str(payload))
        elif event == "status":
            self.log.appendPlainText("[trạng thái] " + str(payload))
        elif event == "progress":
            try:
                self.progress.setValue(int(float(payload)))
            except (TypeError, ValueError):
                pass
        elif event == "done":
            self.btn_run.setEnabled(True)
            self.progress.setValue(100)
            data = payload or {}
            if "count" in data:
                self.log.appendPlainText(
                    "Đã trích xuất " + str(data.get("count")) + " tệp vào "
                    + str(data.get("dest")))
            else:
                self.log.appendPlainText("Đã lưu: " + str(data.get("file", "")))
            self.banner.setVisible(False)
            self.notify.emit("Trích xuất hoàn tất.", "success")
        elif event in ("error", "cancelled"):
            self.btn_run.setEnabled(True)
            self.log.appendPlainText("[LỖI] " + str(payload))
            self.notify.emit("Trích xuất thất bại.", "danger")

    # ------------------------------------------------------------ drag&drop
    def dragEnterEvent(self, event) -> None:
        if event.mimeData().hasUrls():
            event.acceptProposedAction()

    def dropEvent(self, event) -> None:
        urls = event.mimeData().urls()
        if urls:
            self.archive_edit.setText(urls[0].toLocalFile())
        event.acceptProposedAction()

