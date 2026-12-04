"""CaseInfoDialog: sửa tên, thông tin vụ việc và ghi chú của một hồ sơ."""
from __future__ import annotations

from pathlib import Path

from PySide6.QtWidgets import (QComboBox, QDialog, QFormLayout, QHBoxLayout,
                               QLabel, QLineEdit, QPlainTextEdit, QPushButton,
                               QVBoxLayout, QWidget)

from ...domain.entities import CaseSummary
from ..components.image_picker import SampleImagePicker


class CaseInfoDialog(QDialog):
    """Sửa mô tả và ảnh mẫu của hồ sơ; không đụng dữ liệu hay bằng chứng gốc."""

    def __init__(self, case: CaseSummary, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setWindowTitle("Thông tin hồ sơ")
        self.setMinimumWidth(780)
        self.setObjectName("PageRoot")

        layout = QVBoxLayout(self)
        layout.setContentsMargins(20, 18, 20, 18)
        layout.setSpacing(12)

        title = QLabel("Thông tin hồ sơ")
        title.setObjectName("PageTitle")
        layout.addWidget(title)
        hint = QLabel(
            "Cập nhật phần mô tả và ảnh mẫu cần giám định của hồ sơ. "
            "Dữ liệu đã phân tích, ảnh bằng chứng gốc và kết quả xuất không bị thay đổi.")
        hint.setObjectName("PageSubtitle")
        hint.setWordWrap(True)
        layout.addWidget(hint)

        columns = QHBoxLayout()
        columns.setSpacing(18)
        left = QFormLayout()
        left.setSpacing(8)
        right = QFormLayout()
        right.setSpacing(8)

        self.edit_name = QLineEdit(case.display_name)
        self.edit_name.setPlaceholderText("Tên hồ sơ, ví dụ: Nu Côi")
        left.addRow("Tên hồ sơ *", self.edit_name)

        self.edit_number = QLineEdit(case.case_number)
        self.edit_number.setPlaceholderText("Số/quyết định hoặc mã vụ việc")
        left.addRow("Số hồ sơ", self.edit_number)

        self.edit_owner = QLineEdit(case.owner)
        self.edit_owner.setPlaceholderText("Họ tên chủ thiết bị")
        left.addRow("Chủ thiết bị", self.edit_owner)

        self.edit_device = QLineEdit(case.device)
        self.edit_device.setPlaceholderText("Hãng, model, số IMEI/serial")
        left.addRow("Thiết bị", self.edit_device)

        self.edit_officer = QLineEdit(case.officer)
        self.edit_officer.setPlaceholderText("Họ tên giám định viên phụ trách")
        right.addRow("Giám định viên", self.edit_officer)

        self.edit_tags = QLineEdit(", ".join(case.tags))
        self.edit_tags.setPlaceholderText("Ví dụ: ưu tiên, khẩn cấp, cần đối chiếu")
        right.addRow("Nhãn", self.edit_tags)

        self.priority_box = QComboBox()
        for label, value in (("Bình thường", "normal"), ("Cao", "high"),
                             ("Khẩn", "urgent")):
            self.priority_box.addItem(label, value)
        index = self.priority_box.findData(case.priority or "normal")
        self.priority_box.setCurrentIndex(index if index >= 0 else 0)
        right.addRow("Ưu tiên", self.priority_box)
        columns.addLayout(left, 1)
        columns.addLayout(right, 1)
        layout.addLayout(columns)

        form = QFormLayout()
        form.setSpacing(8)
        self.image_picker = SampleImagePicker(case.sample_images)
        form.addRow("Ảnh mẫu cần giám định", self.image_picker)

        self.edit_note = QPlainTextEdit(case.note)
        self.edit_note.setPlaceholderText(
            "Ghi chú về vụ việc: diễn biến, yêu cầu giám định, điểm cần lưu ý…")
        self.edit_note.setMinimumHeight(100)
        self.edit_note.setTabChangesFocus(True)
        form.addRow("Ghi chú", self.edit_note)
        layout.addLayout(form)

        self.error = QLabel("")
        self.error.setObjectName("StatusDanger")
        self.error.setWordWrap(True)
        self.error.setVisible(False)
        layout.addWidget(self.error)

        buttons = QHBoxLayout()
        buttons.addStretch(1)
        self.btn_cancel = QPushButton("Hủy")
        self.btn_cancel.clicked.connect(self.reject)
        self.btn_ok = QPushButton("Lưu")
        self.btn_ok.setObjectName("PrimaryButton")
        self.btn_ok.clicked.connect(self._accept)
        buttons.addWidget(self.btn_cancel)
        buttons.addWidget(self.btn_ok)
        layout.addLayout(buttons)

        self.edit_name.setFocus()
        self.edit_name.selectAll()

    # ------------------------------------------------------------------ API
    def values(self) -> dict:
        """Giá trị theo khoá meta của case DB (chưa cắt khoảng trắng)."""
        return {
            "case_name": self.edit_name.text(),
            "case_number": self.edit_number.text(),
            "owner": self.edit_owner.text(),
            "device": self.edit_device.text(),
            "officer": self.edit_officer.text(),
            "tags": [tag.strip() for tag in self.edit_tags.text().split(",")
                     if tag.strip()],
            "priority": self.priority_box.currentData() or "normal",
            "note": self.edit_note.toPlainText(),
        }

    def image_changes(self) -> tuple[list[Path], list[int]]:
        """Ảnh mới cần thêm và id ảnh đã lưu cần xóa khi bấm Lưu."""
        return self.image_picker.new_paths(), self.image_picker.removed_ids()

    # ------------------------------------------------------------- internal
    def _show_error(self, message: str) -> None:
        self.error.setText(message)
        self.error.setVisible(True)

    def _accept(self) -> None:
        if not self.edit_name.text().strip():
            self._show_error("Tên hồ sơ không được để trống.")
            self.edit_name.setFocus()
            return
        self.error.setVisible(False)
        self.accept()
