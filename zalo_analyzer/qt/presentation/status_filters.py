"""Bộ lọc trạng thái dùng chung, lấy đúng nhãn mà CaseStore lưu trong DB.

Trước đây mỗi trang tự khai báo nhãn ("Đã xóa", "Đã sửa"…) trong khi dữ liệu
được lưu bằng nhãn đầy đủ ("Đã bị xóa", "Đã bị sửa/thu hồi"), nên bộ lọc
luôn trả về 0 dòng. Mọi trang phải lấy lựa chọn từ module này để không lệch.
"""
from __future__ import annotations

from zalo_analyzer.core.recovery.labels import (
    STATUS_ATTR,
    STATUS_DELETED,
    STATUS_EDITED,
    STATUS_SEEN,
    STATUS_SENT,
)

ALL_RECORDS = "Tất cả bản ghi"
RESTORED_ONLY = "Chỉ bản phục hồi"

#: (nhãn hiển thị, giá trị lọc). Nhãn trùng đúng chuỗi đã lưu để người dùng
#: đối chiếu được với cột Trạng thái; giá trị None = không lọc, "*" = chỉ bản phục hồi.
STATUS_CHOICES: list[tuple[str, str | None]] = [
    (ALL_RECORDS, None),
    (STATUS_DELETED, STATUS_DELETED),
    (STATUS_EDITED, STATUS_EDITED),
    (STATUS_SENT, STATUS_SENT),
    (STATUS_SEEN, STATUS_SEEN),
    (STATUS_ATTR, STATUS_ATTR),
    (RESTORED_ONLY, "*"),
]

__all__ = ["ALL_RECORDS", "RESTORED_ONLY", "STATUS_CHOICES"]
