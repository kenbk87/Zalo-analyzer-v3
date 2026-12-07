"""RamProcessDialog: bảng tiến trình dựng lại từ ảnh RAM + liên hệ dữ liệu Zalo Desktop trên ổ cứng."""
from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass

from PySide6.QtCore import Qt
from PySide6.QtGui import QGuiApplication
from PySide6.QtWidgets import (
    QAbstractItemView,
    QCheckBox,
    QDialog,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QPushButton,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
    QWidget,
)

from zalo_analyzer.core.evidence.ram_processes import ProcessScan, is_zalo_process
from zalo_analyzer.core.timeutil import format_ms, format_tz
from zalo_analyzer.qt.presentation.components.cards import Panel

HEADERS = ["PID", "PID cha", "Tên tiến trình", "Khởi tạo", "Địa chỉ", "Liên hệ Zalo"]


@dataclass(frozen=True)
class ZaloContext:
    """Dữ liệu Zalo Desktop trên ổ cứng dùng để đối chiếu với tiến trình trong ảnh RAM."""

    accounts: tuple[str, ...] = ()      # UID các tài khoản Zalo thấy trên ổ cứng
    uin: str = ""                       # UIN đã xác thực (nhập tay hoặc dò được)
    uin_from_ram: bool = False          # UIN tìm thấy từ chính ảnh RAM đang mở
    disk_label: str = ""                # tên ảnh/thư mục ổ cứng để hiển thị

    def masked_uin(self) -> str:
        """Chỉ hiện một phần UIN: khóa là vật chứng, không đưa nguyên văn vào bảng/báo cáo."""
        if len(self.uin) <= 8:
            return "…" if self.uin else ""
        return f"{self.uin[:6]}…{self.uin[-2:]}"


def zalo_role(name: str) -> str:
    """Vai trò của một tiến trình trong hệ sinh thái Zalo Desktop."""
    if not is_zalo_process(name):
        return "—"
    value = name.strip().lower()
    if value in ("zalo.exe", "zalopc.exe", "zalo pc.exe"):
        return "Zalo — tiến trình chính"
    return "Zalo — tiến trình phụ"


def build_link_text(scan: ProcessScan, context: ZaloContext | None, tz_hours: float = 7.0) -> str:
    """Đoạn văn nối bảng tiến trình với việc trích xuất/phục hồi dữ liệu Zalo trên ổ cứng."""
    zalo = scan.zalo_processes()
    parts: list[str] = []
    if zalo:
        start = min((proc.created_ms for proc in zalo if proc.created_ms is not None), default=None)
        listed = ", ".join(
            f"{proc.name} (PID {proc.pid}" + (f", cha {proc.ppid}" if proc.ppid > 0 else "") + ")"
            for proc in zalo[:4])
        more = f" cùng {len(zalo) - 4} tiến trình khác" if len(zalo) > 4 else ""
        when = f", phiên bắt đầu lúc {format_ms(start, tz_hours)}" if start is not None else ""
        parts.append(
            f"RAM: còn {len(zalo)} tiến trình Zalo — {listed}{more}{when}. Vùng nhớ của tiến trình còn phiên "
            "đăng nhập (UIN 128 bit) và bộ đệm trang DB đã giải mã, nên đây là nguồn để dò khóa UIN và đối "
            "chiếu với DB Zalo trên ổ cứng.")
    else:
        parts.append(
            "RAM: không còn tiến trình Zalo nào — ảnh này không giữ khóa phiên nên khó dò được UIN từ đây.")
    if context is not None and context.accounts:
        ids = ", ".join(context.accounts[:3]) + ("…" if len(context.accounts) > 3 else "")
        tail = f"DB hội thoại trên ổ cứng: {len(context.accounts)} tài khoản (UID {ids})"
        if context.disk_label:
            tail += f" trong {context.disk_label}"
        parts.append(tail + ".")
        if context.uin:
            how = "tìm trong ảnh RAM" if context.uin_from_ram else "đã xác thực"
            parts.append(
                f"UIN {context.masked_uin()} {how} — khóa này mở được DB của tài khoản trên ổ cứng.")
        elif zalo:
            parts.append(
                "Chưa có UIN nào được xác thực — bấm 'Dò khóa từ ảnh RAM' để lấy UIN từ chính phiên Zalo này "
                "rồi kiểm tra với DB trên ổ cứng.")
    elif context is not None:
        parts.append(
            "Chưa chọn ảnh ổ cứng có ZaloData nên chưa đối chiếu được với DB — việc dò khóa UIN trong RAM "
            "vẫn cần DB mẫu để xác nhận khóa đúng.")
    if context is not None and context.accounts:
        if zalo:
            parts.append(
                "Kết luận: bảng tiến trình xác nhận Zalo đang chạy khi chụp RAM, nên khóa UIN thu từ RAM có cơ "
                "sở kỹ thuật để mở chính DB đã trích xuất từ ổ cứng.")
        else:
            parts.append(
                "Kết luận: với ảnh RAM này, khóa UIN nên tìm từ nguồn khác (pagefile.sys, hiberfil.sys hoặc "
                "ảnh RAM chụp lúc Zalo đang chạy) thay vì dựa vào danh sách tiến trình.")
    return " ".join(parts)


