"""Use case: xuất dữ liệu một tab của case (export_job của core cũ)."""
from __future__ import annotations

from ..domain.entities import ExportRequest
from ..domain.protocols import JobListener, JobRunner


class ExportDataUseCase:
    def __init__(self, runner: JobRunner) -> None:
        self._runner = runner

    def execute(self, req: ExportRequest, audit_entries: list[dict],
                listener: JobListener) -> int:
        return self._runner.export(req, audit_entries, listener)
