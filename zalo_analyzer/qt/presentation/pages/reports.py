"""ReportsPage: tạo báo cáo .docx từ case DB bằng engine ReportService."""
from __future__ import annotations

import contextlib
from datetime import UTC, datetime, timedelta, timezone
from pathlib import Path
from typing import TYPE_CHECKING

from PySide6.QtCore import QUrl, Signal
from PySide6.QtGui import QDesktopServices
from PySide6.QtWidgets import (
    QComboBox,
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

from ...domain.entities import ReportRequest
from ..components.cards import InfoBanner, Panel
from ..job_listener import QtJobListener
from ..theme.icons import make_icon

if TYPE_CHECKING:
    pass


class ReportsPage(QWidget):
    """Chọn hồ sơ, mẫu báo cáo và nơi lưu; theo dõi tiến độ tạo báo cáo."""

    notify = Signal(str, str)

    # MainWindow gán hàm này: trả True nếu đã đăng nhập (hoặc vừa đăng nhập).
    require_auth = None
    case_allowed = None

    def __init__(self, ctx, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setObjectName("PageRoot")
        self._ctx = ctx
        self._job: int | None = None
        self._last_dir: Path | None = None
        self._listener = QtJobListener(self)
        self._listener.event.connect(self._on_event)
        self._pdf_listener = QtJobListener(self)
        self._pdf_listener.event.connect(self._on_pdf_event)

        layout = QVBoxLayout(self)
        layout.setContentsMargins(24, 20, 24, 20)
        layout.setSpacing(14)

        title = QLabel("Báo cáo")
        title.setObjectName("PageTitle")
        layout.addWidget(title)
        sub = QLabel("Sinh báo cáo .docx từ metadata vụ việc (số tài khoản, hội thoại, "
                     "tin nhắn, SHA-256 bằng chứng). Mẫu là tệp Word có biến Jinja, "
                     "có thể thay bằng mẫu riêng của đơn vị.")
        sub.setObjectName("PageSubtitle")
        sub.setWordWrap(True)
        layout.addWidget(sub)

        src = Panel("Nguồn và đích")
        row1 = QHBoxLayout()
        row1.addWidget(QLabel("Hồ sơ"))
        self.case_box = QComboBox()
        self.case_box.setMinimumWidth(320)
        self.case_box.currentIndexChanged.connect(self._on_case_changed)
        self.btn_refresh = QPushButton("Làm mới")
        self.btn_refresh.setIcon(make_icon("refresh"))
        self.btn_refresh.clicked.connect(self.refresh_cases)
        row1.addWidget(self.case_box, 1)
        row1.addWidget(self.btn_refresh)
        src.body_layout.addLayout(row1)

        row2 = QHBoxLayout()
        row2.addWidget(QLabel("Mẫu"))
        self.template_edit = QLineEdit(str(self._template_path()))
        self.template_edit.setReadOnly(True)
        self.btn_pick_tpl = QPushButton("Chọn mẫu…")
        self.btn_pick_tpl.clicked.connect(self._pick_template)
        self.btn_reset_tpl = QPushButton("Mẫu mặc định")
        self.btn_reset_tpl.clicked.connect(self._reset_template)
        row2.addWidget(self.template_edit, 1)
        row2.addWidget(self.btn_pick_tpl)
        row2.addWidget(self.btn_reset_tpl)
        src.body_layout.addLayout(row2)

        row3 = QHBoxLayout()
        row3.addWidget(QLabel("Lưu tại"))
        self.output_edit = QLineEdit()
        self.output_edit.setPlaceholderText("Chọn nơi lưu báo cáo .docx…")
        self.btn_pick_out = QPushButton("Chọn…")
        self.btn_pick_out.clicked.connect(self._pick_output)
        row3.addWidget(self.output_edit, 1)
        row3.addWidget(self.btn_pick_out)
        src.body_layout.addLayout(row3)
        layout.addWidget(src)

        self.banner = InfoBanner()
        self.banner.setVisible(False)
        layout.addWidget(self.banner)

        run = Panel("Thực hiện")
        bar = QHBoxLayout()
        self.progress = QProgressBar()
        self.progress.setRange(0, 100)
        self.progress.setValue(0)
        self.btn_run = QPushButton("Tạo báo cáo")
        self.btn_run.setObjectName("PrimaryButton")
        self.btn_run.setIcon(make_icon("reports"))
        self.btn_run.setToolTip("Tạo báo cáo .docx — cần đăng nhập")
        self.btn_run.clicked.connect(self._run)
        self.btn_pdf = QPushButton("Xuất PDF tóm tắt…")
        self.btn_pdf.setObjectName("GhostButton")
        self.btn_pdf.setToolTip("Tạo PDF tóm tắt metadata, trạng thái và kết quả kiểm tra toàn vẹn.")
        self.btn_pdf.clicked.connect(self._run_pdf)
        self.btn_open = QPushButton("Mở thư mục")
        self.btn_open.setEnabled(False)
        self.btn_open.clicked.connect(self._open_last)
        bar.addWidget(self.progress, 1)
        bar.addWidget(self.btn_run)
        bar.addWidget(self.btn_pdf)
        bar.addWidget(self.btn_open)
        run.body_layout.addLayout(bar)
        self.log = QPlainTextEdit()
        self.log.setReadOnly(True)
        self.log.setMaximumHeight(96)
        run.body_layout.addWidget(self.log)
        layout.addWidget(run)

        layout.addStretch(1)

        self.refresh_cases()

    # ------------------------------------------------------------------ API
    def refresh_cases(self) -> None:
        current = self.case_box.currentData()
        self.case_box.blockSignals(True)
        self.case_box.clear()
        for c in self._ctx.case_repo.list_cases(self._ctx.tz_hours):
            platform = c.platform or "?"
            self.case_box.addItem(c.name + " · " + platform, str(c.case_path))
        self.case_box.blockSignals(False)
        idx = self.case_box.findData(current)
        self.case_box.setCurrentIndex(idx if idx >= 0 else 0)
        self._on_case_changed(self.case_box.currentIndex())

    def _on_case_changed(self, _index: int) -> None:
        data = self.case_box.currentData()
        if not data:
            self.output_edit.clear()
            return
        self._last_dir = self._ctx.paths.data_dir / "reports"
        tz = timezone(timedelta(
            hours=float(getattr(self._ctx, "tz_hours", 7.0))))
        stamp = datetime.now(UTC).astimezone(tz).strftime(
            "%Y%m%d_%H%M%S")
        stem = Path(data).stem
        self.output_edit.setText(str(self._last_dir / (stem + "_report_" + stamp + ".docx")))

    # ------------------------------------------------------------- internal
    def _template_path(self) -> Path:
        from ...infrastructure.report_template import ensure_report_template
        return ensure_report_template()

    def _pick_template(self) -> None:
        path, _ = QFileDialog.getOpenFileName(self, "Chọn mẫu báo cáo", "",
                                              "Word (*.docx)")
        if path:
            self.template_edit.setText(path)

    def _reset_template(self) -> None:
        self.template_edit.setText(str(self._template_path()))

    def _pick_output(self) -> None:
        path, _ = QFileDialog.getSaveFileName(self, "Lưu báo cáo",
                                              self.output_edit.text(), "Word (*.docx)")
        if path:
            if not path.lower().endswith(".docx"):
                path += ".docx"
            self.output_edit.setText(path)

    def set_signed_in(self, signed_in: bool) -> None:
        self.btn_run.setToolTip(
            "Tạo báo cáo .docx" if signed_in
            else "Tạo báo cáo .docx — cần đăng nhập")
        self.btn_pdf.setEnabled(bool(signed_in))
        self.btn_pdf.setToolTip(
            "Tạo PDF tóm tắt metadata và kiểm tra toàn vẹn" if signed_in
            else "Tạo PDF tóm tắt — cần đăng nhập")

    def _run_pdf(self) -> None:
        """Xuất PDF tóm tắt ngay (không cần mẫu .docx); chạy ở luồng nền."""
        if self.require_auth is not None and not self.require_auth():
            return
        data = self.case_box.currentData()
        if not data:
            self.notify.emit("Chưa có hồ sơ để xuất PDF.", "warning")
            return
        check = getattr(self, "case_allowed", None)
        if callable(check) and not check(data):
            return
        default = (self._ctx.paths.data_dir / "reports" /
                   (Path(data).stem + "_tom_tat.pdf"))
        path, _ = QFileDialog.getSaveFileName(
            self, "Xuất PDF tóm tắt", str(default), "PDF (*.pdf)")
        if not path:
            return
        self.btn_pdf.setEnabled(False)
        self.banner.setText("Đang tạo PDF tóm tắt (kiểm tra toàn vẹn ảnh gốc)…")
        self.banner.setVisible(True)
        try:
            from ...application.generate_report_pdf import GenerateReportPdfUseCase
            use = getattr(self._ctx, "use_pdf", None)
            if use is not None:
                use.execute_async(
                    data, path, self._pdf_listener,
                    tz_hours=self._ctx.tz_hours, user=self._ctx.auth.email,
                    template=self._template_path())
            else:
                target = GenerateReportPdfUseCase(
                    self._ctx.case_repo, self._template_path()).execute(
                        data, path, tz_hours=self._ctx.tz_hours,
                        user=self._ctx.auth.email)
                self._on_pdf_event("done", {"path": str(target)})
        except Exception as exc:  # noqa: BLE001 - báo lỗi cho người dùng
            self._on_pdf_event("error", f"{type(exc).__name__}: {exc}")

    def _on_pdf_event(self, event: str, payload) -> None:
        auth = getattr(self._ctx, "auth", None)
        self.set_signed_in(bool(getattr(auth, "signed_in", False)))
        if event == "done":
            target = Path(str((payload or {}).get("path") if isinstance(payload, dict) else ""))
            self._last_dir = target.parent
            self.btn_open.setEnabled(True)
            self.banner.setText("Đã xuất PDF tóm tắt: " + str(target))
            self.banner.setVisible(True)
            self.log.appendPlainText("Đã xuất PDF tóm tắt: " + str(target))
            self.notify.emit("Đã xuất PDF: " + target.name, "success")
        elif event == "error":
            detail = str(payload or "").strip()
            first = detail.splitlines()[0] if detail else "không rõ nguyên nhân"
            self.banner.setText("Xuất PDF thất bại: " + first +
                                " — bấm 'Xuất PDF tóm tắt…' để thử lại.")
            self.banner.setVisible(True)
            self.log.appendPlainText("[ERROR]\n" + detail)
            self.notify.emit("Xuất PDF thất bại: " + first, "danger")
            from ..dialogs.export import LogDialog
            LogDialog("Nhật ký xuất PDF (lỗi)", [detail], failed=True, parent=self).exec()
        elif event == "cancelled":
            self.banner.setText("Đã hủy xuất PDF.")
            self.banner.setVisible(True)

    def _run(self) -> None:
        if self.require_auth is not None and not self.require_auth():
            return
        data = self.case_box.currentData()
        if not data:
            self.notify.emit("Chưa có hồ sơ để tạo báo cáo.", "warning")
            return
        check = getattr(self, "case_allowed", None)
        if callable(check) and not check(data):
            return
        out = self.output_edit.text().strip()
        if not out:
            self.notify.emit("Chưa chọn nơi lưu báo cáo.", "warning")
            return
        template = self.template_edit.text().strip()
        if not Path(template).is_file():
            self.notify.emit("Không tìm thấy mẫu báo cáo.", "danger")
            return
        req = ReportRequest(case_path=Path(data), output=Path(out),
                            tz_hours=self._ctx.tz_hours, template=template,
                            user=self._ctx.auth.email,
                            owner_dir=self._ctx.paths.case_dir)
        self.log.clear()
        self.progress.setValue(0)
        self.btn_run.setEnabled(False)
        self.banner.setText("Đang tạo báo cáo…")
        self.banner.setVisible(True)
        self._job = self._ctx.use_report.execute(req, self._listener)

    def _on_event(self, event: str, payload) -> None:
        if event == "log":
            self.log.appendPlainText(str(payload))
        elif event == "status":
            self.log.appendPlainText("[trạng thái] " + str(payload))
        elif event == "progress":
            with contextlib.suppress(TypeError, ValueError):
                self.progress.setValue(int(float(payload)))
        elif event == "done":
            out = Path(str((payload or {}).get("path", "")))
            self.progress.setValue(100)
            self.btn_run.setEnabled(True)
            self.btn_open.setEnabled(True)
            self._last_dir = out.parent
            self.banner.setText("Đã tạo báo cáo: " + str(out))
            self.notify.emit("Đã tạo báo cáo: " + out.name, "success")
        elif event in ("error", "cancelled"):
            self.btn_run.setEnabled(True)
            self.banner.setText("Tạo báo cáo thất bại — kiểm tra mẫu và thư mục lưu.")
            self.notify.emit("Tạo báo cáo thất bại.", "danger")
            if event == "error":
                self.log.appendPlainText(str(payload))

    def _open_last(self) -> None:
        if self._last_dir and self._last_dir.is_dir():
            QDesktopServices.openUrl(QUrl.fromLocalFile(str(self._last_dir)))
