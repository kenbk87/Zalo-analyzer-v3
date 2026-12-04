"""CloseCaseDialog: nhập lý do đóng và tuỳ chọn khoá sửa."""
from __future__ import annotations

from PySide6.QtWidgets import (QCheckBox, QDialog, QFormLayout, QHBoxLayout,
                               QLabel, QPlainTextEdit, QPushButton, QVBoxLayout,
                               QWidget)


class CloseCaseDialog(QDialog):
    """Lý do đóng là bắt buộc; dữ liệu bằng chứng vẫn được giữ nguyên."""

    def __init__(self, case_name: str, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setWindowTitle("Đóng hồ sơ")
        self.setMinimumWidth(520)
        self.setObjectName("PageRoot")

        layout = QVBoxLayout(self)
        layout.setContentsMargins(20, 18, 20, 18)
        layout.setSpacing(12)

        title = QLabel("Đóng hồ sơ")
        title.setObjectName("PageTitle")
        layout.addWidget(title)
        hint = QLabel(
            "Hồ sơ sẽ chuyển sang trạng thái Đã đóng. Toàn bộ dữ liệu, ảnh "
            "bằng chứng và báo cáo vẫn được giữ nguyên; có thể mở lại bất cứ lúc nào.")
        hint.setObjectName("PageSubtitle")
        hint.setWordWrap(True)
        layout.addWidget(hint)

        form = QFormLayout()
        form.setSpacing(8)
        self.reason = QPlainTextEdit()
        self.reason.setPlaceholderText(
            "Ví dụ: Đã hoàn tất giám định và bàn giao kết luận cho cơ quan yêu cầu.")
        self.reason.setMinimumHeight(110)
        self.reason.setTabChangesFocus(True)
        form.addRow("Lý do đóng *", self.reason)
        self.lock_edit = QCheckBox("Khoá sửa thông tin hồ sơ cho tới khi mở lại")
        self.lock_edit.setToolTip(
            "Chỉ khoá phần mô tả (tên, số hồ sơ, ghi chú…); không đụng dữ liệu bằng chứng.")
        form.addRow("", self.lock_edit)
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
        self.btn_ok = QPushButton("Đóng hồ sơ")
        self.btn_ok.setObjectName("PrimaryButton")
        self.btn_ok.clicked.connect(self._accept)
        buttons.addWidget(self.btn_cancel)
        buttons.addWidget(self.btn_ok)
        layout.addLayout(buttons)

        self.reason.setFocus()

    def values(self) -> dict:
        return {"reason": self.reason.toPlainText().strip(),
                "lock_edit": self.lock_edit.isChecked()}

    def _accept(self) -> None:
        if not self.reason.toPlainText().strip():
            self.error.setText("Vui lòng nhập lý do đóng hồ sơ.")
            self.error.setVisible(True)
            self.reason.setFocus()
            return
        self.error.setVisible(False)
        self.accept()
