"""NewCaseDialog: nhập tên và thông tin hồ sơ trước khi phân tích."""
from __future__ import annotations

from pathlib import Path

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (QCheckBox, QComboBox, QDialog, QFileDialog,
                               QFormLayout, QHBoxLayout, QLabel, QLineEdit,
                               QPlainTextEdit, QPushButton, QVBoxLayout,
                               QWidget)

from ..components.image_picker import SampleImagePicker
from ..theme.icons import make_icon


class NewCaseDialog(QDialog):
    """Biểu mẫu tạo hồ sơ mới: tên bắt buộc, nguồn bằng chứng bắt buộc."""

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setWindowTitle("Tạo hồ sơ mới")
        self.setMinimumWidth(780)
        self.setObjectName("PageRoot")

        layout = QVBoxLayout(self)
        layout.setContentsMargins(20, 18, 20, 18)
        layout.setSpacing(12)

        title = QLabel("Tạo hồ sơ mới")
        title.setObjectName("PageTitle")
        layout.addWidget(title)
        hint = QLabel(
            "Đặt tên, điền thông tin vụ việc và đính kèm ảnh mẫu trước khi phân tích. "
            "Hồ sơ mới sẽ xuất hiện trong mục Hồ sơ vụ việc.")
        hint.setObjectName("PageSubtitle")
        hint.setWordWrap(True)
        layout.addWidget(hint)

        columns = QHBoxLayout()
        columns.setSpacing(18)
        left = QFormLayout()
        left.setSpacing(8)
        right = QFormLayout()
        right.setSpacing(8)

        self.edit_name = QLineEdit()
        self.edit_name.setPlaceholderText("Tên hồ sơ, ví dụ: Nu Côi")
        left.addRow("Tên hồ sơ *", self.edit_name)

        self.edit_number = QLineEdit()
        self.edit_number.setPlaceholderText("Số/quyết định hoặc mã vụ việc")
        left.addRow("Số hồ sơ", self.edit_number)

        self.edit_owner = QLineEdit()
        self.edit_owner.setPlaceholderText("Họ tên chủ thiết bị")
        left.addRow("Chủ thiết bị", self.edit_owner)

        self.edit_device = QLineEdit()
        self.edit_device.setPlaceholderText("Hãng, model, số IMEI/serial")
        left.addRow("Thiết bị", self.edit_device)

        self.edit_officer = QLineEdit()
        self.edit_officer.setPlaceholderText("Họ tên giám định viên phụ trách")
        right.addRow("Giám định viên", self.edit_officer)

        self.edit_tags = QLineEdit()
        self.edit_tags.setPlaceholderText("Ví dụ: ưu tiên, khẩn cấp, cần đối chiếu")
        right.addRow("Nhãn", self.edit_tags)

        self.priority_box = QComboBox()
        for label, value in (("Bình thường", "normal"), ("Cao", "high"),
                             ("Khẩn", "urgent")):
            self.priority_box.addItem(label, value)
        right.addRow("Ưu tiên", self.priority_box)
        columns.addLayout(left, 1)
        columns.addLayout(right, 1)
        layout.addLayout(columns)

        form = QFormLayout()
        form.setSpacing(8)
        source_row = QHBoxLayout()
        self.source_edit = QLineEdit()
        self.source_edit.setPlaceholderText(
            "Ảnh nén, Android Backup (.ab), thư mục Zalo hoặc sao lưu iTunes…")
        self.btn_pick_file = QPushButton("Chọn file…")
        self.btn_pick_file.clicked.connect(self._pick_file)
        self.btn_pick_folder = QPushButton("Chọn thư mục…")
        self.btn_pick_folder.clicked.connect(self._pick_folder)
        source_row.addWidget(self.source_edit, 1)
        source_row.addWidget(self.btn_pick_file)
        source_row.addWidget(self.btn_pick_folder)
        form.addRow("Nguồn bằng chứng *", source_row)

        self.image_picker = SampleImagePicker()
        form.addRow("Ảnh mẫu cần giám định", self.image_picker)
        layout.addLayout(form)

        checks = QHBoxLayout()
        self.cb_recover = QCheckBox("Phục hồi bản ghi đã xóa (khuyến nghị)")
        self.cb_recover.setChecked(True)
        self.cb_full = QCheckBox(
            "Giải nén đầy đủ ảnh nén (áp dụng cho .zip/.tar)")
        checks.addWidget(self.cb_recover)
        checks.addWidget(self.cb_full)
        checks.addStretch(1)
        layout.addLayout(checks)

        note_form = QFormLayout()
        note_form.setSpacing(8)
        self.edit_note = QPlainTextEdit()
        self.edit_note.setPlaceholderText(
            "Ghi chú về vụ việc: diễn biến, yêu cầu giám định, điểm cần lưu ý…")
        self.edit_note.setMinimumHeight(90)
        self.edit_note.setTabChangesFocus(True)
        note_form.addRow("Ghi chú", self.edit_note)
        layout.addLayout(note_form)

        self.error = QLabel("")
        self.error.setObjectName("StatusDanger")
        self.error.setWordWrap(True)
        self.error.setVisible(False)
        layout.addWidget(self.error)

        buttons = QHBoxLayout()
        buttons.addStretch(1)
        self.btn_cancel = QPushButton("Hủy")
        self.btn_cancel.clicked.connect(self.reject)
        self.btn_create = QPushButton("Tạo hồ sơ")
        self.btn_create.setObjectName("PrimaryButton")
        self.btn_create.setIcon(make_icon("analyze"))
        self.btn_create.clicked.connect(self._accept)
        buttons.addWidget(self.btn_cancel)
        buttons.addWidget(self.btn_create)
        layout.addLayout(buttons)

        self.edit_name.setFocus()

    # ------------------------------------------------------------------ API
    def values(self) -> dict:
        """Thông tin hồ sơ mới, khoá khớp meta của case DB."""
        return {
            "case_name": self.edit_name.text().strip(),
            "case_number": self.edit_number.text().strip(),
            "owner": self.edit_owner.text().strip(),
            "device": self.edit_device.text().strip(),
            "officer": self.edit_officer.text().strip(),
            "tags": [tag.strip() for tag in self.edit_tags.text().split(",")
                     if tag.strip()],
            "priority": self.priority_box.currentData() or "normal",
            "note": self.edit_note.toPlainText().strip(),
            "sample_images": self.image_picker.new_paths(),
            "source": Path(self.source_edit.text().strip()),
            "recover": self.cb_recover.isChecked(),
            "full_extract": self.cb_full.isChecked(),
        }

    # ------------------------------------------------------------- internal
    def _suggest_name(self, path: Path) -> None:
        if not self.edit_name.text().strip():
            self.edit_name.setText(path.stem or path.name)

    def _pick_file(self) -> None:
        path, _ = QFileDialog.getOpenFileName(
            self, "Chọn ảnh nén", "",
            "Ảnh nén và Android Backup (*.zip *.tar *.gz *.tgz *.ab);;Tất cả (*.*)")
        if path:
            self.source_edit.setText(path)
            self._suggest_name(Path(path))

    def _pick_folder(self) -> None:
        path = QFileDialog.getExistingDirectory(
            self, "Chọn thư mục Zalo hoặc thư mục sao lưu iTunes")
        if path:
            self.source_edit.setText(path)
            self._suggest_name(Path(path))

    def _show_error(self, message: str) -> None:
        self.error.setText(message)
        self.error.setVisible(True)

    def _accept(self) -> None:
        if not self.edit_name.text().strip():
            self._show_error("Tên hồ sơ không được để trống.")
            self.edit_name.setFocus()
            return
        text = self.source_edit.text().strip()
        if not text:
            self._show_error("Vui lòng chọn nguồn bằng chứng.")
            self.source_edit.setFocus()
            return
        if not Path(text).exists():
            self._show_error("Không tìm thấy nguồn bằng chứng: " + text)
            self.source_edit.setFocus()
            return
        self.error.setVisible(False)
        self.accept()
