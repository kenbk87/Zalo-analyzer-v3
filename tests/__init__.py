"""Bộ test của Zalo Analyzer.

Bảo vệ thư mục dữ liệu thật: nếu máy có sẵn %LOCALAPPDATA%\\ZaloAnalyzer thì `AppContext`
đang chạy không tham số sẽ dùng đúng thư mục đó. Trỏ toàn bộ test sang thư mục tạm
trước khi module nào đọc biến môi trường, để không ghi case/cache vào dữ liệu thật và
 không tạo thư mục `data/` trong repo.
"""
from __future__ import annotations

import os
import tempfile
from pathlib import Path

if not os.environ.get("ZALO_ANALYZER_DATA"):
    os.environ["ZALO_ANALYZER_DATA"] = str(
        Path(tempfile.gettempdir()) / "zalo_analyzer_tests")