class RamProcessDialog(QDialog):
    """Danh sách tiến trình kèm offset _EPROCESS và phần đối chiếu với dữ liệu Zalo trên ổ cứng."""

    def __init__(self, scan: ProcessScan, image_name: str = "", parent: QWidget | None = None,
                 tz_hours: float = 7.0, *, context: ZaloContext | None = None,
                 on_find_key: Callable[[], None] | None = None) -> None:
        super().__init__(parent)
        self.setWindowTitle("Tiến trình trong ảnh RAM")
        self.resize(980, 620)
        self.setObjectName("PageRoot")
        self._scan = scan
        self._tz_hours = float(tz_hours)
        self._context = context
        self._on_find_key = on_find_key
        self._headers = list(HEADERS)
        self._headers[3] = f"Khởi tạo ({format_tz(self._tz_hours)})"
        self._roles = [zalo_role(proc.name) for proc in scan.processes]

        layout = QVBoxLayout(self)
        layout.setContentsMargins(20, 18, 20, 18)
        layout.setSpacing(10)

        title = QLabel("Tiến trình dựng lại từ ảnh RAM")
        title.setObjectName("PageTitle")
        layout.addWidget(title)
        sub = QLabel(image_name or "")
        sub.setObjectName("PageSubtitle")
        sub.setWordWrap(True)
        layout.addWidget(sub)

        summary = QLabel(
            f"{len(scan.processes)} tiến trình · {scan.tags} pool tag Proc · "
            f"{scan.candidates} đối tượng đọc được"
            + (" · đã chạm giới hạn quét" if scan.truncated else ""))
        summary.setObjectName("CardCaption")
        summary.setWordWrap(True)
        layout.addWidget(summary)
        self.summary = summary

        link = Panel("Liên hệ dữ liệu Zalo trên ổ cứng")
        self.link_lbl = QLabel(build_link_text(scan, context, self._tz_hours))
        self.link_lbl.setObjectName("CardCaption")
        self.link_lbl.setWordWrap(True)
        self.link_lbl.setTextInteractionFlags(Qt.TextSelectableByMouse)
        link.add(self.link_lbl)
        layout.addWidget(link)

        self.table = QTableWidget(len(scan.processes), len(HEADERS), self)
        self.table.setHorizontalHeaderLabels(self._headers)
        self.table.setEditTriggers(QAbstractItemView.NoEditTriggers)
        self.table.setSelectionBehavior(QAbstractItemView.SelectRows)
        self.table.verticalHeader().setVisible(False)
        for column in (0, 1, 3, 4, 5):
            self.table.horizontalHeader().setSectionResizeMode(column, QHeaderView.ResizeToContents)
        self.table.horizontalHeader().setSectionResizeMode(2, QHeaderView.Stretch)
        self.table.setAlternatingRowColors(True)
        for row, proc in enumerate(scan.processes):
            created = format_ms(proc.created_ms, self._tz_hours) if proc.created_ms is not None else "—"
            cells = [str(proc.pid), str(proc.ppid) if proc.ppid >= 0 else "—",
                     proc.name or "—", created, f"0x{proc.offset:x}", self._roles[row]]
            for col, text in enumerate(cells):
                item = QTableWidgetItem(text)
                item.setToolTip(text)
                if is_zalo_process(proc.name):
                    font = item.font()
                    font.setBold(True)
                    item.setFont(font)
                if col < 2 or col >= 4:
                    item.setTextAlignment(Qt.AlignCenter)
                self.table.setItem(row, col, item)
        layout.addWidget(self.table, 1)

        notes = QLabel("\n".join(scan.notes))
        notes.setObjectName("CardCaption")
        notes.setWordWrap(True)
        notes.setTextInteractionFlags(Qt.TextSelectableByMouse)
        layout.addWidget(notes)

        filter_row = QHBoxLayout()
        zalo_count = len(scan.zalo_processes())
        self.chk_zalo = QCheckBox(f"Chỉ hiện {zalo_count} tiến trình Zalo")
        self.chk_zalo.setToolTip("Lọc bảng để đối chiếu nhanh với dữ liệu Zalo trên ổ cứng")
        self.chk_zalo.setEnabled(bool(zalo_count))
        self.chk_zalo.toggled.connect(self._apply_filter)
        self.count_lbl = QLabel(f"Hiện {len(scan.processes)}/{len(scan.processes)} tiến trình")
        self.count_lbl.setObjectName("CardCaption")
        filter_row.addWidget(self.chk_zalo)
        filter_row.addStretch(1)
        filter_row.addWidget(self.count_lbl)
        layout.addLayout(filter_row)

        bar = QHBoxLayout()
        self.btn_find_key = QPushButton("Dò khóa UIN từ ảnh RAM")
        self.btn_find_key.setToolTip(
            "Quét ảnh RAM đang mở để tìm UIN rồi đối chiếu với DB Zalo trên ổ cứng")
        self.btn_find_key.setEnabled(on_find_key is not None)
        self.btn_find_key.clicked.connect(self._find_key)
        bar.addWidget(self.btn_find_key)
        self.btn_copy = QPushButton("Sao chép bảng")
        self.btn_copy.clicked.connect(self._copy)
        self.btn_close = QPushButton("Đóng")
        self.btn_close.setObjectName("PrimaryButton")
        self.btn_close.clicked.connect(self.accept)
        bar.addStretch(1)
        bar.addWidget(self.btn_copy)
        bar.addWidget(self.btn_close)
        layout.addLayout(bar)

    def _apply_filter(self, checked: bool) -> None:
        """Ẩn các dòng không phải Zalo khi bật bộ lọc, để bảng chỉ còn phần liên quan dữ liệu Zalo."""
        shown = 0
        for row, role in enumerate(self._roles):
            hidden = checked and role == "—"
            self.table.setRowHidden(row, hidden)
            shown += 0 if hidden else 1
        self.count_lbl.setText(f"Hiện {shown}/{len(self._roles)} tiến trình")

    def _find_key(self) -> None:
        if self._on_find_key is not None:
            self._on_find_key()
            self.accept()

    def _payload(self) -> str:
        rows = ["\t".join(self._headers)]
        for row, proc in enumerate(self._scan.processes):
            if self.table.isRowHidden(row):
                continue
            created = format_ms(proc.created_ms, self._tz_hours) if proc.created_ms is not None else ""
            rows.append("\t".join([str(proc.pid), str(proc.ppid), proc.name or "—", created,
                                    f"0x{proc.offset:x}", self._roles[row]]))
        return "\n".join(rows)

    def _copy(self) -> None:
        QGuiApplication.clipboard().setText(self._payload())
