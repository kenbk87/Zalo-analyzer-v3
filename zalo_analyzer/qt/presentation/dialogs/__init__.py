"""Hộp thoại dùng chung (xuất dữ liệu, chi tiết bản ghi, đăng nhập)."""
from __future__ import annotations

from .detail import RecordDetailDialog
from .export import ExportDialog
from .login import LoginDialog

__all__ = ["ExportDialog", "LoginDialog", "RecordDetailDialog"]
