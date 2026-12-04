"""Hộp thoại dùng chung (xuất dữ liệu, chi tiết bản ghi, đăng nhập)."""
from __future__ import annotations

from .case_info import CaseInfoDialog
from .detail import RecordDetailDialog
from .export import ExportDialog
from .login import LoginDialog
from .password import PasswordDialog

__all__ = ["CaseInfoDialog", "ExportDialog", "LoginDialog", "PasswordDialog",
           "RecordDetailDialog"]
