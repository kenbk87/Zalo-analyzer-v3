"""QSS light/dark cho toàn bộ ứng dụng.

QSS viết dạng f-string thay thế biến từ tokens (màu, font, kích thước).
Style đồng nhất cho mọi nút, ô nhập, bảng, panel theo yêu cầu (bo góc,
hover, focus).
"""
from __future__ import annotations

from pathlib import Path

from .tokens import (BORDER_RADIUS, COLOR, FONT_FAMILY, FONT_SIZE, MONO_FAMILY,
                     PADDING, SPACING, Theme)


def _tpl(theme: str) -> dict:
    c = COLOR[theme]
    return dict(
        **c,
        FONT_FAMILY=FONT_FAMILY,
        MONO_FAMILY=MONO_FAMILY,
        XS=FONT_SIZE["xs"], SM=FONT_SIZE["sm"], BASE=FONT_SIZE["base"],
        MD=FONT_SIZE["md"], LG=FONT_SIZE["lg"], XL=FONT_SIZE["xl"],
        XXL=FONT_SIZE["xxl"], DISPLAY=FONT_SIZE["xxl"],
        SXXS=SPACING["xxs"], SXS=SPACING["xs"], SSM=SPACING["sm"],
        SMD=SPACING["md"], SLG=SPACING["lg"], SXL=SPACING["xl"],
        PXS=PADDING["xs"], PSM=PADDING["sm"], PMD=PADDING["md"],
        PSS=PADDING["sm"],
        RSM=BORDER_RADIUS["sm"], RMD=BORDER_RADIUS["md"],
        RLG=BORDER_RADIUS["lg"], RXL=BORDER_RADIUS["xl"], RPILL=BORDER_RADIUS["pill"],
        CHECK_ICON=(Path(__file__).parent / "assets" / "check.svg").as_posix(),
        ARROW_UP=(Path(__file__).parent / "assets" / "arrow_up.svg").as_posix(),
        ARROW_DOWN=(Path(__file__).parent / "assets" / "arrow_down.svg").as_posix(),
    )


def build_qss(theme: str = "light") -> str:
    """Sinh QSS theo theme. Theme = 'light' | 'dark'."""
    theme = (theme or Theme.LIGHT.value).lower()
    if theme not in COLOR:
        theme = Theme.LIGHT.value
    t = _tpl(theme)
    return _QSS.format(**t)


