"""Use case: xuất PDF tóm tắt hồ sơ (metadata + kiểm tra toàn vẹn)."""
from __future__ import annotations

from pathlib import Path

from zalo_analyzer.core.services.report_service import ReportService

from ..infrastructure.report_pdf import ReportPdfService


class GenerateReportPdfUseCase:
    """Không cần template .docx; dùng cùng context với báo cáo chính."""

    def __init__(self, repo, template: str | Path) -> None:
        self._repo = repo
        self._template = Path(template)

    def execute(self, case_path: str | Path, output: str | Path,
                tz_hours: float = 7.0, user: str = "") -> Path:
        case = Path(case_path)
        meta = self._repo.meta(case)
        context = ReportService(self._template).build_context_from_meta(
            meta, tz_hours, evidence_sha256=str(meta.get("sha256") or ""))
        context["nguoi_xuat"] = user or "(chưa đăng nhập)"
        integrity = self._repo.verify_integrity(case)
        context["trang_thai_toan_ven"] = str(integrity.get("message") or "")
        return ReportPdfService().create(context, output)
