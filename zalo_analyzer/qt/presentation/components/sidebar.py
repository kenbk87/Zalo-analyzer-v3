"""Sidebar: thanh điều hướng bên trái, có thể thu gọn/mở rộng."""
from __future__ import annotations

from dataclasses import dataclass

from PySide6.QtCore import (QEasingCurve, QPropertyAnimation, QSize, Qt,
                            Signal)
from PySide6.QtGui import QFont
from PySide6.QtWidgets import (QButtonGroup, QFrame, QHBoxLayout, QLabel,
                                QPushButton, QScrollArea, QVBoxLayout, QWidget)

from ..theme.icons import make_icon
from ..theme.tokens import COLOR, FONT_FAMILY, FONT_SIZE, current_theme


def _c(key: str) -> str:
    return COLOR[current_theme()][key]


@dataclass(frozen=True)
class SidebarItem:
    """Một mục trong sidebar."""
    key: str
    label: str
    icon: str = ""
    group: str = ""


class Sidebar(QFrame):
    """Sidebar có thể thu gọn/mở rộng. Phát tín hiệu khi chọn item."""

    itemSelected = Signal(str)   # key
    toggleRequested = Signal()

    COLLAPSED_WIDTH = 64
    EXPANDED_WIDTH = 220

    def __init__(self, items: list[SidebarItem],
                 initial_key: str = "",
                 parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setObjectName("Sidebar")
        self.setFixedWidth(self.EXPANDED_WIDTH)
        self._items = items
        self._buttons: dict[str, QPushButton] = {}
        self._group_labels: dict[str, QLabel] = {}
        self._expanded = True

        layout = QVBoxLayout(self)
        layout.setContentsMargins(8, 8, 8, 8)
        layout.setSpacing(4)

        # header
        header = QFrame()
        header.setObjectName("SidebarHeader")
        h_layout = QHBoxLayout(header)
        h_layout.setContentsMargins(8, 4, 4, 4)
        h_layout.setSpacing(8)
        self.title_lbl = QLabel("Zalo Analyzer")
        self.title_lbl.setObjectName("SidebarTitle")
        self.subtitle_lbl = QLabel("v3.0 — Pháp y số")
        self.subtitle_lbl.setObjectName("SidebarSubtitle")
        title_box = QVBoxLayout()
        title_box.setSpacing(0)
        title_box.addWidget(self.title_lbl)
        title_box.addWidget(self.subtitle_lbl)
        self._title_box = title_box
        self._title_widget = QWidget()
        self._title_widget.setLayout(title_box)
        h_layout.addWidget(self._title_widget, 1)
        self.toggle_btn = QPushButton()
        self.toggle_btn.setObjectName("SidebarToggle")
        self.toggle_btn.setIcon(make_icon("menu"))
        self.toggle_btn.setIconSize(QSize(18, 18))
        self.toggle_btn.setFixedSize(32, 32)
        self.toggle_btn.clicked.connect(self._toggle)
        h_layout.addWidget(self.toggle_btn)
        layout.addWidget(header)

        # scroll area
        self.scroll = QScrollArea()
        self.scroll.setWidgetResizable(True)
        self.scroll.setFrameShape(QFrame.NoFrame)
        self.scroll_inner = QWidget()
        self.scroll_layout = QVBoxLayout(self.scroll_inner)
        self.scroll_layout.setContentsMargins(0, 8, 0, 8)
        self.scroll_layout.setSpacing(4)
        self.scroll.setWidget(self.scroll_inner)
        layout.addWidget(self.scroll, 1)

        # group các item
        self._button_group = QButtonGroup(self)
        self._button_group.setExclusive(True)
        self._render_items()

        if initial_key:
            self.select(initial_key)

    # ---------------------------------------------------------- public
    def items(self) -> list[SidebarItem]:
        return list(self._items)

    def select(self, key: str) -> None:
        btn = self._buttons.get(key)
        if btn:
            btn.setChecked(True)
            self.itemSelected.emit(key)

    def selected_key(self) -> str:
        for k, b in self._buttons.items():
            if b.isChecked():
                return k
        return ""

    # ---------------------------------------------------------- internal
    def _render_items(self) -> None:
        # xóa cũ
        for w in list(self._buttons.values()):
            self._button_group.removeButton(w)
            w.setParent(None)
            w.deleteLater()
        self._buttons.clear()
        for w in list(self._group_labels.values()):
            w.setParent(None)
            w.deleteLater()
        self._group_labels.clear()
        # xóa stretch cũ
        while self.scroll_layout.count():
            item = self.scroll_layout.takeAt(0)
            if item.widget():
                item.widget().deleteLater()
        # nhóm theo group, giữ nguyên thứ tự xuất hiện
        seen_groups: list[str] = []
        grouped: dict[str, list[SidebarItem]] = {}
        for it in self._items:
            gr = it.group or ""
            if gr not in seen_groups:
                seen_groups.append(gr)
                grouped[gr] = []
            grouped[gr].append(it)
        for gr in seen_groups:
            if gr:
                lbl = QLabel(gr.upper())
                lbl.setObjectName("SidebarGroup")
                self.scroll_layout.addWidget(lbl)
                self._group_labels[gr] = lbl
            for it in grouped[gr]:
                btn = QPushButton(it.label)
                btn.setObjectName("SidebarItem")
                btn.setCheckable(True)
                btn.setCursor(Qt.PointingHandCursor)
                if it.icon:
                    btn.setIcon(make_icon(it.icon))
                    btn.setIconSize(QSize(16, 16))
                btn.setMinimumHeight(36)
                btn.clicked.connect(lambda _=False, k=it.key: self.itemSelected.emit(k))
                self._buttons[it.key] = btn
                self._button_group.addButton(btn)
                self.scroll_layout.addWidget(btn)
        self.scroll_layout.addStretch(1)

        self._apply_collapsed_state()
        self.scroll_layout.addStretch(1)

    def toggle(self) -> None:
        """Thu gọn / mở rộng thanh điều hướng."""
        self._toggle()

    def is_collapsed(self) -> bool:
        return not self._expanded

    def _toggle(self) -> None:
        self._expanded = not self._expanded
        anim = QPropertyAnimation(self, b"minimumWidth")
        anim.setDuration(180)
        anim.setStartValue(self.width())
        anim.setEndValue(self.EXPANDED_WIDTH if self._expanded else self.COLLAPSED_WIDTH)
        anim.setEasingCurve(QEasingCurve.InOutCubic)
        anim.start()
        anim2 = QPropertyAnimation(self, b"maximumWidth")
        anim2.setDuration(180)
        anim2.setStartValue(self.width())
        anim2.setEndValue(self.EXPANDED_WIDTH if self._expanded else self.COLLAPSED_WIDTH)
        anim2.setEasingCurve(QEasingCurve.InOutCubic)
        anim2.start()
        self._apply_collapsed_state()

    def _apply_collapsed_state(self) -> None:
        show_label = self.width() > (self.COLLAPSED_WIDTH + 30)
        self._title_widget.setVisible(show_label)
        for gr in self._group_labels.values():
            gr.setVisible(show_label)
        for k, btn in self._buttons.items():
            item = next((i for i in self._items if i.key == k), None)
            if not item:
                continue
            btn.setText(item.label if show_label else "")
