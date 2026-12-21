"""AnalyzePage: chọn bằng chứng, chạy analyze_job, hiện tiến độ và log."""
from __future__ import annotations

import contextlib
import time
from pathlib import Path
from threading import Thread
from typing import TYPE_CHECKING

from PySide6.QtCore import QObject, QTimer, Signal
from PySide6.QtGui import QFont
from PySide6.QtWidgets import (
    QCheckBox,
    QDialog,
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
from ..dialogs import PasswordDialog
from ..job_listener import QtJobListener
from ..theme.icons import make_icon

if TYPE_CHECKING:
    pass



class _ProbeSignals(QObject):
    """Tín hiệu từ luồng dò mã hóa về giao diện."""

    finished = Signal(int, object, object)  # (token, (encrypted, kind), lỗi)


class AnalyzePage(QWidget):
    """Trang phân tích: chọn file ảnh / thư mục, chạy tác vụ, xem log."""

    analyze_completed = Signal(str)   # case_path

    # MainWindow gán hàm kiểm tra quyền theo vai trò; None = không chặn (test).
    require_permission = None

    def __init__(self, ctx, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setObjectName("PageRoot")
        self._ctx = ctx
        self._job_id: int | None = None
        self._started_at: float = 0.0
        self._case_path: str | None = None
        self._timer = QTimer(self)
        self._timer.setInterval(1000)
        self._timer.timeout.connect(self._tick_clock)
        self._last_status = ""
        self._buffer_log: list[str] = []
        self._listener = QtJobListener(self)
        self._listener.event.connect(self._on_event)
        self._probe_signals = _ProbeSignals(self)
        self._probe_signals.finished.connect(self._on_probe_done)
        self._probe_token = 0
        self._probe_inflight = False
        self._pending_source: Path | None = None
        self._pending_info: dict = {}
        self._busy = False

        layout = QVBoxLayout(self)
        layout.setContentsMargins(24, 20, 24, 20)
        layout.setSpacing(16)

        title = QLabel("Phân tích bằng chứng")
        title.setObjectName("PageTitle")
        sub = QLabel("Trỏ tới file ảnh nén (.zip/.tar/.tar.gz), Android Backup (.ab), thư mục Zalo đã giải nén hoặc thư mục sao lưu iTunes/Finder; công cụ sẽ quét DB, phục hồi bản ghi đã xóa và lập hồ sơ vụ việc.")
        sub.setObjectName("PageSubtitle")
        sub.setWordWrap(True)
        layout.addWidget(title)
        layout.addWidget(sub)

        # Panel chọn nguồn
        src_panel = Panel("Nguồn bằng chứng")
        src_row = QHBoxLayout()
        self.source_edit = QLineEdit()
        self.source_edit.setPlaceholderText("Chọn file ảnh nén, Android Backup (.ab), thư mục Zalo hoặc thư mục sao lưu iTunes…")
        self.btn_pick_file = QPushButton("Chọn file…")
        self.btn_pick_file.clicked.connect(self._pick_file)
        self.btn_pick_folder = QPushButton("Chọn thư mục…")
        self.btn_pick_folder.clicked.connect(self._pick_folder)
        self.btn_analyze = QPushButton("Bắt đầu phân tích")
        self.btn_analyze.setObjectName("PrimaryButton")
        self.btn_analyze.setIcon(make_icon("analyze"))
        self.btn_analyze.clicked.connect(self._start)
        self.btn_cancel = QPushButton("Hủy")
        self.btn_cancel.clicked.connect(self._cancel)
        self.btn_cancel.setEnabled(False)
        src_row.addWidget(self.source_edit, 1)
        src_row.addWidget(self.btn_pick_file)
        src_row.addWidget(self.btn_pick_folder)
        src_panel.body_layout.addLayout(src_row)

        # tùy chọn
        # Hai tùy chọn xếp dọc: cửa sổ hẹp vẫn đọc được, không phải cuộn ngang.
        self.cb_full = QCheckBox("Giải nén đầy đủ ảnh nén (.zip/.tar)")
        self.cb_full.setToolTip("Ảnh sao lưu luôn chỉ lấy dữ liệu Zalo; tùy chọn này chỉ áp dụng cho .zip/.tar")
        self.cb_recover = QCheckBox("Phục hồi bản ghi đã xóa (khuyến nghị)")
        self.cb_recover.setChecked(True)
        src_panel.body_layout.addWidget(self.cb_recover)
        src_panel.body_layout.addWidget(self.cb_full)

        layout.addWidget(src_panel)

        # tiến độ
        prog_panel = Panel("Tiến độ")
        self.status_lbl = QLabel("Chưa chạy")
        self.status_lbl.setObjectName("AppBreadcrumb")
        self.status_lbl.setWordWrap(True)          # đường dẫn hồ sơ dài: xuống dòng, không kéo rộng trang
        self.elapsed_lbl = QLabel("")
        prog_top = QHBoxLayout()
        prog_top.addWidget(self.status_lbl, 1)
        prog_top.addWidget(self.elapsed_lbl)
        prog_panel.body_layout.addLayout(prog_top)

        self.progress = QProgressBar()
        self.progress.setRange(0, 100)
        self.progress.setValue(0)
        prog_panel.body_layout.addWidget(self.progress)

        action_row = QHBoxLayout()
        action_row.addStretch(1)
        action_row.addWidget(self.btn_analyze)
        action_row.addWidget(self.btn_cancel)
        prog_panel.body_layout.addLayout(action_row)
        layout.addWidget(prog_panel)

        # log
        log_panel = Panel("Nhật ký tác vụ")
        self.log_view = QPlainTextEdit()
        self.log_view.setReadOnly(True)
        font = QFont("Consolas")
        font.setStyleHint(QFont.Monospace)
        self.log_view.setFont(font)
        self.log_view.setMinimumHeight(180)
        log_panel.body_layout.addWidget(self.log_view)
        layout.addWidget(log_panel, 1)

    # ---------------------------------------------------------- public
    def analyze_path(self, path: Path) -> None:
        self._pending_info = {}
        self.source_edit.setText(str(path))

    def start_new_case(self, info: dict) -> None:
        """Bắt đầu phân tích bằng thông tin người dùng vừa nhập ở hộp thoại tạo hồ sơ."""
        if self._busy or self._probe_inflight:
            return
        source = Path(str(info.get("source") or ""))
        if not source.exists():
            self.log_view.appendPlainText(f"Không tìm thấy: {source}")
            return
        self.source_edit.setText(str(source))
        self.cb_recover.setChecked(bool(info.get("recover", True)))
        self.cb_full.setChecked(bool(info.get("full_extract", False)))
        self._pending_info = dict(info)
        self._begin_probe(source)

    # ---------------------------------------------------------- internal
    def _pick_file(self) -> None:
        path, _ = QFileDialog.getOpenFileName(
            self, "Chọn ảnh nén",
            "", "Ảnh nén và Android Backup (*.zip *.tar *.gz *.tgz *.ab);;Tất cả (*.*)")
        if path:
            self.source_edit.setText(path)

    def _pick_folder(self) -> None:
        path = QFileDialog.getExistingDirectory(self, "Chọn thư mục Zalo hoặc thư mục sao lưu iTunes")
        if path:
            self.source_edit.setText(path)

    def _start(self) -> None:
        check = self.require_permission
        if callable(check) and not check("analyze_mobile"):
            return
        if self._busy or self._probe_inflight:
            return
        text = self.source_edit.text().strip()
        if not text:
            self.log_view.appendPlainText("Vui lòng chọn file hoặc thư mục.")
            return
        source = Path(text)
        if not source.exists():
            self.log_view.appendPlainText(f"Không tìm thấy: {source}")
            return
        pending = self._pending_info.get("source")
        if pending and Path(str(pending)) != source:
            self._pending_info = {}   # đổi nguồn thì bỏ thông tin hồ sơ cũ
        self._begin_probe(source)

    def _begin_probe(self, source: Path) -> None:
        self._busy = True
        self._probe_inflight = True
        self._probe_token += 1
        self._pending_source = source
        self.progress.setRange(0, 0)
        self.status_lbl.setText("Đang kiểm tra ảnh sao lưu…")
        self.btn_analyze.setEnabled(False)
        self.btn_cancel.setEnabled(False)
        thread = Thread(target=self._run_probe, args=(self._probe_token, source), daemon=True, name="backup-probe")
        thread.start()

    def _run_probe(self, token: int, source: Path) -> None:
        try:
            result = self._ctx.use_analyze.password_required(source)
        except Exception as exc:  # noqa: BLE001 - báo lỗi qua tín hiệu
            self._probe_signals.finished.emit(token, None, str(exc))
            return
        self._probe_signals.finished.emit(token, result, None)

    def _on_probe_done(self, token: int, result, error) -> None:
        if token != self._probe_token:
            return
        self._probe_inflight = False
        self.progress.setRange(0, 100)
        self.progress.setValue(0)
        source = self._pending_source
        self._pending_source = None
        if error or source is None:
            self._busy = False
            self.btn_analyze.setEnabled(True)
            self.btn_cancel.setEnabled(False)
            self.status_lbl.setText("Không kiểm tra được ảnh")
            self.log_view.appendPlainText(
                "[ERROR] Không kiểm tra được ảnh sao lưu: " + str(error or ""))
            return
        encrypted, kind = result
        if not encrypted:
            self._begin_analysis(source, "")
            return
        self.status_lbl.setText("Đang chờ mật khẩu giải mã…")
        dialog = PasswordDialog(
            str(source), str(kind),
            lambda pw: self._ctx.use_analyze.verify_password(source, kind, pw),
            self,
            finder=lambda options, progress, stop, gpu: self._ctx.use_analyze.find_password(
                source, kind, options, progress, stop, gpu))
        if dialog.exec() != QDialog.Accepted:
            self._busy = False
            self.btn_analyze.setEnabled(True)
            self.btn_cancel.setEnabled(False)
            self.status_lbl.setText("Đã hủy")
            self.log_view.appendPlainText("[UI] Đã hủy: chưa nhập mật khẩu.")
            return
        self._begin_analysis(source, dialog.password)

    def _begin_analysis(self, source: Path, password: str) -> None:
        self.log_view.clear()
        self.progress.setRange(0, 100)
        self.progress.setValue(0)
        self._buffer_log.clear()
        req = _build_request(
            self._ctx, source,
            full_extract=self.cb_full.isChecked(),
            recover=self.cb_recover.isChecked(),
            backup_password=password,
            case_info=self._pending_info)
        self._pending_info = {}   # thông tin chỉ dùng cho lần tạo hồ sơ này
        try:
            self._job_id = self._ctx.use_analyze.execute(req, self._listener)
        except Exception as exc:  # noqa: BLE001 - không để UI chết
            self._busy = False
            self.btn_analyze.setEnabled(True)
            self.btn_cancel.setEnabled(False)
            self.status_lbl.setText("Không chạy được tác vụ")
            self.log_view.appendPlainText("[ERROR] " + str(exc))
            return
        if self._job_id:
            self._busy = True
            self._started_at = time.monotonic()
            self._timer.start()
            self.btn_analyze.setEnabled(False)
            self.btn_cancel.setEnabled(True)
            self.status_lbl.setText("Đang chạy…")
        else:
            self._busy = False
            self.btn_analyze.setEnabled(True)
            self.btn_cancel.setEnabled(False)

    def _cancel(self) -> None:
        if self._job_id is not None:
            self._ctx.job_runner.cancel(self._job_id)
            self.log_view.appendPlainText("[UI] Yêu cầu hủy đã gửi.")

    def _tick_clock(self) -> None:
        if not self._started_at:
            return
        s = time.monotonic() - self._started_at
        self.elapsed_lbl.setText(f"Đã chạy: {_hhmmss(s)}")
        if self._buffer_log:
            self.log_view.appendPlainText("\n".join(self._buffer_log))
            self._buffer_log.clear()

    def _on_event(self, event: str, payload) -> None:
        if event == "log":
            line = str(payload)
            self._buffer_log.append(line)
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
            self._timer.stop()
            self._busy = False
            self.btn_analyze.setEnabled(True)
            self.btn_cancel.setEnabled(False)
            self.progress.setValue(100)
            result = payload or {}
            self._case_path = result.get("case_path")
            self.elapsed_lbl.setText(f"Hoàn tất sau {_hhmmss(time.monotonic() - self._started_at)}")
            done_name = Path(self._case_path).name if self._case_path else "—"
            self.status_lbl.setText(f"Hoàn tất: {done_name}")
            if self._case_path:
                self.status_lbl.setToolTip(str(self._case_path))
            if self._buffer_log:
                self.log_view.appendPlainText("\n".join(self._buffer_log))
                self._buffer_log.clear()
            self.log_view.appendPlainText(f"[UI] Hoàn tất: {self._case_path}")
            if self._case_path:
                self.analyze_completed.emit(self._case_path)
        elif event == "error":
            self._timer.stop()
            self._busy = False
            self.btn_analyze.setEnabled(True)
            self.btn_cancel.setEnabled(False)
            self.status_lbl.setText("Lỗi")
            msg = str(payload)
            if "Mật khẩu không đúng" in msg:
                self.status_lbl.setText("Mật khẩu không đúng")
                self.log_view.appendPlainText("[ERROR] Mật khẩu không đúng hoặc ảnh sao lưu bị hỏng. Hãy thử lại với mật khẩu khác.")
            else:
                self.log_view.appendPlainText("[ERROR]\n" + msg)
        elif event == "cancelled":
            self._timer.stop()
            self._busy = False
            self.btn_analyze.setEnabled(True)
            self.btn_cancel.setEnabled(False)
            self.status_lbl.setText("Đã hủy")
            self.log_view.appendPlainText("[UI] Đã hủy tác vụ.")


def _build_request(ctx, source: Path, full_extract: bool, recover: bool,
                   backup_password: str = "",
                   case_info: dict | None = None):
    from ...domain.entities import AnalyzeRequest
    info = dict(case_info or {})
    return AnalyzeRequest(
        source=source,
        work_dir=ctx.paths.work_dir,
        case_dir=ctx.paths.case_dir,
        recover=recover,
        full_extract=full_extract,
        backup_password=backup_password,
        case_name=str(info.get("case_name") or ""),
        case_number=str(info.get("case_number") or ""),
        owner=str(info.get("owner") or ""),
        device=str(info.get("device") or ""),
        officer=str(info.get("officer") or ""),
        note=str(info.get("note") or ""),
        tags=tuple(str(tag) for tag in (info.get("tags") or ())),
        priority=str(info.get("priority") or "normal"),
        sample_images=tuple(Path(item) for item in (info.get("sample_images") or ())),
    )


def _hhmmss(seconds: float) -> str:
    s = int(seconds)
    h, rem = divmod(s, 3600)
    m, sec = divmod(rem, 60)
    if h:
        return f"{h}:{m:02d}:{sec:02d}"
    return f"{m}:{sec:02d}"
