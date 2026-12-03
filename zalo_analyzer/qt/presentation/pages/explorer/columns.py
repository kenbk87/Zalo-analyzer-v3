"""Mô tả cột và bộ lọc trạng thái cho 3 bảng dữ liệu vụ việc."""
from __future__ import annotations


PAGE_SIZE = 400


STATUS_CHOICES = [
    ("Tất cả bản ghi", None),
    ("Đã xóa", "Đã xóa"),
    ("Đã sửa", "Đã sửa"),
    ("Đã thu hồi", "Đã thu hồi"),
    ("Đã gửi", "Đã gửi"),
    ("Đã xem", "Đã xem"),
    ("Đổi thuộc tính", "Đổi thuộc tính"),
    ("Chỉ bản phục hồi", "*"),
]


def _c(key: str) -> str:
    return COLOR[current_theme()][key]


class Column:
    """Một cột của bảng dữ liệu: tiêu đề, độ rộng gợi ý, kiểu canh lề."""

    __slots__ = ("title", "width", "align", "content")

    def __init__(self, title: str, width: int, align: str = "left",
                 *, content: bool = False) -> None:
        self.title = title
        self.width = width
        self.align = align
        self.content = content


MESSAGE_COLUMNS = [
    Column("STT", 52, "center"),
    Column("Thời gian", 144),
    Column("Hướng", 74, "center"),
    Column("Trạng thái", 98, "center"),
    Column("Người gửi", 120),
    Column("Người nhận", 120),
    Column("Nội dung", 340, content=True),
    Column("Đính kèm", 78, "center"),
    Column("Hội thoại", 124),
]

CONTACT_COLUMNS = [
    Column("STT", 54, "center"),
    Column("Tên", 240, content=True),
    Column("Zalo ID", 150),
    Column("Điện thoại", 130),
    Column("Tin nhắn", 96, "center"),
    Column("Đã gửi", 88, "center"),
    Column("Lần cuối", 150),
]

CALL_COLUMNS = [
    Column("Thời gian", 146),
    Column("Hướng", 78, "center"),
    Column("Tên", 220, content=True),
    Column("Zalo ID", 150),
    Column("Loại", 116),
    Column("Thời lượng", 100, "center"),
    Column("Kết quả", 116, "center"),
    Column("Nguồn", 130),
]

MESSAGE_HEADERS = [c.title for c in MESSAGE_COLUMNS]
CONTACT_HEADERS = [c.title for c in CONTACT_COLUMNS]
CALL_HEADERS = [c.title for c in CALL_COLUMNS]
