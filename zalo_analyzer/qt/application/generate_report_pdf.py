"""Use case: xuất PDF tóm tắt hồ sơ (metadata + kiểm tra toàn vẹn)."""
from __future__ import annotations

from collections.abc import Callable
from pathlib import Path

from zalo_analyzer.core.services.report_service import ReportService

from ..infrastructure.report_pdf import ReportPdfService


class GenerateReportPdfUseCase:
    """Không cần template .docx; dùng cùng context với báo cáo chính."""

    def __init__(self, repo, template: str | Path = "", runner=None) -> None:
        self._repo = repo
        self._template = Path(template) if template else None
        self._runner = runner

    def execute(self, case_path: str | Path, output: str | Path,
                tz_hours: float = 7.0, user: str = "",
                template: str | Path | None = None,
                progress: Callable[[float], None] | None = None) -> Path:
        case = Path(case_path)
        tpl = Path(template) if template else self._template
        if tpl is None:
            raise ValueError("Chưa có mẫu báo cáo để dựng PDF tóm tắt")
        meta = self._repo.meta(case)
        context = ReportService(tpl).build_context_from_meta(
            meta, tz_hours, evidence_sha256=str(meta.get("sha256") or ""))
        context["nguoi_xuat"] = user or "(chưa đăng nhập)"
        # Kiểm tra toàn vẹn băm lại ảnh gốc: truyền progress để thanh tiến độ chạy theo.
        try:
            integrity = self._repo.verify_integrity(case, progress=progress)
        except TypeError:  # repo cũ chưa nhận tham số progress
            integrity = self._repo.verify_integrity(case)
        context["trang_thai_toan_ven"] = str(integrity.get("message") or "")
        return ReportPdfService().create(context, output)

    def execute_async(self, case_path: str | Path, output: str | Path,
                      listener, *, tz_hours: float = 7.0, user: str = "",
                      template: str | Path | None = None) -> int:
        """Xuất PDF trên luồng nền để giao diện không đứng khi băm ảnh lớn."""
        if self._runner is None:
            raise RuntimeError("GenerateReportPdfUseCase cần JobRunner để chạy nền")

        def work(rp) -> dict:
            rp.status("Đang tạo PDF tóm tắt (kiểm tra toàn vẹn ảnh gốc)…")
            target = self.execute(case_path, output, tz_hours=tz_hours,
                                  user=user, template=template, progress=rp.emit)
            rp.progress(100)
            return {"path": str(target)}

        return self._runner.task("Xuất PDF tóm tắt", "report_pdf", work, listener)
