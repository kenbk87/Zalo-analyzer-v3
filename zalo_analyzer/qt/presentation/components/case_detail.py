"""CaseDetailPanel: panel chi tiết hồ sơ có vùng cuộn và thanh hành động.

Panel chỉ hiển thị dữ liệu và phát signal; trang CasesPage quyết định mở hồ sơ
hay xác nhận xóa. Nhờ vậy phần chi tiết tách khỏi logic danh sách, dễ mở rộng
(thêm trường, hành động) mà không làm phình trang.
"""
from __future__ import annotations

from pathlib import Path

from PySide6.QtCore import Qt, Signal
from PySide6.QtGui import QColor, QPainter, QPixmap
from PySide6.QtWidgets import (
    QFrame,
    QHBoxLayout,
    QLabel,
    QLayout,
    QPushButton,
    QScrollArea,
    QSizePolicy,
    QVBoxLayout,
    QWidget,
)

from ...domain.entities import CaseSummary
from ..theme.tokens import color
from .cards import Panel
from .inputs import TagChip

__all__ = ["CaseDetailPanel", "ElidedLabel", "fmt_int"]


def fmt_int(n: int) -> str:
    return f"{n:,}".replace(",", ".")


class ElidedLabel(QLabel):
    """Nhãn một dòng, tự rút gọn giữa chuỗi khi panel hẹp.

    Dùng cho tên tệp/đường dẫn dài không có khoảng trắng: không đẩy panel
    rộng ra ngoài hay cắt mất phần đuôi quan trọng. Toàn văn nằm ở tooltip.
    """

    def __init__(self, text: str = "", parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._full_text = ""
        self.setMinimumWidth(0)
        self.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Preferred)
        self.setTextInteractionFlags(Qt.TextSelectableByMouse)
        self.setText(text)

    def setText(self, text: str) -> None:  # noqa: N802 - API Qt
        self._full_text = str(text or "")
        self.setToolTip(self._full_text)
        self._apply_elide()

    def resizeEvent(self, event) -> None:  # noqa: N802 - API Qt
        super().resizeEvent(event)
        self._apply_elide()

    def _apply_elide(self) -> None:
        width = max(0, self.width() - 2)
        if width <= 0:
            QLabel.setText(self, self._full_text)
            return
        shown = self.fontMetrics().elidedText(
            self._full_text, Qt.ElideMiddle, width)
        QLabel.setText(self, shown)


class _ImagePreview(QWidget):
    """Khung xem ảnh mẫu lớn, tự co giãn theo bề rộng panel chi tiết."""

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._pixmap = QPixmap()
        self.setMinimumWidth(0)
        self.setFixedHeight(270)
        self.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)
        self.setObjectName("CaseImagePreview")

    def set_image(self, data: bytes) -> None:
        self._pixmap = QPixmap()
        if data:
            self._pixmap.loadFromData(bytes(data))
        self.update()

    @property
    def has_image(self) -> bool:
        return not self._pixmap.isNull()

    def paintEvent(self, event) -> None:  # noqa: N802 - API Qt
        super().paintEvent(event)
        painter = QPainter(self)
        painter.setRenderHint(QPainter.SmoothPixmapTransform, True)
        painter.setPen(QColor(color("border")))
        painter.setBrush(QColor(color("bg_elevated")))
        painter.drawRoundedRect(self.rect().adjusted(0, 0, -1, -1), 10, 10)
        if self._pixmap.isNull():
            painter.setPen(QColor(color("text_muted")))
            painter.drawText(self.rect(), Qt.AlignCenter,
                             "Không xem được ảnh mẫu")
            return
        scaled = self._pixmap.scaled(
            self.size(), Qt.KeepAspectRatio, Qt.SmoothTransformation)
        painter.drawPixmap(
            (self.width() - scaled.width()) // 2,
            (self.height() - scaled.height()) // 2, scaled)


class _InfoRow(QFrame):
    """Một cặp nhãn/giá trị trong danh sách mô tả."""

    def __init__(self, label: str, value: str, *, elide: bool = False,
                 tooltip: str = "", parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setMinimumWidth(0)
        self.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Preferred)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(2)
        caption = QLabel(label)
        caption.setObjectName("CardCaption")
        layout.addWidget(caption)
        if elide:
            value_lbl = ElidedLabel(value)
            value_lbl.setToolTip(tooltip or value)
        else:
            value_lbl = QLabel(value)
            value_lbl.setWordWrap(True)
            value_lbl.setMinimumWidth(0)
            value_lbl.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Preferred)
            value_lbl.setTextInteractionFlags(Qt.TextSelectableByMouse)
        value_lbl.setObjectName("CaseDetailValue")
        layout.addWidget(value_lbl)


