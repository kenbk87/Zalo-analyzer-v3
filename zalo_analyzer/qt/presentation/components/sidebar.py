"""Sidebar: thanh điều hướng bên trái, thu gọn / mở rộng có hoạt ảnh.

Chỉ một nguồn sự thật duy nhất là ``_expanded``: mọi thay đổi kích thước và
việc ẩn/hiện nhãn đều suy ra từ đó. Bản cũ đặt ``setFixedWidth`` rồi tạo
``QPropertyAnimation`` cục bộ (bị Python thu hồi ngay), nên bấm nút thu gọn
không có tác dụng gì.
"""
from __future__ import annotations

from dataclasses import dataclass

from PySide6.QtCore import QEasingCurve, QParallelAnimationGroup, QPropertyAnimation, QSize, Qt, Signal
from PySide6.QtWidgets import QButtonGroup, QFrame, QHBoxLayout, QLabel, QPushButton, QScrollArea, QVBoxLayout, QWidget

from ..theme.icons import make_icon


@dataclass(frozen=True)
class SidebarItem:
    """Một mục trong sidebar."""

    key: str
    label: str
    icon: str = ""
    group: str = ""


class Sidebar(QFrame):
    """Sidebar thu gọn / mở rộng; phát tín hiệu khi chọn mục hoặc đổi trạng thái."""

    itemSelected = Signal(str)       # key của mục vừa chọn
    collapsedChanged = Signal(bool)  # True khi thanh bên vừa thu gọn

    COLLAPSED_WIDTH = 64
    EXPANDED_WIDTH = 220
    ANIMATION_MS = 180

    def __init__(self, items: list[SidebarItem], initial_key: str = "",
                 parent: QWidget | None = None, *, expanded: bool = True) -> None:
        super().__init__(parent)
        self.setObjectName("Sidebar")
        self._items = list(items)
        self._buttons: dict[str, QPushButton] = {}
        self._group_labels: dict[str, QLabel] = {}
        self._hidden: set[str] = set()
        self._badges: dict[str, int] = {}
        self._expanded = bool(expanded)
        width = self.EXPANDED_WIDTH if self._expanded else self.COLLAPSED_WIDTH
        self.setMinimumWidth(width)
        self.setMaximumWidth(width)

        layout = QVBoxLayout(self)
        layout.setContentsMargins(8, 8, 8, 8)
        layout.setSpacing(4)

        # -------- header: tiêu đề + nút thu gọn
        header = QFrame()
        header.setObjectName("SidebarHeader")
        h_layout = QHBoxLayout(header)
        h_layout.setContentsMargins(8, 4, 4, 4)
        h_layout.setSpacing(8)
        h_layout.insertStretch(0, 0)
        self.title_lbl = QLabel("Zalo Analyzer")
        self.title_lbl.setObjectName("SidebarTitle")
        self.subtitle_lbl = QLabel("v3.0 — Pháp y số")
        self.subtitle_lbl.setObjectName("SidebarSubtitle")
        title_box = QVBoxLayout()
        title_box.setSpacing(0)
        title_box.addWidget(self.title_lbl)
        title_box.addWidget(self.subtitle_lbl)
        self._title_widget = QWidget()
        self._title_widget.setLayout(title_box)
        h_layout.addWidget(self._title_widget, 2)
        self.toggle_btn = QPushButton()
        self.toggle_btn.setObjectName("SidebarToggle")
        self.toggle_btn.setIcon(make_icon("menu"))
        self.toggle_btn.setIconSize(QSize(18, 18))
        self.toggle_btn.setFixedSize(32, 32)
        self.toggle_btn.clicked.connect(self.toggle)
        h_layout.addWidget(self.toggle_btn)
        h_layout.addStretch(0)
        self._header_layout = h_layout
        layout.addWidget(header)

        # -------- danh sách mục (cuộn được)
        self.scroll = QScrollArea()
        self.scroll.setWidgetResizable(True)
        self.scroll.setFrameShape(QFrame.NoFrame)
        self.scroll_inner = QWidget()
        self.scroll_layout = QVBoxLayout(self.scroll_inner)
        self.scroll_layout.setContentsMargins(0, 8, 0, 8)
        self.scroll_layout.setSpacing(4)
        self.scroll.setWidget(self.scroll_inner)
        layout.addWidget(self.scroll, 1)

        self._button_group = QButtonGroup(self)
        self._button_group.setExclusive(True)
        self._render_items()

        self._setup_animation()

        if initial_key:
            self.select(initial_key)

    # ------------------------------------------------------------ public
    def items(self) -> list[SidebarItem]:
        return list(self._items)

    def select(self, key: str) -> None:
        btn = self._buttons.get(key)
        if btn is not None:
            btn.setChecked(True)
        self.itemSelected.emit(key)

    def selected_key(self) -> str:
        for key, btn in self._buttons.items():
            if btn.isChecked():
                return key
        return ""

    def toggle(self) -> None:
        """Thu gọn nếu đang mở rộng, mở rộng nếu đang thu gọn."""
        self.set_expanded(not self._expanded)

    def set_expanded(self, expanded: bool, *, animate: bool = True) -> None:
        """Đặt trạng thái thanh bên; ``animate=False`` để áp dụng tức thì (test)."""
        expanded = bool(expanded)
        changed = expanded != self._expanded
        self._expanded = expanded
        target = self.EXPANDED_WIDTH if expanded else self.COLLAPSED_WIDTH
        self._apply_state()
        self._animation.stop()
        if animate:
            for anim in self._width_anims:
                anim.setStartValue(self.width())
                anim.setEndValue(target)
            self._animation.start()
        else:
            self.setMinimumWidth(target)
            self.setMaximumWidth(target)
        if changed:
            self.collapsedChanged.emit(not expanded)

    def is_collapsed(self) -> bool:
        return not self._expanded

    def set_badge(self, key: str, count: int) -> None:
        """Hiện số thông báo mới (ví dụ tin nhắn chưa đọc) trên một mục."""
        value = max(0, int(count))
        if self._badges.get(key, 0) == value:
            return
        if value:
            self._badges[key] = value
        else:
            self._badges.pop(key, None)
        self._apply_state()

    def badge(self, key: str) -> int:
        return int(self._badges.get(key, 0))

    def set_hidden_items(self, keys: set[str] | list[str] | tuple[str, ...]) -> None:
        """Ẩn các mục không dùng được với vai trò hiện tại (ví dụ trang quản trị)."""
        hidden = set(keys)
        if hidden == self._hidden:
            return
        self._hidden = hidden
        self._apply_state()

    # ----------------------------------------------------------- internal
    def _item(self, key: str) -> SidebarItem | None:
        return next((i for i in self._items if i.key == key), None)

    def _setup_animation(self) -> None:
        # Giữ tham chiếu tới hoạt ảnh: nếu để biến cục bộ, chúng bị thu hồi
        # ngay khi hàm kết thúc và giao diện không bao giờ đổi kích thước.
        self._animation = QParallelAnimationGroup(self)
        self._width_anims: list[QPropertyAnimation] = []
        for prop in (b"minimumWidth", b"maximumWidth"):
            anim = QPropertyAnimation(self, prop, self)
            anim.setDuration(self.ANIMATION_MS)
            anim.setEasingCurve(QEasingCurve.InOutCubic)
            self._animation.addAnimation(anim)
            self._width_anims.append(anim)

    def _render_items(self) -> None:
        for w in list(self._buttons.values()):
            self._button_group.removeButton(w)
            w.setParent(None)
            w.deleteLater()
        self._buttons.clear()
        for w in list(self._group_labels.values()):
            w.setParent(None)
            w.deleteLater()
        self._group_labels.clear()
        while self.scroll_layout.count():
            item = self.scroll_layout.takeAt(0)
            if item.widget() is not None:
                item.widget().deleteLater()

        seen: list[str] = []
        grouped: dict[str, list[SidebarItem]] = {}
        for it in self._items:
            group = it.group or ""
            if group not in seen:
                seen.append(group)
                grouped[group] = []
            grouped[group].append(it)

        for group in seen:
            if group:
                lbl = QLabel(group.upper())
                lbl.setObjectName("SidebarGroup")
                self.scroll_layout.addWidget(lbl)
                self._group_labels[group] = lbl
            for it in grouped[group]:
                btn = QPushButton(it.label)
                btn.setObjectName("SidebarItem")
                btn.setCheckable(True)
                btn.setCursor(Qt.PointingHandCursor)
                if it.icon:
                    btn.setIcon(make_icon(it.icon))
                btn.setIconSize(QSize(16, 16))
                btn.setMinimumHeight(36)
                btn.clicked.connect(
                    lambda _=False, k=it.key: self.itemSelected.emit(k))
                self._buttons[it.key] = btn
                self._button_group.addButton(btn)
                self.scroll_layout.addWidget(btn)
        self.scroll_layout.addStretch(1)
        self._apply_state()

    def _apply_state(self) -> None:
        """Cập nhật nhãn, tooltip, canh lề theo trạng thái hiện tại."""
        expanded = self._expanded
        self._title_widget.setVisible(expanded)
        for group, label in self._group_labels.items():
            has_visible = any(it.group == group and it.key not in self._hidden
                              for it in self._items)
            label.setVisible(expanded and has_visible)
        for key, btn in self._buttons.items():
            item = self._item(key)
            if item is None:
                continue
            btn.setVisible(key not in self._hidden)
            count = self._badges.get(key, 0)
            text = item.label if expanded else ""
            if expanded and count:
                text = f"{item.label}  ({count})"
            btn.setText(text)
            tip = "" if expanded else item.label
            if count:
                tip = (tip or item.label) + f" — {count} tin nhắn mới"
            btn.setToolTip(tip)
            btn.setIconSize(QSize(16, 16) if expanded else QSize(20, 20))
        # Khi thu gọn, tiêu đề ẩn nên dùng hai khoảng trống hai bên để nút
        # hamburger nằm giữa; khi mở rộng, tiêu đề chiếm toàn bộ chỗ trống.
        self._header_layout.setStretch(0, 0 if expanded else 1)
        self._header_layout.setStretch(1, 2 if expanded else 0)
        self._header_layout.setStretch(3, 0 if expanded else 1)
        self.toggle_btn.setToolTip(
            "Ẩn thanh điều hướng (Ctrl+B)" if expanded
            else "Hiện thanh điều hướng (Ctrl+B)")
