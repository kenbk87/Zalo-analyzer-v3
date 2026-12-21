"""DesktopPage: phân tích Zalo Desktop từ ảnh bằng chứng (ổ cứng + RAM).

Luồng giám định thực tế: giám định viên tạo ảnh ổ cứng của máy đã cài Zalo Desktop và
ảnh RAM của máy đó. Trang này chỉ nhận hai ảnh — không bắt chọn từng tệp:
  1. Ảnh ổ cứng: ảnh NTFS thô (.dd/.img/.raw — đọc trực tiếp bảng MFT) hoặc ảnh
     E01/EWF (đọc trực tiếp phân đoạn, không cần ewfexport), thư mục đã trích xuất
     hoặc ảnh nén ZIP/TAR. Phần mềm tự dò ZaloData, tài khoản, DB hội thoại.
  2. Khóa UIN: nhập tay, hoặc dò tự động bằng hai nút "Dò khóa từ ảnh ổ cứng" và
     "Dò khóa từ ảnh RAM"; mọi ứng viên 32 hex được thử giải mã trang đầu DB thật.
  3. Phân tích: parser giải mã DB hội thoại cùng -wal/-journal, phát lại WAL, phục hồi
     bản ghi đã xóa/đã sửa, giải XOR nội dung rồi ghi case DB.
  4. Ảnh RAM: nút "Tái dựng tiến trình…" dò pool tag Proc, tự học offset _EPROCESS
     rồi liệt kê PID, PID cha, tên và giờ khởi tạo của từng tiến trình.

Khóa UIN chỉ nằm trong bộ nhớ của trang này, không vào log, không vào case DB.
"""
from __future__ import annotations

import contextlib
import time
from pathlib import Path
from threading import Thread

from PySide6.QtCore import QObject, QTimer, Signal
from PySide6.QtGui import QFont
from PySide6.QtWidgets import (
    QFileDialog,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QPlainTextEdit,
    QProgressBar,
    QPushButton,
    QVBoxLayout,
    QWidget,
)

from ..components.cards import Panel
from ..job_listener import QtJobListener
from ..theme.icons import make_icon

KEY_STATUS_TEXT = {
    "ok": "Khóa đúng: đã giải mã và khớp toàn vẹn trang đầu CSDL trong ảnh ổ cứng.",
    "wrong": "Khóa không đúng hoặc không phải UIN 32 ký tự hex của tài khoản này.",
    "plain": "CSDL không bật mã hóa; khóa chỉ dùng để giải XOR nội dung tin nhắn.",
    "no_db": "Không thấy DB hội thoại mã hóa trong ảnh ổ cứng để đối chiếu.",
}

# Hộp thoại chỉ hiện các nhóm mẫu của bộ lọc, nên nhóm đầu tiên gom đủ mọi định dạng đọc trực tiếp.
ENCASE_PATTERNS = "*.E01 *.e01 *.Ex01 *.ex01 *.L01 *.l01"        # ảnh EnCase/FTK (E01, Ex01, L01)
RAW_PATTERNS = "*.dd *.img *.raw *.001 *.000 *.vhd"              # ảnh NTFS thô
ARCHIVE_PATTERNS = "*.zip *.tar *.gz"                            # ảnh nén đã trích xuất
DISK_FILTER = (
    "Ảnh ổ cứng (E01, NTFS thô, ảnh nén) "
    f"({ENCASE_PATTERNS} {RAW_PATTERNS} {ARCHIVE_PATTERNS})"
    f";;Ảnh EnCase E01/Ex01/L01 ({ENCASE_PATTERNS})"
    f";;Ảnh NTFS thô ({RAW_PATTERNS})"
    f";;Ảnh nén ({ARCHIVE_PATTERNS})"
    ";;Tất cả tệp (*.*)"
)
RAM_FILTER = "Ảnh RAM (*.raw *.mem *.dmp *.lime *.vmem *.bin *.dump);;Tất cả (*.*)"


def _as_int(value: object, default: int = 0) -> int:
    """Đổi giá trị tín hiệu Qt (có thể được gửi dạng object) sang int an toàn."""
    if isinstance(value, bool):
        return int(value)
    if isinstance(value, (int, float, str, bytes)):
        try:
            return int(value)
        except (TypeError, ValueError):
            return default
    return default


