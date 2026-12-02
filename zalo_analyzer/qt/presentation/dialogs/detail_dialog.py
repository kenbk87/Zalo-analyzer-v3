"""RecordDetailDialog: xem đầy đủ một tin nhắn / cuộc gọi / liên hệ.

Bảng chính chỉ hiển thị cột rút gọn; hộp thoại này cho phép đọc nguyên văn
nội dung, vị trí phục hồi (WAL khung, trang DB...), ghi chú và metadata —
những thông tin quan trọng khi làm hồ sơ pháp y.
"""
from __future__ import annotations

from PySide6.QtCore import Qt
from PySide6.QtGui import QFont, QGuiApplication
from PySide6.QtWidgets import (QDialog, QGridLayout, QHBoxLayout, QLabel,
                               QPlainTextEdit, QPushButton, QVBoxLayout,
                               QWidget)


class RecordDetailDialog(QDialog):
    """Hiển thị các cặp nhãn/giá trị và nội dung dài."""

    def __init__(self, title: str, fields: list[tuple[str, str]],
                 body: str = "", parent: QWidget | None = None) -> None:
        super().__init__(parent)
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
        self.btn_copy = QPushButton("Sao chép nội dung")
        self.btn_copy.clicked.connect(lambda: self._copy(body))
        self.btn_close = QPushButton("Đóng")
        self.btn_close.setObjectName("PrimaryButton")
        self.btn_close.clicked.connect(self.accept)
        bar.addWidget(self.btn_copy)
        bar.addWidget(self.btn_close)
        layout.addLayout(bar)

    def _copy(self, text: str) -> None:
        if text:
            QGuiApplication.clipboard().setText(text)

