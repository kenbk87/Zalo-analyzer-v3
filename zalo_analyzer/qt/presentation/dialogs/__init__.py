"""Hộp thoại dùng chung (xuất dữ liệu, chi tiết bản ghi, đăng nhập)."""
from __future__ import annotations

from .detail_dialog import RecordDetailDialog
from .export_dialog import ExportDialog
from .login_dialog import LoginDialog

__all__ = ["ExportDialog", "LoginDialog", "RecordDetailDialog"]