def _percent(done: object, total: object) -> int:
    """Phần trăm tiến độ, kẹp trong 0..100 (offset ảnh RAM vượt int 32 bit)."""
    value, limit = _as_int(done), _as_int(total)
    if limit <= 0:
        return 0
    return max(0, min(100, value * 100 // limit))


def _duration_text(seconds: float) -> str:
    """Thời lượng dễ đọc cho ước lượng thời gian còn lại."""
    minutes = seconds / 60
    if minutes < 1:
        return "dưới 1 phút"
    if minutes < 60:
        return f"~{minutes:.0f} phút"
    hours, rest = divmod(int(round(minutes)), 60)
    return f"~{hours} giờ {rest} phút" if rest else f"~{hours} giờ"


def _progress_text(done: object, total: object, unit: str) -> str:
    """Chuỗi tiến độ dễ đọc: số ứng viên nhỏ, hoặc GB với ảnh RAM vài chục GB."""
    value, limit = _as_int(done), _as_int(total)
    if limit <= 0:
        return f"{value:,} {unit}"
    if limit >= 10**7:
        return f"{value / 1024 ** 3:,.2f}/{limit / 1024 ** 3:,.2f} GB ({_percent(value, limit)}%)"
    return f"{value:,}/{limit:,} {unit} ({_percent(value, limit)}%)"


class _KeySignals(QObject):
    """Tín hiệu từ luồng nền (dò ảnh, kiểm tra/dò khóa) về giao diện."""

    inspected = Signal(int, object, object)     # (token, mô tả ảnh, lỗi)
    checked = Signal(int, str, object)          # (token, trạng thái, lỗi)
    found = Signal(int, object, object)         # (token, KeySearchResult, lỗi)
    processes = Signal(int, object, object)     # (token, ProcessScan, lỗi)
    progress = Signal(int, object, object)      # (token, đã thử, tổng) — object vì ảnh RAM > 2 GB
    scan_progress = Signal(int, object, object, str)  # (token, byte đã đọc, ứng viên, tệp đang đọc)
    proc_progress = Signal(int, object, object)  # (token, đã quét, tổng byte)


class DesktopPage(QWidget):
    """Trang riêng cho Zalo Desktop: ảnh bằng chứng, khóa UIN và phân tích."""

    analyze_completed = Signal(str)   # case_path

    # MainWindow gán hàm kiểm tra quyền theo vai trò; None = không chặn (test).
    require_permission = None

    def __init__(self, ctx, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setObjectName("PageRoot")
        self._ctx = ctx
        self._disk_path: Path | None = None
        self._disk_ok = False
        self._ram_path: Path | None = None
        self._key_ok = False
        self._inspect_token = 0
        self._key_token = 0
        self._find_token = 0
        self._find_inflight = False
        self._ram_proc_token = 0
        self._ram_proc_inflight = False
        self._last_scan = None
        self._accounts: list[str] = []          # UID tài khoản Zalo thấy trên ổ cứng (để đối chiếu)
        self._uin_key = ""                      # UIN đã xác thực, dùng cho phần liên hệ với ảnh RAM
        self._uin_from_ram = False
        self._stop_find = False
        self._find_started = 0.0            # mốc bắt đầu dò để ước lượng thời gian còn lại
        self._scan_total = 0                # tổng byte của nguồn đang quét (ảnh RAM); 0 = chưa biết
        self._busy = False
        self._job_id: int | None = None
        self._started_at = 0.0
        self._last_status = ""
        self._buffer_log: list[str] = []
        self._signals = _KeySignals(self)
        self._signals.inspected.connect(self._on_inspected)
        self._signals.checked.connect(self._on_checked)
        self._signals.found.connect(self._on_found)
        self._signals.processes.connect(self._on_ram_processes)
        self._signals.proc_progress.connect(self._on_proc_progress)
        self._signals.progress.connect(self._on_find_progress)
        self._signals.scan_progress.connect(self._on_scan_progress)
        self._listener = QtJobListener(self)
        self._listener.event.connect(self._on_event)
        self._timer = QTimer(self)
        self._timer.setInterval(1000)
        self._timer.timeout.connect(self._tick_clock)

        layout = QVBoxLayout(self)
        layout.setContentsMargins(24, 20, 24, 20)
        layout.setSpacing(16)

        title = QLabel("Zalo Desktop (PC)")
        title.setObjectName("PageTitle")
        sub = QLabel(
            "Giám định Zalo Desktop từ ảnh ổ cứng và ảnh RAM: CSDL hội thoại được SQLCipher 4 mã hóa bằng khóa "
            "UIN, nội dung tin nhắn lại XOR với chính khóa đó. Chỉ cần trỏ tới ảnh — phần mềm tự dò ZaloData, "
            "tự dò khóa UIN rồi phân tích; tệp gốc không bị ghi đè.")
        sub.setObjectName("PageSubtitle")
        sub.setWordWrap(True)
        layout.addWidget(title)
        layout.addWidget(sub)

        layout.addWidget(self._build_evidence_panel())
        layout.addWidget(self._build_key_panel())
        layout.addWidget(self._build_analysis_panel(), 1)

    # ------------------------------------------------------------- dựng UI
    def _build_evidence_panel(self) -> Panel:
        panel = Panel("1. Ảnh bằng chứng")
        disk_row = QHBoxLayout()
        self.disk_edit = QLineEdit()
        self.disk_edit.setPlaceholderText("Ảnh ổ cứng (.dd/.img/.raw), thư mục đã trích xuất hoặc ảnh nén ZIP/TAR…")
        self.disk_edit.textChanged.connect(self._on_disk_changed)
        self.btn_disk_file = QPushButton("Chọn ảnh…")
        self.btn_disk_file.clicked.connect(self._pick_disk_file)
        self.btn_disk_dir = QPushButton("Chọn thư mục…")
        self.btn_disk_dir.clicked.connect(self._pick_disk_dir)
        disk_row.addWidget(self.disk_edit, 1)
        disk_row.addWidget(self.btn_disk_file)
        disk_row.addWidget(self.btn_disk_dir)
        panel.body_layout.addLayout(disk_row)
        self.disk_lbl = QLabel("Chưa chọn ảnh ổ cứng.")
        self.disk_lbl.setObjectName("CardCaption")
        self.disk_lbl.setWordWrap(True)
        panel.body_layout.addWidget(self.disk_lbl)
        # Thanh riêng cho bước mở ảnh/dò ZaloData: thanh của phần Phân tích chỉ chạy khi bấm
        # "Bắt đầu phân tích", nhờ vậy mỗi lúc chỉ có một thanh tiến độ chuyển động.
        self.disk_progress = QProgressBar()
        self.disk_progress.setRange(0, 100)
        self.disk_progress.setValue(0)
        self.disk_progress.setFormat("Đang mở ảnh…")
        self.disk_progress.setVisible(False)
        panel.body_layout.addWidget(self.disk_progress)

        ram_row = QHBoxLayout()
        self.ram_edit = QLineEdit()
        self.ram_edit.setPlaceholderText("Ảnh RAM của máy (.raw/.mem/.dmp/.lime) — không bắt buộc…")
        self.ram_edit.textChanged.connect(self._on_ram_changed)
        self.btn_ram_file = QPushButton("Chọn ảnh RAM…")
        self.btn_ram_file.clicked.connect(self._pick_ram_file)
        self.btn_ram_procs = QPushButton("Tái dựng tiến trình…")
        self.btn_ram_procs.setToolTip(
            "Dò pool tag Proc trong ảnh RAM, tự học vị trí trường _EPROCESS rồi dựng lại danh sách "
            "tiến trình (PID, PID cha, giờ khởi tạo, địa chỉ)")
        self.btn_ram_procs.setEnabled(False)
        self.btn_ram_procs.clicked.connect(self._scan_ram_processes)
        ram_row.addWidget(self.ram_edit, 1)
        ram_row.addWidget(self.btn_ram_file)
        ram_row.addWidget(self.btn_ram_procs)
        panel.body_layout.addLayout(ram_row)
        self.ram_lbl = QLabel("Chưa chọn ảnh RAM (không bắt buộc).")
        self.ram_lbl.setObjectName("CardCaption")
        self.ram_lbl.setWordWrap(True)
        panel.body_layout.addWidget(self.ram_lbl)

        proc_row = QHBoxLayout()
        self.proc_progress = QProgressBar()
        self.proc_progress.setRange(0, 100)
        self.proc_progress.setValue(0)
        self.proc_progress.setFormat("Chưa quét ảnh RAM")
        self.proc_progress.setVisible(False)
        self.btn_view_procs = QPushButton("Xem bảng tiến trình…")
        self.btn_view_procs.setToolTip("Mở lại bảng tiến trình đã dựng từ ảnh RAM")
        self.btn_view_procs.setEnabled(False)
        self.btn_view_procs.clicked.connect(self._open_process_dialog)
        proc_row.addWidget(self.proc_progress, 1)
        proc_row.addWidget(self.btn_view_procs)
        panel.body_layout.addLayout(proc_row)

        hint = QLabel(
            "Ảnh NTFS thô và ảnh E01/EWF được đọc trực tiếp (không gắn ổ, không sửa ảnh, không cần chuyển "
            "sang raw). Phần mềm tự dò ZaloData, tài khoản và CSDL hội thoại — không phải chọn từng tệp. "
            "Ảnh RAM giúp tìm UIN nhanh hơn và tái dựng được danh sách tiến trình khi máy vừa chạy Zalo.")
        hint.setObjectName("CardCaption")
        hint.setWordWrap(True)
        panel.body_layout.addWidget(hint)
        return panel

    def _build_key_panel(self) -> Panel:
        panel = Panel("2. Khóa UIN")
        row = QHBoxLayout()
        self.uin_edit = QLineEdit()
        self.uin_edit.setEchoMode(QLineEdit.Password)
        self.uin_edit.setPlaceholderText("32 ký tự hex — khóa UIN của tài khoản Zalo")
        self.uin_edit.textChanged.connect(self._on_key_changed)
        self.btn_show = QPushButton("Hiện")
        self.btn_show.setCheckable(True)
        self.btn_show.toggled.connect(self._toggle_visibility)
        self.btn_check = QPushButton("Kiểm tra khóa")
        self.btn_check.setEnabled(False)
        self.btn_check.clicked.connect(self._check_key)
        row.addWidget(self.uin_edit, 1)
        row.addWidget(self.btn_show)
        row.addWidget(self.btn_check)
        panel.body_layout.addLayout(row)

        find_row = QHBoxLayout()
        self.btn_find_disk = QPushButton("Dò khóa từ ảnh ổ cứng")
        self.btn_find_disk.setToolTip("Tự quét nhật ký, LevelDB, cấu hình, pagefile.sys… trong ảnh ổ cứng")
        self.btn_find_disk.setEnabled(False)
        self.btn_find_disk.clicked.connect(self._find_from_disk)
        self.btn_find_ram = QPushButton("Dò khóa từ ảnh RAM")
        self.btn_find_ram.setToolTip("Quét toàn bộ ảnh RAM (ASCII và UTF-16LE), xác minh bằng DB trong ảnh ổ cứng")
        self.btn_find_ram.setEnabled(False)
        self.btn_find_ram.clicked.connect(self._find_from_ram)
        self.btn_stop_find = QPushButton("Dừng dò")
        self.btn_stop_find.setEnabled(False)
        self.btn_stop_find.clicked.connect(self._stop_finding)
        find_row.addWidget(self.btn_find_disk)
        find_row.addWidget(self.btn_find_ram)
        find_row.addWidget(self.btn_stop_find)
        panel.body_layout.addLayout(find_row)

        self.find_progress = QProgressBar()
        self.find_progress.setRange(0, 100)
        self.find_progress.setValue(0)
        self.find_progress.setFormat("Chưa dò khóa")
        self.find_progress.setVisible(False)
        panel.body_layout.addWidget(self.find_progress)

        self.key_lbl = QLabel("Nhập khóa UIN rồi bấm Kiểm tra khóa, hoặc dò tự động từ ảnh bằng chứng.")
        self.key_lbl.setObjectName("CardCaption")
        self.key_lbl.setWordWrap(True)
        panel.body_layout.addWidget(self.key_lbl)

        hint = QLabel(
            "UIN là 128 bit ngẫu nhiên do máy chủ Zalo cấp: không thể tính từ UID, số điện thoại hay mật khẩu. "
            "Mỗi ứng viên 32 hex chỉ được coi là đúng khi giải mã được trang đầu DB (HMAC + header SQLite). "
            "Khóa chỉ nằm trong bộ nhớ phiên làm việc, không ghi vào nhật ký hay hồ sơ.")
        hint.setObjectName("CardCaption")
        hint.setWordWrap(True)
        panel.body_layout.addWidget(hint)
        return panel

    def _build_analysis_panel(self) -> Panel:
        panel = Panel("3. Phân tích")
        row = QHBoxLayout()
        self.case_edit = QLineEdit()
        self.case_edit.setPlaceholderText("Tên hồ sơ (để trống: lấy tên ảnh/thư mục)")
        self.btn_analyze = QPushButton("Bắt đầu phân tích")
        self.btn_analyze.setObjectName("PrimaryButton")
        self.btn_analyze.setIcon(make_icon("analyze"))
        self.btn_analyze.setEnabled(False)
        self.btn_analyze.clicked.connect(self._start)
        self.btn_cancel = QPushButton("Hủy")
        self.btn_cancel.setEnabled(False)
        self.btn_cancel.clicked.connect(self._cancel)
        row.addWidget(self.case_edit, 1)
        row.addWidget(self.btn_analyze)
        row.addWidget(self.btn_cancel)
        panel.body_layout.addLayout(row)

        status_row = QHBoxLayout()
        self.status_lbl = QLabel("Chờ ảnh bằng chứng và khóa UIN.")
        self.status_lbl.setObjectName("CardCaption")
        self.status_lbl.setWordWrap(True)          # đường dẫn hồ sơ dài: xuống dòng thay vì kéo rộng trang
        self.elapsed_lbl = QLabel("")
        self.elapsed_lbl.setObjectName("CardCaption")
        status_row.addWidget(self.status_lbl, 1)
        status_row.addWidget(self.elapsed_lbl)
        panel.body_layout.addLayout(status_row)

        self.progress = QProgressBar()
        self.progress.setRange(0, 100)
        self.progress.setValue(0)
        panel.body_layout.addWidget(self.progress)

        self.log_view = QPlainTextEdit()
        self.log_view.setReadOnly(True)
        font = QFont("Consolas")
        font.setStyleHint(QFont.Monospace)
        self.log_view.setFont(font)
        self.log_view.setMinimumHeight(160)
        panel.body_layout.addWidget(self.log_view, 1)
        return panel

    # ------------------------------------------------------------- ảnh bằng chứng
    def _pick_disk_file(self) -> None:
        start = str(self._disk_path.parent) if self._disk_path is not None else ""
        path, _ = QFileDialog.getOpenFileName(self, "Chọn ảnh ổ cứng", start, DISK_FILTER)
        if path:
            self.disk_edit.setText(path)

    def _pick_disk_dir(self) -> None:
        path = QFileDialog.getExistingDirectory(self, "Chọn thư mục bằng chứng đã trích xuất")
        if path:
            self.disk_edit.setText(path)

    def _pick_ram_file(self) -> None:
        path, _ = QFileDialog.getOpenFileName(self, "Chọn ảnh RAM", "", RAM_FILTER)
        if path:
            self.ram_edit.setText(path)

    def _on_disk_changed(self) -> None:
        text = self.disk_edit.text().strip()
        self._disk_path = Path(text) if text else None
        self._disk_ok = False
        self._accounts = []
        self._uin_key = ""
        self._uin_from_ram = False
        self._refresh_key_state()          # khóa đã điền sẵn vẫn dùng được, không phải nhập lại
        self._update_buttons()
        if self._disk_path is None:
            self.disk_lbl.setText("Chưa chọn ảnh ổ cứng.")
            self.disk_progress.setVisible(False)
            self._reset_progress()
            return
        if not self._disk_path.exists():
            self.disk_lbl.setText("Không tìm thấy ảnh/thư mục này.")
            self.disk_progress.setVisible(False)
            self._reset_progress()
            return
        self.disk_lbl.setText("Đang dò dữ liệu Zalo Desktop trong ảnh… (mở ảnh lớn có thể mất vài chục giây)")
        self.disk_progress.setRange(0, 0)     # thanh chạy: người dùng thấy máy vẫn đang làm việc
        self.disk_progress.setFormat("Đang mở ảnh và dò DB hội thoại…")
        self.disk_progress.setVisible(True)
        self._inspect_token += 1
        token = self._inspect_token
        target = self._disk_path

        def work() -> None:
            from zalo_analyzer.core.evidence.disk_source import open_evidence

            try:
                with open_evidence(target) as evidence:
                    info = {
                        "describe": evidence.describe(),
                        "databases": evidence.databases,
                        "accounts": list(evidence.accounts),
                    }
            except Exception as exc:  # noqa: BLE001 - báo lỗi qua tín hiệu
                self._signals.inspected.emit(token, None, str(exc))
                return
            self._signals.inspected.emit(token, info, None)

        Thread(target=work, daemon=True, name="desktop-inspect").start()

    def _reset_progress(self) -> None:
        """Trả thanh tiến độ phân tích về trạng thái nghỉ (không đụng tới khi đang chạy)."""
        if self._busy:
            return
        self.progress.setRange(0, 100)
        self.progress.setValue(0)
        self.progress.setFormat("%p%")

    def _on_inspected(self, token: int, info, error) -> None:
        if token != self._inspect_token:
            return
        self.disk_progress.setVisible(False)
        self.disk_progress.setRange(0, 100)
        self.disk_progress.setValue(0)
        if error or not info:
            self._disk_ok = False
            self._accounts = []
            self.disk_lbl.setText("Không đọc được ảnh: " + str(error or "không rõ lỗi"))
        else:
            self._disk_ok = bool(info.get("databases"))
            self._accounts = [str(uid) for uid in info.get("accounts", [])]
            self.disk_lbl.setText(str(info.get("describe", "")))
        self._reset_progress()
        if self._disk_ok and not self.uin_edit.text().strip():
            self.key_lbl.setText("Đã thấy DB hội thoại: nhập UIN, hoặc dò khóa từ ảnh/ảnh RAM.")
        self._refresh_key_state()
        self._update_buttons()

    def _on_ram_changed(self) -> None:
        text = self.ram_edit.text().strip()
        self._ram_path = Path(text) if text else None
        if self._ram_path is None:
            self.ram_lbl.setText("Chưa chọn ảnh RAM (không bắt buộc).")
        elif not self._ram_path.is_file():
            self.ram_lbl.setText("Không tìm thấy tệp ảnh RAM này.")
        else:
            size = self._ram_path.stat().st_size / 1024 ** 3
            self.ram_lbl.setText(
                f"Ảnh RAM: {self._ram_path.name} ({size:,.1f} GB) — bấm Tái dựng tiến trình… để xem "
                "các tiến trình còn dấu vết trong ảnh.")
        self._last_scan = None
        self._uin_from_ram = False
        self.btn_view_procs.setEnabled(False)
        self.proc_progress.setVisible(False)
        self.proc_progress.setValue(0)
        self._update_buttons()

    def _update_buttons(self) -> None:
        disk = self._disk_ok
        ram = self._ram_path is not None and self._ram_path.is_file()
        # Khi đang phân tích cũng khóa các nút dò: mỗi lúc chỉ một thanh tiến độ được chạy.
        running = self._find_inflight or self._ram_proc_inflight or self._busy
        self.btn_check.setEnabled(disk and not running)
        self.btn_find_disk.setEnabled(disk and not running)
        self.btn_find_ram.setEnabled(ram and not running)
        self.btn_ram_procs.setEnabled(ram and not running and not self._ram_proc_inflight)
        self.btn_view_procs.setEnabled(self._last_scan is not None and not running)
        self.btn_stop_find.setEnabled(self._find_inflight or self._ram_proc_inflight)
        self._update_analyze_enabled()

    # ------------------------------------------------------------- khóa
    def _toggle_visibility(self, shown: bool) -> None:
        self.uin_edit.setEchoMode(QLineEdit.Normal if shown else QLineEdit.Password)
        self.btn_show.setText("Ẩn" if shown else "Hiện")

    def _on_key_changed(self) -> None:
        self._uin_key = ""
        self._uin_from_ram = False
        self._refresh_key_state()

    def _refresh_key_state(self) -> None:
        """UIN đúng định dạng là bật được nút phân tích; Kiểm tra khóa chỉ để xác nhận thêm."""
        from zalo_analyzer.core.evidence.desktop_key import is_uin_format

        text = self.uin_edit.text().strip()
        self._key_ok = is_uin_format(text)
        if not text:
            self.key_lbl.setText("Chưa nhập UIN: nhập 32 ký tự hex, hoặc dò khóa từ ảnh.")
        elif not self._key_ok:
            self.key_lbl.setText("UIN phải là chuỗi 32 ký tự hex.")
        else:
            self.key_lbl.setText("UIN đúng định dạng — bấm Kiểm tra khóa để chắc chắn, hoặc phân tích luôn.")
        self._update_analyze_enabled()

    def _update_analyze_enabled(self) -> None:
        self.btn_analyze.setEnabled(self._disk_ok and self._key_ok and not self._busy)

    def _check_key(self) -> None:
        from zalo_analyzer.core.evidence.desktop_key import is_uin_format

        if self._disk_path is None:
            self.key_lbl.setText("Chọn ảnh ổ cứng trước.")
            return
        key = self.uin_edit.text().strip()
        if not is_uin_format(key):
            self.key_lbl.setText("UIN phải là chuỗi 32 ký tự hex.")
            return
        self._key_token += 1
        token = self._key_token
        self.btn_check.setEnabled(False)
        self.key_lbl.setText("Đang kiểm tra khóa trên DB trong ảnh…")
        target = self._disk_path

        def work() -> None:
            from zalo_analyzer.core.evidence.disk_source import open_evidence

            try:
                with open_evidence(target) as evidence:
                    status = evidence.check(key)
            except Exception as exc:  # noqa: BLE001
                self._signals.checked.emit(token, "", str(exc))
                return
            self._signals.checked.emit(token, status, None)

        Thread(target=work, daemon=True, name="desktop-key-check").start()

    def _on_checked(self, token: int, status: str, error) -> None:
        if token != self._key_token:
            return
        self.btn_check.setEnabled(self._disk_path is not None)
        if error:
            self.key_lbl.setText("Không kiểm tra được khóa: " + str(error))
            self._key_ok = False
        else:
            self._key_ok = status in ("ok", "plain")
            self.key_lbl.setText(KEY_STATUS_TEXT.get(status, status))
            if self._key_ok:
                self._uin_key = self.uin_edit.text().strip()
                self._uin_from_ram = False
        self._update_analyze_enabled()

    def _begin_find(self, message: str) -> int | None:
        if self._find_inflight:
            return None
        self._find_inflight = True
        self._stop_find = False
        self._find_token += 1
        self._find_started = time.monotonic()
        self._scan_total = 0
        self.key_lbl.setText(message)
        self.find_progress.setRange(0, 0)              # thanh chạy: chưa biết tổng khi còn quét dữ liệu
        self.find_progress.setFormat("Đang chuẩn bị dò khóa…")
        self.find_progress.setVisible(True)
        self._update_buttons()
        return self._find_token

    def _stop_finding(self) -> None:
        self._stop_find = True
        self.key_lbl.setText("Đang dừng…")

    def _find_from_disk(self) -> None:
        if self._disk_path is None:
            self.key_lbl.setText("Chọn ảnh ổ cứng trước.")
            return
        token = self._begin_find(
            "Đang quét toàn bộ ảnh ổ cứng (nhật ký, LevelDB, cấu hình, pagefile.sys…) để dò UIN…")
        if token is None:
            return
        target = self._disk_path

        def work() -> None:
            from zalo_analyzer.core.evidence.disk_source import open_evidence

            try:
                with open_evidence(target) as evidence:
                    result = evidence.find_key(
                        on_progress=lambda done, total: self._signals.progress.emit(token, done, total),
                        on_scan=lambda read, found, name: self._signals.scan_progress.emit(
                            token, read, found, name),
                        stop=lambda: self._stop_find)
            except Exception as exc:  # noqa: BLE001
                self._signals.found.emit(token, None, str(exc))
                return
            self._signals.found.emit(token, result, None)

        Thread(target=work, daemon=True, name="desktop-key-disk").start()

    def _find_from_ram(self) -> None:
        from zalo_analyzer.core.evidence.desktop_key import find_uin_in_memory

        if self._ram_path is None:
            self.key_lbl.setText("Chọn ảnh RAM trước.")
            return
        token = self._begin_find("Đang quét ảnh RAM (ASCII và UTF-16LE) để dò UIN…")
        if token is None:
            return
        ram = self._ram_path
        disk = self._disk_path
        with contextlib.suppress(OSError):
            self._scan_total = ram.stat().st_size

        def work() -> None:
            from zalo_analyzer.core.evidence.disk_source import open_evidence

            page = b""
            if disk is not None:
                try:
                    with open_evidence(disk) as evidence:
                        page, _label = evidence.sample_page()
                except Exception:  # noqa: BLE001 - không có DB mẫu vẫn quét được RAM
                    page = b""
            try:
                result = find_uin_in_memory(
                    ram, page or None,
                    on_progress=lambda done, total: self._signals.progress.emit(token, done, total),
                    on_scan=lambda read, found, name: self._signals.scan_progress.emit(
                        token, read, found, name),
                    stop=lambda: self._stop_find)
            except Exception as exc:  # noqa: BLE001
                self._signals.found.emit(token, None, str(exc))
                return
            self._signals.found.emit(token, result, None)

        Thread(target=work, daemon=True, name="desktop-key-ram").start()

    def _on_scan_progress(self, token: int, read: object, found: object, name: str) -> None:
        """Tiến độ đọc dữ liệu (trước khi thử khóa) — tránh cảm giác thanh dò đứng yên."""
        if token != self._find_token:
            return
        swept, candidates = _as_int(read), _as_int(found)
        tail = f" · {candidates:,} ứng viên 32 hex"
        if name:
            tail += " · " + name.replace("\\", "/").rsplit("/", 1)[-1][:40]
        if self._scan_total > 0:
            text = f"Đang quét: {_progress_text(swept, self._scan_total, 'byte')}{tail}…"
            self.find_progress.setRange(0, 100)
            self.find_progress.setValue(_percent(swept, self._scan_total))
        else:
            text = f"Đang quét dữ liệu: đã đọc {swept / 1024 ** 3:,.2f} GB{tail}…"
        self.key_lbl.setText(text)
        self.find_progress.setFormat(text)

    def _on_find_progress(self, token: int, done: object, total: object) -> None:
        if token != self._find_token:
            return
        unit = "byte" if _as_int(total) >= 10**7 else "ứng viên"
        label = _progress_text(done, total, unit)
        self.find_progress.setRange(0, 100)
        self.find_progress.setValue(_percent(done, total))
        eta = self._eta_text(done, total)
        text = "Đang thử khóa: " + label + (f" · {eta}" if eta else "")
        self.key_lbl.setText(text + "…")
        self.find_progress.setFormat(text)

    def _eta_text(self, done: object, total: object) -> str:
        """Ước lượng thời gian còn lại từ tốc độ thử khóa thực tế."""
        value, limit = _as_int(done), _as_int(total)
        elapsed = time.monotonic() - self._find_started
        if value <= 0 or limit <= 0 or elapsed < 1:
            return ""
        remaining = (limit - value) * elapsed / value
        return "còn " + _duration_text(remaining)

    def _on_found(self, token: int, result, error) -> None:
        if token != self._find_token:
            return
        self._find_inflight = False
        self.find_progress.setVisible(False)
        self._update_buttons()
        if error:
            self.key_lbl.setText("Dò khóa lỗi: " + str(error))
        elif result is None:
            self.key_lbl.setText("Dò khóa không trả về kết quả: hãy kiểm tra lại ảnh.")
        elif result.key:
            self.uin_edit.setText(result.key)
            self._key_ok = True
            self._uin_key = result.key
            self._uin_from_ram = True
            self.key_lbl.setText(
                f"Đã tìm thấy UIN đúng sau {result.tried}/{result.candidates} ứng viên "
                "(khớp HMAC và header trang đầu CSDL trong ảnh); đã điền vào ô khóa.")
        elif getattr(result, "stopped", False):
            self.key_lbl.setText("Đã dừng dò theo yêu cầu; chưa xác định được khóa.")
        elif not getattr(result, "verified", True):
            self.key_lbl.setText(
                f"Có {result.candidates} ứng viên 32 hex trong ảnh RAM nhưng chưa có DB để xác minh: "
                "chọn thêm ảnh ổ cứng chứa ZaloData hoặc nhập UIN bằng tay.")
        elif result.candidates == 0:
            self.key_lbl.setText("Không thấy chuỗi 32 hex nào trong phạm vi dữ liệu Zalo của ảnh.")
        else:
            self.key_lbl.setText(
                f"Đã thử hết {result.tried}/{result.candidates} ứng viên nhưng chưa khóa nào khớp: "
                "khóa có thể chỉ còn trong bộ nhớ — hãy dò từ ảnh RAM, hoặc nhập UIN bằng tay.")
        self._update_analyze_enabled()

    # ------------------------------------------------- tái dựng tiến trình RAM
    def _scan_ram_processes(self) -> None:
        if self._ram_path is None or not self._ram_path.is_file():
            self.ram_lbl.setText("Chọn ảnh RAM trước khi tái dựng tiến trình.")
            return
        if self._ram_proc_inflight:
            return
        from zalo_analyzer.core.evidence.ram_processes import scan_processes

        self._ram_proc_inflight = True
        self._stop_find = False
        self._ram_proc_token += 1
        token = self._ram_proc_token
        ram = self._ram_path
        self._last_scan = None
        self.btn_view_procs.setEnabled(False)
        self.proc_progress.setValue(0)
        self.proc_progress.setFormat("Đang dò pool tag Proc… 0%")
        self.proc_progress.setVisible(True)
        self.ram_lbl.setText("Đang dò pool tag Proc và dựng lại tiến trình từ ảnh RAM…")
        self._update_buttons()

        def work() -> None:
            try:
                scan = scan_processes(
                    ram,
                    on_progress=lambda done, total: self._signals.proc_progress.emit(token, done, total),
                    stop=lambda: self._stop_find)
            except Exception as exc:  # noqa: BLE001
                self._signals.processes.emit(token, None, str(exc))
                return
            self._signals.processes.emit(token, scan, None)

        Thread(target=work, daemon=True, name="desktop-ram-procs").start()

    def _on_proc_progress(self, token: int, done: object, total: object) -> None:
        if token != self._ram_proc_token:
            return
        self.proc_progress.setValue(_percent(done, total))
        self.proc_progress.setFormat("Đang quét ảnh RAM: " + _progress_text(done, total, "byte"))

    def _on_ram_processes(self, token: int, scan, error) -> None:
        if token != self._ram_proc_token:
            return
        self._ram_proc_inflight = False
        self.proc_progress.setVisible(False)
        self.proc_progress.setValue(0)
        self._update_buttons()
        if error:
            self.ram_lbl.setText("Dựng lại tiến trình lỗi: " + str(error))
            return
        if scan is None:
            self.ram_lbl.setText("Không có kết quả dựng lại tiến trình: hãy kiểm tra lại ảnh RAM.")
            return
        self._last_scan = scan if scan.processes else None
        self.btn_view_procs.setEnabled(self._last_scan is not None)
        if not scan.processes:
            self.ram_lbl.setText(" ".join([scan.describe(), *scan.notes]))
            return
        extra = (" Mở bảng để xem phần liên hệ dữ liệu Zalo trên ổ cứng."
                 if scan.zalo_processes() else "")
        self.ram_lbl.setText(scan.describe() + " — xem bảng chi tiết bên dưới." + extra)
        self._open_process_dialog()

    def _open_process_dialog(self) -> None:
        scan = self._last_scan
        if scan is None:
            self.ram_lbl.setText("Chưa có bảng tiến trình: bấm Tái dựng tiến trình… trước.")
            return
        from ..dialogs.ram_processes import RamProcessDialog, ZaloContext

        name = self._ram_path.name if self._ram_path is not None else ""
        context = ZaloContext(
            accounts=tuple(self._accounts),
            uin=self._uin_key or self.uin_edit.text().strip(),
            uin_from_ram=self._uin_from_ram,
            disk_label=self._disk_path.name if self._disk_path is not None else "",
        )
        find_key = self._find_from_ram if self._ram_path is not None and self._ram_path.is_file() else None
        RamProcessDialog(scan, name, self,
                         tz_hours=float(getattr(self._ctx, "tz_hours", 7.0)),
                         context=context, on_find_key=find_key).exec()

    # ------------------------------------------------------------- phân tích
    def _start(self) -> None:
        from zalo_analyzer.core.evidence.desktop_key import is_uin_format
        from zalo_analyzer.qt.domain.entities import AnalyzeRequest

        check = self.require_permission
        if callable(check) and not check("analyze_desktop"):
            return
        if self._busy or self._disk_path is None:
            return
        key = self.uin_edit.text().strip()
        if not is_uin_format(key):
            self.log_view.appendPlainText("[UI] UIN phải là chuỗi 32 ký tự hex.")
            return
        if not self._key_ok:
            self.log_view.appendPlainText("[UI] UIN chưa hợp lệ.")
            return
        self.log_view.clear()
        self._buffer_log.clear()
        self.disk_progress.setVisible(False)
        self.progress.setRange(0, 100)
        self.progress.setValue(0)
        req = AnalyzeRequest(
            source=self._disk_path,
            work_dir=self._ctx.paths.work_dir,
            case_dir=self._ctx.paths.case_dir,
            recover=True,
            desktop_uin=key,
            device="Zalo Desktop",
            case_name=self.case_edit.text().strip(),
        )
        try:
            self._job_id = self._ctx.use_analyze.execute(req, self._listener)
        except Exception as exc:  # noqa: BLE001 - không để UI chết
            self.status_lbl.setText("Không chạy được tác vụ")
            self.log_view.appendPlainText("[ERROR] " + str(exc))
            return
        if self._job_id:
            self._busy = True
            self._started_at = time.monotonic()
            self._timer.start()
            self._update_buttons()          # khóa cả nút dò khóa/tiến trình trong lúc phân tích
            self.btn_cancel.setEnabled(True)
            self.status_lbl.setText("Đang phân tích…")

    def _cancel(self) -> None:
        if self._job_id is not None:
            self._ctx.job_runner.cancel(self._job_id)
            self.log_view.appendPlainText("[UI] Yêu cầu hủy đã gửi.")

    def _tick_clock(self) -> None:
        if self._started_at:
            self.elapsed_lbl.setText(f"Đã chạy: {_hhmmss(time.monotonic() - self._started_at)}")
        if self._buffer_log:
            self.log_view.appendPlainText("\n".join(self._buffer_log))
            self._buffer_log.clear()

    def _on_event(self, event: str, payload) -> None:
        if event == "log":
            self._buffer_log.append(str(payload))
            if len(self._buffer_log) >= 30:
                self.log_view.appendPlainText("\n".join(self._buffer_log))
                self._buffer_log.clear()
        elif event == "progress":
            with contextlib.suppress(TypeError, ValueError):
                self.progress.setValue(int(float(payload)))
        elif event == "status":
            self._last_status = str(payload)
            self.status_lbl.setText(self._last_status)
        elif event == "done":
            self._finish()
            self.progress.setValue(100)
            case_path = (payload or {}).get("case_path")
            self.status_lbl.setText(f"Hoàn tất: {Path(case_path).name}")
            self.status_lbl.setToolTip(str(case_path))   # đường dẫn đầy đủ không làm rộng trang
            self.elapsed_lbl.setText(f"Hoàn tất sau {_hhmmss(time.monotonic() - self._started_at)}")
            self.log_view.appendPlainText(f"[UI] Hoàn tất: {case_path}")
            if case_path:
                self.analyze_completed.emit(case_path)
        elif event == "error":
            self._finish()
            self.status_lbl.setText("Lỗi")
            msg = str(payload)
            low = msg.lower()
            if "không giải mã được" in low or "khóa uin" in low:
                self.log_view.appendPlainText("[ERROR] Khóa UIN không đúng hoặc DB bị hỏng.\n" + msg)
                self._key_ok = False
                self.key_lbl.setText("UIN không giải mã được DB trong ảnh — kiểm tra lại khóa.")
            else:
                self.log_view.appendPlainText("[ERROR]\n" + msg)
            self._update_analyze_enabled()
        elif event == "cancelled":
            self._finish()
            self.status_lbl.setText("Đã hủy")
            self.log_view.appendPlainText("[UI] Đã hủy tác vụ.")

    def _finish(self) -> None:
        self._timer.stop()
        self._busy = False
        self.btn_cancel.setEnabled(False)
        self._update_buttons()
        if self._buffer_log:
            self.log_view.appendPlainText("\n".join(self._buffer_log))
            self._buffer_log.clear()


def _hhmmss(seconds: float) -> str:
    total = int(seconds)
    hours, rest = divmod(total, 3600)
    minutes, secs = divmod(rest, 60)
    return f"{hours}:{minutes:02d}:{secs:02d}" if hours else f"{minutes}:{secs:02d}"