_QSS = """
/* -------- base -------- */
QWidget {{
    color: {text};
    font-family: {FONT_FAMILY};
    font-size: {BASE}px;
    selection-background-color: {accent};
    selection-color: {text_on_accent};
}}

QMainWindow, QDialog {{
    background: {bg};
}}

/* -------- header -------- */
QFrame#AppHeader {{
    background: {bg_elevated};
    border: none;
    border-bottom: 1px solid {border};
}}
QLabel#AppTitle {{
    font-size: {LG}px;
    font-weight: 600;
    color: {text};
}}
QLabel#AppBreadcrumb {{
    color: {text_muted};
    font-size: {SM}px;
}}
QLabel {{
    background: transparent;
    color: {text};
}}
QPushButton#HeaderButton {{
    background: transparent;
    border: 1px solid transparent;
    border-radius: {RMD}px;
    padding: {PSM}px {PMD}px;
    color: {text_secondary};
}}
QPushButton#HeaderButton:hover {{
    background: {bg_hover};
    color: {text};
}}
QLineEdit#HeaderSearch {{
    background: {bg_input};
    border: 1px solid {border};
    border-radius: {RMD}px;
    padding: {PSS}px {PMD}px;
    color: {text};
    selection-background-color: {accent_soft};
}}
QLineEdit#HeaderSearch:focus {{
    border: 1px solid {accent};
}}

/* -------- sidebar -------- */
QFrame#Sidebar {{
    background: {bg_sidebar};
    border: none;
    border-right: 1px solid {border};
}}
QFrame#SidebarHeader {{
    background: {bg_sidebar};
    border-bottom: 1px solid {border};
}}
QLabel#SidebarTitle {{
    font-size: {XL}px;
    font-weight: 700;
    color: {accent};
}}
QLabel#SidebarSubtitle {{
    color: {text_muted};
    font-size: {XS}px;
}}
QPushButton#SidebarToggle {{
    background: transparent;
    border: none;
    color: {text_secondary};
    padding: {PSS}px;
    border-radius: {RMD}px;
}}
QPushButton#SidebarToggle:hover {{
    background: {bg_hover};
}}

QPushButton#SidebarItem {{
    text-align: left;
    background: transparent;
    border: none;
    padding: {PSS}px {PMD}px;
    color: {text_secondary};
    border-radius: {RMD}px;
    font-size: {BASE}px;
}}
QPushButton#SidebarItem:hover {{
    background: {bg_hover};
    color: {text};
}}
QPushButton#SidebarItem:checked {{
    background: {accent_soft};
    color: {accent};
    font-weight: 600;
}}
QLabel#SidebarGroup {{
    color: {text_muted};
    font-size: {XS}px;
    padding: {PSS}px {PMD}px;
}}

/* -------- page -------- */
QWidget#PageRoot, QScrollArea, QScrollArea > QWidget > QWidget {{
    background: {bg};
}}
QFrame#Card QScrollArea, QFrame#Panel QScrollArea {{
    background: transparent;
}}
QLabel#PageTitle {{
    font-size: {XXL}px;
    font-weight: 700;
    color: {text};
}}
QLabel#PageSubtitle {{
    color: {text_muted};
    font-size: {SM}px;
}}

/* -------- card -------- */
QFrame#Card {{
    background: {bg_elevated};
    border: 1px solid {border};
    border-radius: {RLG}px;
}}
QFrame#CardHover {{
    background: {bg_elevated};
    border: 1px solid {border};
    border-radius: {RLG}px;
}}
QFrame#CardHover:hover {{
    border: 1px solid {accent};
}}
QLabel#CardTitle {{
    color: {text_secondary};
    font-size: {SM}px;
    font-weight: 500;
}}
QLabel#CardValue {{
    color: {text};
    font-size: {DISPLAY}px;
    font-weight: 700;
}}
QLabel#CardCaption {{
    color: {text_muted};
    font-size: {XS}px;
}}
QLabel#ClockLabel {{
    color: {accent};
    font-size: {MD}px;
    font-weight: 600;
    padding: 2px 0;
}}
QLabel#AvatarBadge {{
    background: {accent_soft};
    color: {accent};
    border: 1px solid {accent};
    border-radius: 19px;
    font-size: {LG}px;
    font-weight: 700;
}}
QRadioButton {{
    color: {text};
    font-size: {MD}px;
    spacing: 8px;
    padding: 2px 4px;
}}

QFrame#Panel {{
    background: {bg_elevated};
    border: 1px solid {border};
    border-radius: {RLG}px;
}}
QLabel#PanelTitle {{
    font-size: {LG}px;
    font-weight: 600;
    color: {text};
}}

QLabel#SectionTitle {{
    font-size: {LG}px;
    font-weight: 600;
    color: {text};
    padding-top: {SM}px;
}}
QLabel#FieldLabel {{
    font-size: {BASE}px;
    font-weight: 600;
    color: {text};
    background: transparent;
}}
QLabel#DialogStatus {{
    font-size: {SM}px;
    color: {text_muted};
    background: transparent;
}}

QLabel#InfoBanner {{
    background: {accent_soft};
    color: {accent};
    border: 1px solid {accent};
    border-radius: {RMD}px;
    padding: {PSS}px {PMD}px;
}}

QLabel#LockHint {{
    color: {warning};
    font-size: {SM}px;
    font-weight: 600;
}}
QPushButton#SmallButton {{
    padding: 1px 8px;
    min-height: 20px;
    font-size: {SM}px;
}}
QPushButton#LengthPreset {{
    padding: 2px 10px;
    min-height: 20px;
    font-size: {SM}px;
}}
QPushButton#LengthPreset:checked {{
    background: {accent_soft};
    border: 1px solid {accent};
    color: {accent};
    font-weight: 600;
}}

/* -------- button -------- */
QPushButton {{
    background: qlineargradient(x1:0, y1:0, x2:0, y2:1,
        stop:0 {bg_elevated}, stop:1 {bg_hover});
    color: {text};
    border: 1px solid {border};
    border-radius: {RMD}px;
    padding: {PSS}px {PMD}px;
    min-height: 24px;
    font-size: {BASE}px;
}}
QPushButton:hover {{
    background: {bg_hover};
    border: 1px solid {accent};
}}
QPushButton:pressed {{
    background: {bg_selected};
}}
QPushButton:disabled {{
    background: {bg_disabled};
    color: {text_muted};
    border: 1px solid {border};
}}
QPushButton#PrimaryButton {{
    background: {accent};
    color: {text_on_accent};
    border: 1px solid {accent};
    font-weight: 600;
}}
QPushButton#PrimaryButton:hover {{
    background: {accent_hover};
    border: 1px solid {accent_hover};
}}
QPushButton#PrimaryButton:pressed {{
    background: {accent_pressed};
    border: 1px solid {accent_pressed};
}}
QPushButton#DangerButton {{
    background: {bg_elevated};
    color: {danger};
    border: 1px solid {danger};
}}
QPushButton#DangerButton:hover {{
    background: {danger};
    color: {text_on_accent};
}}
QPushButton#GhostButton {{
    background: transparent;
    border: 1px solid transparent;
    color: {text_secondary};
}}
QPushButton#GhostButton:hover {{
    background: {bg_hover};
    color: {text};
}}
QPushButton#IconButton {{
    background: transparent;
    border: 1px solid transparent;
    padding: {PSS}px;
    border-radius: {RMD}px;
    color: {text_secondary};
    min-height: 0;
}}
QPushButton#IconButton:hover {{
    background: {bg_hover};
    color: {text};
}}

/* -------- input -------- */
QLineEdit, QComboBox, QSpinBox, QDoubleSpinBox, QTextEdit, QPlainTextEdit {{
    background: {bg_input};
    color: {text};
    border: 1px solid {border};
    border-radius: {RMD}px;
    padding: {PSS}px {PMD}px;
    selection-background-color: {accent_soft};
}}
QLineEdit:focus, QComboBox:focus, QSpinBox:focus, QDoubleSpinBox:focus,
QTextEdit:focus, QPlainTextEdit:focus {{
    border: 1px solid {accent};
}}
QLineEdit:disabled, QComboBox:disabled {{
    background: {bg_disabled};
    color: {text_muted};
}}
QSpinBox, QDoubleSpinBox {{
    padding-right: 26px;
}}
QSpinBox::up-button, QDoubleSpinBox::up-button {{
    subcontrol-origin: border;
    subcontrol-position: top right;
    width: 18px;
    border: none;
    border-left: 1px solid {border};
    border-top-right-radius: {RMD}px;
    background: {bg_elevated};
}}
QSpinBox::down-button, QDoubleSpinBox::down-button {{
    subcontrol-origin: border;
    subcontrol-position: bottom right;
    width: 18px;
    border: none;
    border-left: 1px solid {border};
    border-bottom-right-radius: {RMD}px;
    background: {bg_elevated};
}}
QSpinBox::up-button:hover, QDoubleSpinBox::up-button:hover,
QSpinBox::down-button:hover, QDoubleSpinBox::down-button:hover {{
    background: {accent_soft};
}}
QSpinBox::up-arrow, QDoubleSpinBox::up-arrow {{
    image: url("{ARROW_UP}");
    width: 8px;
    height: 8px;
}}
QSpinBox::down-arrow, QDoubleSpinBox::down-arrow {{
    image: url("{ARROW_DOWN}");
    width: 8px;
    height: 8px;
}}
QComboBox::drop-down {{
    border: none;
    width: 18px;
}}
QComboBox QAbstractItemView {{
    background: {bg_elevated};
    border: 1px solid {border};
    selection-background-color: {accent_soft};
    selection-color: {text};
    outline: 0;
}}

/* -------- checkbox / radio -------- */
QCheckBox, QRadioButton {{
    color: {text};
    spacing: {PSS}px;
}}
QCheckBox::indicator, QRadioButton::indicator {{
    width: 18px; height: 18px;
    border: 2px solid {border_strong};
    border-radius: {RSM}px;
    background: {bg_input};
}}
QCheckBox::indicator:hover, QRadioButton::indicator:hover {{
    border: 2px solid {accent};
    background: {accent_soft};
}}
QCheckBox::indicator:checked {{
    background: {accent};
    border: 2px solid {accent};
    image: url("{CHECK_ICON}");
}}
QCheckBox::indicator:checked:hover {{
    background: {accent_hover};
    border: 2px solid {accent_hover};
}}
QRadioButton::indicator:checked {{
    background: {accent};
    border: 2px solid {accent};
}}

/* -------- table -------- */
QTableWidget, QTableView, QTreeWidget, QTreeView, QListWidget, QListView {{
    background: {bg_elevated};
    color: {text};
    alternate-background-color: {bg_hover};
    border: 1px solid {border};
    border-radius: {RMD}px;
    gridline-color: {border};
    selection-background-color: {accent_soft};
    selection-color: {text};
    outline: 0;
}}
QHeaderView::section {{
    background: {bg_sidebar};
    color: {text_secondary};
    padding: {PSS}px {PMD}px;
    border: none;
    border-right: 1px solid {border};
    border-bottom: 1px solid {border};
    font-weight: 600;
    font-size: {SM}px;
}}
QHeaderView::section:hover {{
    background: {bg_hover};
    color: {text};
}}
QHeaderView::section:last {{
    border-right: none;
}}
QTableCornerButton::section {{
    background: {bg_sidebar};
    border: none;
}}
QTableWidget::item, QTableView::item, QListWidget::item, QTreeWidget::item {{
    padding: {PSS}px {PXS}px;
    border-bottom: 1px solid {border};
}}
QTableWidget::item:hover, QTableView::item:hover, QListWidget::item:hover {{
    background: {bg_hover};
}}
QTableWidget::item:selected, QTableView::item:selected,
QListWidget::item:selected, QTreeWidget::item:selected {{
    background: {accent_soft};
    color: {text};
}}
/* -------- progress / status -------- */
QProgressBar {{
    background: {bg_input};
    color: {text};
    border: 1px solid {border};
    border-radius: {RMD}px;
    text-align: center;
    min-height: 14px;
}}
QProgressBar::chunk {{
    background: {accent};
    border-radius: {RMD}px;
}}
QLabel#StatusBadge {{
    background: {accent_soft};
    color: {accent};
    padding: 2px 8px;
    border-radius: {RPILL}px;
    font-size: {XS}px;
    font-weight: 600;
}}
QLabel#StatusSuccess {{ background: rgba(22,163,74,0.16); color: {success}; }}
QLabel#StatusWarning {{ background: rgba(217,119,6,0.16); color: {warning}; }}
QLabel#StatusDanger  {{ background: rgba(220,38,38,0.16); color: {danger}; }}
QLabel#StatusMuted   {{ background: {bg_hover}; color: {text_muted}; }}

/* -------- scrollbar -------- */
QScrollBar:vertical {{
    background: transparent;
    width: 10px;
    margin: 0;
}}
QScrollBar::handle:vertical {{
    background: {border_strong};
    border-radius: {RPILL}px;
    min-height: 24px;
}}
QScrollBar::handle:vertical:hover {{ background: {text_muted}; }}
QScrollBar::add-line:vertical, QScrollBar::sub-line:vertical {{ height: 0; }}
QScrollBar:horizontal {{
    background: transparent;
    height: 10px;
}}
QScrollBar::handle:horizontal {{
    background: {border_strong};
    border-radius: {RPILL}px;
    min-width: 24px;
}}
QScrollBar::handle:horizontal:hover {{ background: {text_muted}; }}
QScrollBar::add-line:horizontal, QScrollBar::sub-line:horizontal {{ width: 0; }}

/* -------- tabs -------- */
QTabWidget::pane {{
    border: 1px solid {border};
    border-radius: {RMD}px;
    background: {bg_elevated};
}}
QTabBar::tab {{
    background: transparent;
    color: {text_secondary};
    padding: {PSS}px {PMD}px;
    border: 1px solid transparent;
    border-bottom: 2px solid transparent;
}}
QTabBar::tab:hover {{ color: {text}; }}
QTabBar::tab:selected {{
    color: {accent};
    border-bottom: 2px solid {accent};
}}

/* -------- menu -------- */
QMenu {{
    background: {bg_elevated};
    border: 1px solid {border};
    border-radius: {RMD}px;
    padding: {PSS}px;
}}
QMenu::item {{
    padding: {PSS}px {PMD}px;
    border-radius: {RSM}px;
}}
QMenu::item:selected {{ background: {accent_soft}; color: {accent}; }}
QMenu::separator {{
    height: 1px;
    background: {border};
    margin: {PSS}px 0;
}}

/* -------- tooltip -------- */
QToolTip {{
    background: {bg_elevated};
    color: {text};
    border: 1px solid {border};
    border-radius: {RMD}px;
    padding: {PSS}px {PMD}px;
}}

/* -------- toast -------- */
QFrame#Toast {{
    background: {bg_elevated};
    border: 1px solid {border};
    border-radius: {RLG}px;
}}
QFrame#ToastSuccess {{ border: 1px solid {success}; }}
QFrame#ToastWarning {{ border: 1px solid {warning}; }}
QFrame#ToastDanger  {{ border: 1px solid {danger}; }}
"""
