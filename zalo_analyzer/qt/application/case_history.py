"""Use case: đọc lịch sử hồ sơ và kiểm tra toàn vẹn ở luồng nền.

Băm lại SHA-256 ảnh gốc có thể mất phút với ảnh hàng chục GB, nên việc này
không được chạy trên luồng giao diện.
"""
from __future__ import annotations

from collections.abc import Callable
from pathlib import Path


class CaseHistoryUseCase:
    """Trả về nhật ký audit và kết quả kiểm tra toàn vẹn của một hồ sơ."""

    def __init__(self, repo, runner=None) -> None:
        self._repo = repo
        self._runner = runner

    def execute(self, case_path: str | Path,
                progress: Callable[[float], None] | None = None) -> dict:
        case = Path(case_path)
        try:
            integrity = self._repo.verify_integrity(case, progress=progress)
        except TypeError:  # repo cũ chưa nhận tham số progress
            integrity = self._repo.verify_integrity(case)
        entries = self._repo.audit_entries(case)
        return {"entries": entries, "integrity": integrity}

    def execute_async(self, case_path: str | Path, listener) -> int:
        if self._runner is None:
            raise RuntimeError("CaseHistoryUseCase cần JobRunner để chạy nền")

        def work(rp) -> dict:
            rp.status("Đang kiểm tra toàn vẹn ảnh gốc và đọc lịch sử hồ sơ…")
            result = self.execute(case_path, progress=rp.emit)
            rp.progress(100)
            return result

        return self._runner.task("Kiểm tra toàn vẹn hồ sơ", "history", work, listener)
