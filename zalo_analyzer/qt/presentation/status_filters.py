"""Bộ lọc dùng chung cho bảng tin nhắn, khớp đúng dữ liệu CaseStore lưu.

Danh sách lựa chọn được SINH RA từ từ vựng trạng thái trong `core.recovery.labels`, nên thêm/bớt trạng thái
chỉ cần sửa một chỗ. Hai mục "Đã gửi"/"Đã nhận" lọc theo chiều tin nhắn (cột Hướng), không phải trạng thái
phục hồi; giá trị của chúng có tiền tố "@" để phân biệt với nhãn trạng thái.
"""
from __future__ import annotations

from zalo_analyzer.core.recovery.labels import STATUSES

ALL_RECORDS = "Tất cả bản ghi"
RESTORED_ONLY = "Chỉ bản phục hồi"

#: Giá trị lọc theo chiều tin nhắn; tiền tố '@' phân biệt với nhãn trạng thái.
DIRECTION_SENT = "@Gửi"
DIRECTION_RECEIVED = "@Nhận"

#: (nhãn hiển thị, giá trị lọc). Nhãn trạng thái trùng đúng chuỗi đã lưu để người
#: dùng đối chiếu được với cột Trạng thái; None = không lọc, "*" = chỉ bản phục hồi.
STATUS_CHOICES: list[tuple[str, str | None]] = [
    (ALL_RECORDS, None),
    *[(s.label, s.label) for s in STATUSES],
    ("Đã gửi", DIRECTION_SENT),
    ("Đã nhận", DIRECTION_RECEIVED),
    (RESTORED_ONLY, "*"),
]


def split_filter(value: str | None) -> tuple[str | None, str | None]:
    """Tách giá trị đã chọn thành (trạng thái, chiều gửi/nhận) cho truy vấn."""
    if not value:
        return None, None
    if value.startswith("@"):
        return None, value[1:]
    return value, None


__all__ = [
    "ALL_RECORDS", "DIRECTION_RECEIVED", "DIRECTION_SENT", "RESTORED_ONLY",
    "STATUS_CHOICES", "split_filter",
]
