"""RecordDetailDialog: xem đầy đủ một tin nhắn / cuộc gọi / liên hệ.

Bảng chính chỉ hiển thị cột rút gọn; hộp thoại này cho phép đọc nguyên văn
nội dung, vị trí phục hồi (WAL khung, trang DB...), ghi chú và metadata —
những thông tin quan trọng khi làm hồ sơ pháp y.
"""
from __future__ import annotations

from pathlib import Path
from typing import Callable

from PySide6.QtCore import QUrl, Qt
from PySide6.QtGui import QDesktopServices, QFont, QGuiApplication
from PySide6.QtWidgets import (QDialog, QGridLayout, QHBoxLayout, QLabel,
                               QMessageBox, QPlainTextEdit, QPushButton,
                               QVBoxLayout, QWidget)


class RecordDetailDialog(QDialog):
    """Hiển thị các cặp nhãn/giá trị và nội dung dài."""

    def __init__(self, title: str, fields: list[tuple[str, str]],
                 body: str = "", parent: QWidget | None = None,
                 on_open_attachment: Callable[[], Path | None] | None = None) -> None:
        super().__init__(parent)
        self._open_attachment = on_open_attachment
        self.setWindowTitle(title)
        self.resize(680, 520)
        self.setObjectName("PageRoot")

        layout = QVBoxLayout(self)
        layout.setContentsMargins(20, 18, 20, 18)
        layout.setSpacing(12)

        head = QLabel(title)
        head.setObjectName("PageTitle")
        layout.addWidget(head)

        grid = QGridLayout()
        grid.setHorizontalSpacing(16)
        grid.setVerticalSpacing(6)
        for i, (key, value) in enumerate(fields):
            k = QLabel(key)
            k.setStyleSheet("font-weight: 600;")
            v = QLabel(value or "—")
            v.setWordWrap(True)
            v.setTextInteractionFlags(Qt.TextSelectableByMouse)
            grid.addWidget(k, i, 0, Qt.AlignTop)
            grid.addWidget(v, i, 1)
        grid.setColumnStretch(1, 1)
        layout.addLayout(grid)

        if body:
            body_label = QLabel("Nội dung")
            body_label.setStyleSheet("font-weight: 600;")
            layout.addWidget(body_label)
            self.body = QPlainTextEdit()
            self.body.setReadOnly(True)
            self.body.setPlainText(body)
            self.body.setFont(QFont("Consolas", 11))
            layout.addWidget(self.body, 1)

        bar = QHBoxLayout()
        bar.addStretch(1)
        self.btn_open_attachment = None
        if on_open_attachment is not None:
            self.btn_open_attachment = QPushButton("Mở tệp đính kèm")
            self.btn_open_attachment.setToolTip(
                "Trích tệp từ ảnh bằng chứng và mở bằng ứng dụng mặc định.")
            self.btn_open_attachment.clicked.connect(self._open_file)
            bar.addWidget(self.btn_open_attachment)
        self.btn_copy = QPushButton("Sao chép nội dung")
        self.btn_copy.clicked.connect(lambda: self._copy(body))
        self.btn_close = QPushButton("Đóng")
        self.btn_close.setObjectName("PrimaryButton")
        self.btn_close.clicked.connect(self.accept)
        bar.addWidget(self.btn_copy)
        bar.addWidget(self.btn_close)
        layout.addLayout(bar)

    def _open_file(self) -> None:
        """Trích rồi mở tệp; lỗi/thiếu tệp báo ngay trong hộp thoại thay vì im lặng."""
        if self._open_attachment is None:
            return
        try:
            path = self._open_attachment()
        except Exception as exc:  # noqa: BLE001 - lỗi đọc ảnh/giải nén phải hiện cho người dùng
            QMessageBox.warning(self, "Không mở được tệp đính kèm", str(exc))
            return
        if path is None or not Path(path).is_file():
            QMessageBox.information(
                self, "Không tìm thấy tệp đính kèm",
                "Tệp này không có trong ảnh bằng chứng hoặc chưa được trích xuất.")
            return
        QDesktopServices.openUrl(QUrl.fromLocalFile(str(path)))

    def _copy(self, text: str) -> None:
        if text:
            QGuiApplication.clipboard().setText(text)

