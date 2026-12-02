"""Use case: phân tích bằng chứng (analyze_job của core cũ).

UI gọi use case này, use case gọi JobRunner.analyze(). Mọi callback log /
progress / status được JobRunner đẩy lên UI qua listener.
"""
from __future__ import annotations

from ..domain.entities import AnalyzeRequest, JobStatus
from ..domain.protocols import JobListener, JobRunner


class AnalyzeCaseUseCase:
    def __init__(self, runner: JobRunner) -> None:
        self._runner = runner

    def execute(self, req: AnalyzeRequest, listener: JobListener) -> int:
        return self._runner.analyze(req, listener)

    @staticmethod
    def status_text(status: str) -> str:
        try:
            return JobStatus(status).value
        except ValueError:
            return status
