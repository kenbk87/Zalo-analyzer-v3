"""Hộp thoại dùng chung (xuất dữ liệu, chi tiết bản ghi, đăng nhập)."""
from __future__ import annotations

from .case_close import CloseCaseDialog
from .case_history import CaseHistoryDialog
from .case_info import CaseInfoDialog
from .case_create import NewCaseDialog
from .detail import RecordDetailDialog
from .export import ExportDialog
from .login import LoginDialog
from .password import PasswordDialog
from .password_recovery import PasswordRecoveryDialog

__all__ = ["CaseHistoryDialog", "CaseInfoDialog", "CloseCaseDialog",
           "ExportDialog", "LoginDialog", "NewCaseDialog", "PasswordDialog",
           "PasswordRecoveryDialog", "RecordDetailDialog"]
