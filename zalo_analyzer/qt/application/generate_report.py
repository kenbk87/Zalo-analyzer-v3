"""Use case: tạo báo cáo .docx (report_job của core cũ)."""
from __future__ import annotations

from ..domain.entities import ReportRequest
from ..domain.protocols import JobListener, JobRunner


class GenerateReportUseCase:
    def __init__(self, runner: JobRunner) -> None:
        self._runner = runner

    def execute(self, req: ReportRequest, listener: JobListener) -> int:
        return self._runner.report(req, listener)
