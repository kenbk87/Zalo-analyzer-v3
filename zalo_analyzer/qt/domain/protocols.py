"""Giao thức (Protocol) cho các adapter.

Mỗi Protocol mô tả một bề mặt mà tầng application cần; tầng infrastructure
cung cấp implementation cụ thể (gọi vào core cũ hoặc engine khác).
Use case chỉ nhận Protocol, không biết implementation.
"""
from __future__ import annotations

from pathlib import Path
from typing import Callable, Iterable, Protocol

from .auth_entities import UserAccount
from .entities import (
    CallRow, CaseSummary, ContactRow, DashboardStats, Evidence,
    MessageRow, PageResult,
)


# --------------------------------------------------------------------------- #
# Kho bằng chứng và vụ việc
# --------------------------------------------------------------------------- #
class EvidenceRepository(Protocol):
    """Quản lý danh sách bằng chứng (file ảnh / thư mục / case DB)."""
    def list_evidence(self) -> list[Evidence]: ...
    def add_evidence(self, evidence: Evidence) -> None: ...
    def remove_evidence(self, path: Path) -> None: ...


class CaseRepository(Protocol):
    """Truy vấn case DB (case do analyze_job tạo ra)."""
    def list_cases(self) -> list[CaseSummary]: ...
    def dashboard_stats(self) -> DashboardStats: ...
    def messages_page(self, case: Path, offset: int, limit: int,
                      text: str = "", status: str | None = None,
                      tz_hours: float = 7.0) -> PageResult: ...
    def contacts_page(self, case: Path, offset: int, limit: int,
                      text: str = "", tz_hours: float = 7.0) -> PageResult: ...
    def calls_page(self, case: Path, offset: int, limit: int,
                   text: str = "", tz_hours: float = 7.0) -> PageResult: ...
    def message_count(self, case: Path, text: str = "",
                      status: str | None = None,
                      tz_hours: float = 7.0) -> int: ...
    def meta(self, case: Path) -> dict: ...
    def open_case(self, path: Path) -> CaseSummary | None: ...
    def delete_case(self, path: Path) -> dict: ...


# --------------------------------------------------------------------------- #
# Tác vụ nền (QThread worker gọi vào core/jobs.py)
# --------------------------------------------------------------------------- #
JobListener = Callable[[str, object], None]   # (event, payload)
# event: 'log' | 'progress' | 'status' | 'done' | 'error' | 'cancelled'


class JobRunner(Protocol):
    """Chạy tác vụ nặng (phân tích / xuất / báo cáo) trên QThread."""
    def analyze(self, req, listener: JobListener) -> int: ...
    def export(self, req, audit_entries: list[dict],
               listener: JobListener) -> int: ...
    def report(self, req, listener: JobListener) -> int: ...
    def extract_file(self, archive: Path, member: str, dest: Path,
                     listener: JobListener) -> int: ...
    def extract_prefix(self, archive: Path, prefix: str, dest: Path,
                       listener: JobListener) -> int: ...
    def cancel(self, job_id: int) -> None: ...
    def active(self) -> list[dict]: ...


# --------------------------------------------------------------------------- #
# Cấu hình người dùng
# --------------------------------------------------------------------------- #
class SettingsStore(Protocol):
    """Lưu/đọc cấu hình người dùng (QSettings, JSON…)."""
    def get(self, key: str, default: str = "") -> str: ...
    def set(self, key: str, value: str) -> None: ...
    def all(self) -> dict[str, str]: ...


# --------------------------------------------------------------------------- #
# Đăng nhập (bắt buộc trước khi xuất dữ liệu / tạo báo cáo)
# --------------------------------------------------------------------------- #
class AuthError(Exception):
    """Lỗi đăng nhập (sai mật khẩu, mất mạng, thiếu cấu hình…)."""


class AuthService(Protocol):
    """Cổng đăng nhập: giao diện chỉ biết Protocol này, không biết Firebase."""

    def is_configured(self) -> bool: ...
    def config_hint(self) -> str: ...
    def sign_in(self, email: str, password: str) -> UserAccount: ...
    def register(self, email: str, password: str) -> UserAccount: ...
    def refresh(self, account: UserAccount) -> UserAccount: ...
    def sign_out(self) -> None: ...
    def current(self) -> UserAccount | None: ...


class AccountStore(Protocol):
    """Lưu tài khoản đã đăng nhập giữa các lần chạy."""

    def load(self) -> UserAccount | None: ...
    def save(self, account: UserAccount) -> None: ...
    def clear(self) -> None: ...


# --------------------------------------------------------------------------- #
# Đồng hồ (để test được)
# --------------------------------------------------------------------------- #
class Clock(Protocol):
    def now(self) -> float: ...