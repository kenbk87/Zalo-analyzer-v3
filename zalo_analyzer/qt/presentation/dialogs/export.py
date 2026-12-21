"""ExportDialog: chọn định dạng, thư mục đích và tùy chọn xuất dữ liệu."""
from __future__ import annotations

from pathlib import Path

from PySide6.QtGui import QFont, QGuiApplication, QTextCursor
from PySide6.QtWidgets import (
    QCheckBox,
    QComboBox,
    QDialog,
    QFileDialog,
    QFormLayout,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QPlainTextEdit,
    QPushButton,
    QVBoxLayout,
    QWidget,
)

FORMATS = [("Excel (.xlsx)", "xlsx"), ("CSV (.csv)", "csv"), ("HTML (.html)", "html")]
DATASETS = [("Tin nhắn", "messages"), ("Danh bạ", "contacts"),
            ("Cuộc gọi", "calls"), ("Hồ sơ tài khoản", "profile"),
            ("Hội thoại", "conversations"), ("Nhật ký", "logs")]


class ExportDialog(QDialog):
    """Hộp thoại xuất dữ liệu của một vụ việc."""

    def __init__(self, dataset: str = "messages", dest: Path | None = None,
                 parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setWindowTitle("Xuất dữ liệu")
        self.setMinimumWidth(460)
        self.setObjectName("PageRoot")

        layout = QVBoxLayout(self)
        layout.setContentsMargins(20, 18, 20, 18)
        layout.setSpacing(12)

        title = QLabel("Xuất dữ liệu vụ việc")
        title.setObjectName("PageTitle")
        layout.addWidget(title)
        hint = QLabel("Dữ liệu được ghi từ case DB (không phân tích lại ảnh). "
                      "Mọi lần xuất đều được ghi vào audit log của vụ việc.")
        hint.setObjectName("PageSubtitle")
        hint.setWordWrap(True)
        layout.addWidget(hint)

        form = QFormLayout()
        form.setSpacing(8)
        self.cbo_dataset = QComboBox()
        for label, key in DATASETS:
            self.cbo_dataset.addItem(label, key)
        idx = self.cbo_dataset.findData(dataset)
        self.cbo_dataset.setCurrentIndex(max(0, idx))
        form.addRow("Bảng dữ liệu", self.cbo_dataset)

        self.cbo_fmt = QComboBox()
        for label, key in FORMATS:
            self.cbo_fmt.addItem(label, key)
        form.addRow("Định dạng", self.cbo_fmt)

        dest_row = QHBoxLayout()
        self.edit_dest = QLineEdit(str(dest or Path.home() / "Documents"))
        self.btn_browse = QPushButton("Chọn…")
        self.btn_browse.clicked.connect(self._browse)
        dest_row.addWidget(self.edit_dest, 1)
        dest_row.addWidget(self.btn_browse)
        form.addRow("Thư mục đích", dest_row)

        self.chk_attach = QCheckBox("Sao chép tệp đính kèm (nếu có trong ảnh)")
        form.addRow("", self.chk_attach)
        layout.addLayout(form)

        buttons = QHBoxLayout()
        buttons.addStretch(1)
        self.btn_cancel = QPushButton("Hủy")
        self.btn_cancel.clicked.connect(self.reject)
        self.btn_ok = QPushButton("Xuất")
        self.btn_ok.setObjectName("PrimaryButton")
        self.btn_ok.clicked.connect(self._accept)
        buttons.addWidget(self.btn_cancel)
        buttons.addWidget(self.btn_ok)
        layout.addLayout(buttons)

    # ------------------------------------------------------------------ API
    def dataset(self) -> str:
        return self.cbo_dataset.currentData()

    def fmt(self) -> str:
        return self.cbo_fmt.currentData()

    def dest(self) -> Path:
        return Path(self.edit_dest.text().strip())

    def with_attachments(self) -> bool:
        return self.chk_attach.isChecked()

    # ------------------------------------------------------------- internal
    def _browse(self) -> None:
        path = QFileDialog.getExistingDirectory(self, "Chọn thư mục đích",
                                               self.edit_dest.text())
        if path:
            self.edit_dest.setText(path)

    def _accept(self) -> None:
        if not self.edit_dest.text().strip():
            self.edit_dest.setFocus()
            return
        self.accept()


class LogDialog(QDialog):
    """Nhật ký của một tác vụ (xuất dữ liệu, tạo báo cáo).

    Trước đây trang Dữ liệu vụ việc báo "Xuất dữ liệu thất bại — xem chi tiết trong nhật ký" nhưng
    không có nhật ký nào để xem: nội dung lỗi bị bỏ đi. Hộp thoại này hiện đúng các dòng đó.
    """

    def __init__(self, title: str, lines: list[str], failed: bool = False,
                 parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setWindowTitle(title)
        self.setMinimumSize(760, 440)
        self.setObjectName("PageRoot")
        layout = QVBoxLayout(self)
        layout.setContentsMargins(20, 18, 20, 18)
        layout.setSpacing(12)
        head = QLabel(title)
        head.setObjectName("PageTitle")
        layout.addWidget(head)
        self.view = QPlainTextEdit()
        self.view.setReadOnly(True)
        font = QFont("Consolas")
        font.setStyleHint(QFont.Monospace)
        self.view.setFont(font)
        self.view.setPlainText("\n".join(lines) or "(không có dòng nhật ký nào)")
        layout.addWidget(self.view, 1)
        if failed:
            # Lỗi hiện ngay trong hộp thoại, người dùng không phải đi tìm log trên đĩa.
            self.view.moveCursor(QTextCursor.End)
        buttons = QHBoxLayout()
        buttons.addStretch(1)
        self.btn_copy = QPushButton("Sao chép nhật ký")
        self.btn_copy.clicked.connect(self._copy)
        self.btn_close = QPushButton("Đóng")
        self.btn_close.setObjectName("PrimaryButton")
        self.btn_close.clicked.connect(self.accept)
        buttons.addWidget(self.btn_copy)
        buttons.addWidget(self.btn_close)
        layout.addLayout(buttons)

    def append_line(self, line: str) -> None:
        """Nối thêm một dòng nhật ký khi tác vụ vẫn đang chạy."""
        text = str(line or "")
        if not text:
            return
        if self.view.toPlainText() == "(không có dòng nhật ký nào)":
            self.view.setPlainText(text)
        else:
            self.view.appendPlainText(text)
        self.view.moveCursor(QTextCursor.End)

    def text(self) -> str:
        return self.view.toPlainText()

    def _copy(self) -> None:
        clipboard = QGuiApplication.clipboard()
        if clipboard is not None:
            clipboard.setText(self.text())
