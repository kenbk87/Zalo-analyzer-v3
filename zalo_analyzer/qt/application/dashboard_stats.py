"""Use case: lấy số liệu dashboard.

Chỉ đi qua CaseRepository — không gọi engine, không biết Qt. UI nhận dict /
dataclass kết quả qua AppContext.
"""
from __future__ import annotations

from ..domain.entities import DashboardStats
from ..domain.protocols import CaseRepository


class DashboardStatsUseCase:
    """Use case: tổng hợp số liệu cho màn hình chính."""

    def __init__(self, cases: CaseRepository) -> None:
        self._cases = cases

    def execute(self) -> DashboardStats:
        return self._cases.dashboard_stats()
