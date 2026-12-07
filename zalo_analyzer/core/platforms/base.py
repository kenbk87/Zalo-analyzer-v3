"""Interface chung cho mọi nền tảng."""
from __future__ import annotations

from abc import ABC, abstractmethod
from pathlib import Path

from zalo_analyzer.core.evidence.fs_index import FsIndex
from zalo_analyzer.core.models import ParseResult
from zalo_analyzer.core.reporter import NULL_REPORTER, Reporter


class ParserError(Exception):
    """Lỗi nghiệp vụ khi phân tích (thiếu dữ liệu, schema lạ...)."""


class ZaloParser(ABC):
    platform: str = ""

    def __init__(self, index: FsIndex, base_dir: Path, reporter: Reporter = NULL_REPORTER, recover: bool = False,
                 sink=None, secret: str = ""):
        self.index = index
        self.base_dir = base_dir
        self.reporter = reporter
        self.recover = recover  # phục hồi tin nhắn đã xóa từ WAL/vùng trống
        self.sink = sink        # nếu có: mỗi hội thoại được đưa đi ngay (ghi case DB) thay vì giữ trong RAM
        self.secret = secret    # khóa giải mã do người dùng nhập (Zalo Desktop: UIN); không ghi log/lưu lại

    @abstractmethod
    def parse(self) -> ParseResult:
        """Trả về dữ liệu đã chuẩn hóa: tài khoản, danh bạ, tin nhắn, nguồn đính kèm."""