class CaseDetailPanel(Panel):
    """Panel bên phải tab Hồ sơ: thông tin, mở/đóng/mở lại và xóa hồ sơ."""

    open_requested = Signal(str)
    close_requested = Signal(str)
    reopen_requested = Signal(str)
    edit_requested = Signal(str)
    history_requested = Signal(str)
    delete_requested = Signal(str)

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__("Chi tiết hồ sơ", parent)
        self.setMinimumWidth(280)
        self.setMaximumWidth(380)
        self._case_path = ""
        self._closed = False
        self._preview: _ImagePreview | None = None

        # Vùng thông tin cuộn được: nội dung dài không còn đè lên nút hành động.
        self._scroll = QScrollArea()
        self._scroll.setObjectName("CaseDetailScroll")
        self._scroll.setWidgetResizable(True)
        self._scroll.setFrameShape(QFrame.NoFrame)
        self._scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self._scroll.setVerticalScrollBarPolicy(Qt.ScrollBarAsNeeded)
        self._content = QWidget()
        self._content.setMinimumWidth(0)
        self._content_layout = QVBoxLayout(self._content)
        self._content_layout.setContentsMargins(0, 0, 0, 0)
        self._content_layout.setSpacing(10)
        self._content_layout.setSizeConstraint(QLayout.SetMinimumSize)
        self._scroll.setWidget(self._content)
        self.body_layout.addWidget(self._scroll, 1)

        # Hành động luôn nằm dưới vùng cuộn, không bị nội dung che.
        self._actions = QWidget()
        actions = QVBoxLayout(self._actions)
        actions.setContentsMargins(0, 6, 0, 0)
        actions.setSpacing(8)
        self._btn_open = QPushButton("Mở trong trang Dữ liệu")
        self._btn_open.setObjectName("PrimaryButton")
        self._btn_open.clicked.connect(
            lambda: self.open_requested.emit(self._case_path))
        self._btn_state = QPushButton("Đóng hồ sơ…")
        self._btn_state.setObjectName("GhostButton")
        self._btn_state.setToolTip("Đánh dấu hồ sơ đã hoàn tất; dữ liệu vẫn giữ nguyên để tra cứu và xuất báo cáo.")
        self._btn_state.clicked.connect(self._on_state_clicked)
        self._btn_edit = QPushButton("Sửa thông tin…")
        self._btn_edit.setObjectName("GhostButton")
        self._btn_edit.setToolTip("Đổi tên hồ sơ, bổ sung thông tin vụ việc và ghi chú.")
        self._btn_edit.clicked.connect(
            lambda: self.edit_requested.emit(self._case_path))
        self._btn_history = QPushButton("Lịch sử thay đổi…")
        self._btn_history.setObjectName("GhostButton")
        self._btn_history.setToolTip("Xem toàn bộ mục audit và kiểm tra chuỗi hash của hồ sơ.")
        self._btn_history.clicked.connect(
            lambda: self.history_requested.emit(self._case_path))
        self._btn_delete = QPushButton("Xóa hồ sơ…")
        self._btn_delete.setObjectName("DangerButton")
        self._btn_delete.clicked.connect(
            lambda: self.delete_requested.emit(self._case_path))
        actions.addWidget(self._btn_open)
        actions.addWidget(self._btn_edit)
        actions.addWidget(self._btn_state)
        actions.addWidget(self._btn_history)
        actions.addWidget(self._btn_delete)
        self.body_layout.addWidget(self._actions)

        self.show_placeholder()

    @property
    def case_path(self) -> str:
        return self._case_path

    def show_placeholder(self) -> None:
        self._case_path = ""
        self._closed = False
        self._preview = None
        self._clear_content()
        hint = QLabel("Chọn một hồ sơ ở danh sách bên trái để xem chi tiết.")
        hint.setObjectName("CardCaption")
        hint.setWordWrap(True)
        self._content_layout.addWidget(hint)
        self._content_layout.addStretch(1)
        self._actions.setVisible(False)
        self._scroll.verticalScrollBar().setValue(0)

    def show_case(self, case: CaseSummary, preview: bytes = b"") -> None:
        self._case_path = str(case.case_path)
        self._preview = None
        self._clear_content()

        chip = TagChip(
            case.state_label,
            "muted" if case.is_closed else "success")
        chip_row = QHBoxLayout()
        chip_row.addWidget(chip)
        chip_row.addStretch(1)
        self._content_layout.addLayout(chip_row)

        images = tuple(item for item in (case.sample_images or ())
                       if isinstance(item, dict))
        if images:
            caption_text = "Ảnh mẫu cần giám định"
            if len(images) > 1:
                caption_text += f" (1/{len(images)})"
            caption = QLabel(caption_text)
            caption.setObjectName("CardCaption")
            self._content_layout.addWidget(caption)
            self._preview = _ImagePreview()
            self._preview.set_image(preview)
            self._preview.setToolTip(
                "Ảnh đại diện của hồ sơ — " +
                str(images[0].get("name") or "ảnh mẫu"))
            self._content_layout.addWidget(self._preview)

        for caption, value in (
            ("Tên", case.name),
            ("Nền tảng", case.platform or "—"),
            ("Tin nhắn", fmt_int(case.messages)),
            ("Phục hồi", fmt_int(case.recovered)),
            ("Hội thoại", fmt_int(case.conversations)),
            ("Danh bạ", fmt_int(case.contacts)),
            ("Cuộc gọi", fmt_int(case.calls)),
            ("SHA-256", case.sha256 or "—"),
        ):
            self._content_layout.addWidget(_InfoRow(caption, str(value)))

        details = case.info_rows
        if details:
            caption = QLabel("Thông tin vụ việc")
            caption.setObjectName("CardCaption")
            self._content_layout.addWidget(caption)
            for label, value in details:
                self._content_layout.addWidget(_InfoRow(label, str(value)))

        note = (case.note or "").strip()
        if note:
            caption = QLabel("Ghi chú")
            caption.setObjectName("CardCaption")
            self._content_layout.addWidget(caption)
            self._content_layout.addWidget(_InfoRow("", note))

        name = Path(case.case_path).name
        self._content_layout.addWidget(_InfoRow(
            "Tệp hồ sơ", name, elide=True, tooltip=str(case.case_path)))
        self._content_layout.addStretch(1)

        self._closed = case.is_closed
        self._actions.setVisible(True)
        self._btn_open.setEnabled(True)
        self._btn_edit.setEnabled(True)
        self._btn_state.setEnabled(True)
        self._btn_history.setEnabled(True)
        self._btn_delete.setEnabled(True)
        if self._closed:
            self._btn_state.setText("Mở lại hồ sơ")
            self._btn_state.setToolTip("Đưa hồ sơ trở lại nhóm đang mở; không phân tích lại.")
        else:
            self._btn_state.setText("Đóng hồ sơ…")
            self._btn_state.setToolTip("Đánh dấu hồ sơ đã hoàn tất; dữ liệu vẫn giữ nguyên để tra cứu và xuất báo cáo.")
        if case.edit_locked:
            self._btn_edit.setEnabled(False)
            self._btn_edit.setToolTip("Hồ sơ đang bị khoá sửa. Mở lại hồ sơ trước khi sửa thông tin.")
        else:
            self._btn_edit.setEnabled(True)
            self._btn_edit.setToolTip("Đổi tên hồ sơ, bổ sung thông tin vụ việc và ghi chú.")
        self._scroll.verticalScrollBar().setValue(0)

    def _on_state_clicked(self) -> None:
        if not self._case_path:
            return
        if self._closed:
            self.reopen_requested.emit(self._case_path)
        else:
            self.close_requested.emit(self._case_path)

    # ---------------------------------------------------------- internals
    def _clear_content(self) -> None:
        while self._content_layout.count():
            item = self._content_layout.takeAt(0)
            widget = item.widget()
            if widget is not None:
                widget.setParent(None)
                widget.deleteLater()
            child = item.layout()
            if child is not None:
                self._clear_layout(child)

    @staticmethod
    def _clear_layout(layout) -> None:
        while layout.count():
            item = layout.takeAt(0)
            widget = item.widget()
            if widget is not None:
                widget.setParent(None)
                widget.deleteLater()
            child = item.layout()
            if child is not None:
                CaseDetailPanel._clear_layout(child)
