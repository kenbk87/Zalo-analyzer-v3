"""Nhãn trạng thái và lời giải thích cho tin nhắn phục hồi (một nơi duy nhất để đổi cách diễn đạt).

Cách xác định trạng thái của một bản ghi CŨ (cùng rowid vẫn còn trong CSDL hiện tại) - so sánh TẤT CẢ các cột:
  * nội dung khác                         -> "Đã bị sửa/thu hồi"
  * chỉ khác cột liên quan đến XEM/ĐỌC    -> "Đã xem"
  * chỉ khác cột liên quan đến GỬI/trạng thái -> "Đã gửi"
  * chỉ khác cột khác                     -> "Đổi thuộc tính"

LƯU Ý QUAN TRỌNG: việc nhận diện cột "xem"/"gửi" dựa vào TÊN CỘT (vd. IsRead, SeenStatus, Status...), vì không có tài liệu
chính thức về schema của Zalo. Nếu biết ý nghĩa của giá trị (vd. Status: 1=đã gửi, 2=đã nhận, 3=đã xem) hãy khai báo
trong VALUE_LABELS: khi đó nhãn lấy theo ĐÚNG giá trị của bản ghi cũ (vd. "Đã gửi") và phần giải thích nêu giá trị hiện tại.
"""
from __future__ import annotations

import re

STATUS_DELETED = "Đã bị xóa"
STATUS_EDITED = "Đã bị sửa/thu hồi"
STATUS_SENT = "Đã gửi"
STATUS_SEEN = "Đã xem"
STATUS_ATTR = "Đổi thuộc tính"
ALL_RECOVERED = "Tất cả tin phục hồi"
STATUSES = (STATUS_DELETED, STATUS_EDITED, STATUS_SENT, STATUS_SEEN, STATUS_ATTR)
STATE_STATUSES = (STATUS_SENT, STATUS_SEEN, STATUS_ATTR)       # bản cũ của tin chỉ thay đổi trạng thái/thuộc tính

# Ví dụ (bỏ ghi chú và điền đúng khi đã biết ý nghĩa giá trị):
#   VALUE_LABELS = {"status": {1: "Đã gửi", 2: "Đã nhận", 3: "Đã xem"}}
VALUE_LABELS: dict[str, dict[object, str]] = {}

_READ_TOKENS = {"seen", "read", "unread", "viewed", "readed", "isread", "isseen"}
_SENT_TOKENS = {"status", "state", "send", "sent", "sending", "deliver", "delivered", "delivery", "ack", "sendstatus"}
_CLIP = 160


def _tokens(name: str) -> list[str]:
    return [t.lower() for t in re.findall(r"[A-Z]?[a-z]+|[A-Z]+(?![a-z])|\d+", name)]


def column_kind(name: str) -> str:
    """'seen' | 'sent' | 'other' - suy ra từ tên cột."""
    toks = set(_tokens(name))
    if toks & _READ_TOKENS:
        return "seen"
    if toks & _SENT_TOKENS:
        return "sent"
    return "other"


def _clip(value) -> str:
    text = "None" if value is None else str(value).replace("\n", " ")
    if isinstance(value, (bytes, bytearray)):
        text = f"<{len(value)} byte>"
    return text if len(text) <= _CLIP else text[:_CLIP] + "…"


def describe(kind: str, rowid: int | None, columns: list[str], values: tuple, live: tuple | None,
             changed: tuple[str, ...], content_col: str, labels: dict[str, str]) -> tuple[str, str]:
    """Trả về (trạng thái ngắn gọn, giải thích đầy đủ) cho một dòng phục hồi. `values`/`live` theo thứ tự `columns`."""
    rid = f" (rowid {rowid})" if rowid is not None else ""
    if kind == "deleted":
        return STATUS_DELETED, f"Tin nhắn này không còn trong cơ sở dữ liệu hiện tại{rid}."

    idx = {c: i for i, c in enumerate(columns)}
    def lab(column: str) -> str:        # nhãn cột hiển thị cho người đọc
        return labels.get(column) or column
    pairs = [(c, values[idx[c]], live[idx[c]] if live is not None else None) for c in changed if c in idx]

    if content_col in changed:
        now = _clip(live[idx[content_col]]) if live is not None and content_col in idx else ""
        other = [lab(c) for c in changed if c != content_col]
        extra = f" Đồng thời đổi: {', '.join(other)}." if other else ""
        return STATUS_EDITED, (f"Đây là nội dung TRƯỚC khi bị sửa hoặc thu hồi{rid}. "
                               f"Hiện tại trong cơ sở dữ liệu, tin này là: «{now}».{extra}")

    detail = "; ".join(f"«{lab(c)}»: {_clip(old)} → {_clip(new)}" for c, old, new in pairs[:6]) or "thuộc tính khác"
    kinds = {column_kind(c) for c, _o, _n in pairs}

    # Nếu đã khai báo ý nghĩa giá trị: nhãn lấy theo giá trị của bản ghi CŨ
    for c, old, new in pairs:
        mapping = VALUE_LABELS.get(c.lower())
        if mapping and old in mapping:
            now = mapping.get(new, _clip(new))
            return mapping[old], (f"Bản ghi cũ của tin nhắn{rid}: khi đó tin ở trạng thái «{mapping[old]}» "
                                  f"({lab(c)} = {_clip(old)}); hiện tại là «{now}». Nội dung giữ nguyên.")

    if "seen" in kinds:
        status, meaning = STATUS_SEEN, "Cột liên quan đến việc xem/đọc tin đã thay đổi"
    elif "sent" in kinds:
        status, meaning = STATUS_SENT, "Cột liên quan đến trạng thái gửi tin đã thay đổi"
    else:
        status, meaning = STATUS_ATTR, "Thuộc tính khác của tin đã thay đổi"
    return status, (f"Bản ghi cũ của tin nhắn{rid}; nội dung giữ nguyên. {meaning} (trước → hiện tại): {detail}. "
                    f"Đây là phiên bản trước khi thay đổi, không phải tin bị xóa hay sửa nội dung.")
