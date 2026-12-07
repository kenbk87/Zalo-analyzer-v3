"""Từ vựng trạng thái của bản ghi phục hồi - MỘT nơi duy nhất để đổi nhãn, giải thích và bộ lọc.

Nguyên tắc bắt buộc: nhãn chỉ được nêu điều QUAN SÁT ĐƯỢC từ chính dữ liệu, không suy ra ý nghĩa của
cột/giá trị từ tên cột hay từ ngữ cảnh xung quanh (đã từng gắn nhầm "Đã bị xóa" cho dòng có
`status = 3, cmd = 12500` - những tin này vẫn hiển thị bình thường trong ứng dụng Zalo).

Ba trạng thái và căn cứ của từng trạng thái:
  * "Đã bị xóa"         - dòng đọc được từ vùng vật lý (WAL, journal, freeblock, freelist) mà bảng hiện
                          hành KHÔNG còn rowid đó.
  * "Đã bị sửa/thu hồi" - cùng rowid vẫn còn nhưng cột nội dung khác bản hiện tại: bản phục hồi chính là
                          nội dung TRƯỚC khi thay đổi.
  * "Đổi thuộc tính"    - cùng rowid, nội dung y nguyên, chỉ cột khác nội dung thay đổi; ghi chú nêu đúng
                          cột và giá trị trước -> hiện tại để người đọc tự kết luận.

Nhãn cũ (hồ sơ schema <= 3) "Đã gửi"/"Đã xem" đã bị bỏ: chúng suy ra TỪ TÊN CỘT (`Status`, `IsRead`...) và
người dùng không kiểm chứng được. Hồ sơ cũ vẫn đọc bình thường: `normalize()` quy chúng về "Đổi thuộc tính"
khi hiển thị/xuất, `matches()` cho bộ lọc tìm được cả nhãn cũ, nên không còn khẳng định sai nào bị hiện ra.

Bảng `VALUE_LABELS` (tuỳ chọn) chỉ bổ sung cách DIỄN GIẢI trong ghi chú; nhãn trạng thái luôn nằm trong
`STATUSES` để bộ lọc, thẻ thống kê và số liệu trong hồ sơ không bao giờ lệch nhau.
"""
from __future__ import annotations

import re
from dataclasses import dataclass


@dataclass(frozen=True)
class Status:
    """Một trạng thái phục hồi. Danh sách `STATUSES` là đóng: chỉ các nhãn này được ghi vào hồ sơ."""

    key: str      # hậu tố khoá meta: recovered_<key>
    label: str    # chuỗi lưu ở cột `status`, đồng thời là giá trị lọc và nhãn hiển thị
    card: str     # nhãn ngắn cho thẻ thống kê
    basis: str    # căn cứ quan sát được, dùng cho tài liệu và chú thích giao diện


DELETED = Status("deleted", "Đã bị xóa", "Đã xóa", "Dòng không còn trong bảng hiện hành của CSDL.")
EDITED = Status("edited", "Đã bị sửa/thu hồi", "Đã sửa/thu hồi", "Cột nội dung khác bản hiện tại.")
CHANGED = Status("changed", "Đổi thuộc tính", "Đổi thuộc tính", "Chỉ cột khác nội dung thay đổi.")

STATUSES: tuple[Status, ...] = (DELETED, EDITED, CHANGED)

#: Nhãn đầy đủ (giá trị cột `status` và giá trị lọc).
STATUS_DELETED = DELETED.label
STATUS_EDITED = EDITED.label
STATUS_ATTR = CHANGED.label
LABELS: tuple[str, ...] = tuple(s.label for s in STATUSES)

ALL_RECOVERED = "Tất cả tin phục hồi"

#: Nhãn của hồ sơ tạo bởi schema <= 3 -> nhãn tương đương trong từ vựng hiện hành.
LEGACY_STATUSES: dict[str, str] = {"Đã gửi": CHANGED.label, "Đã xem": CHANGED.label}

#: Tuỳ chọn: {"tên cột": {giá trị: cách diễn giải}} - chỉ dùng trong ghi chú, KHÔNG đổi nhãn.
#:   ví dụ VALUE_LABELS = {"status": {1: "đã gửi", 2: "đã nhận", 3: "đã xem"}}
VALUE_LABELS: dict[str, dict[object, str]] = {}

_READ_TOKENS = {"seen", "read", "unread", "viewed", "readed", "isread", "isseen"}
_SENT_TOKENS = {"status", "state", "send", "sent", "sending", "deliver", "delivered", "delivery", "ack", "sendstatus"}
_CLIP = 160


def normalize(label: str) -> str:
    """Quy nhãn cũ về từ vựng hiện hành; nhãn không biết thì giữ nguyên."""
    return LEGACY_STATUSES.get(label, label)


def matches(label: str) -> tuple[str, ...]:
    """Các giá trị cột `status` cần lấy khi lọc theo `label` (gồm cả nhãn cũ cùng nghĩa)."""
    return (label, *[old for old, new in LEGACY_STATUSES.items() if new == label and old != label])


def status_of(label: str) -> Status | None:
    """Trạng thái tương ứng với một nhãn đã lưu (đã quy nhãn cũ); None nếu lạ."""
    current = normalize(label)
    return next((s for s in STATUSES if s.label == current), None)


def _tokens(name: str) -> list[str]:
    return [t.lower() for t in re.findall(r"[A-Z]?[a-z]+|[A-Z]+(?![a-z])|\d+", name)]


def column_kind(name: str) -> str:
    """'seen' | 'sent' | 'other' - CHỈ suy ra từ tên cột, dùng để gợi ý trong ghi chú (không dùng cho nhãn)."""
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


def _name_hint(pairs: list[tuple[str, object, object]]) -> str:
    """Câu nhắc khi cột bị đổi có tên gợi ý trạng thái gửi/xem - nêu rõ đây chỉ là gợi ý từ TÊN CỘT."""
    kinds = {column_kind(c) for c, _o, _n in pairs}
    if "seen" in kinds and "sent" in kinds:
        what = "trạng thái gửi và xem/đọc"
    elif "seen" in kinds:
        what = "trạng thái xem/đọc"
    elif "sent" in kinds:
        what = "trạng thái gửi"
    else:
        return ""
    return (f" Tên cột gợi ý đây là cột {what}, nhưng ý nghĩa từng giá trị chưa được kiểm chứng "
            f"nên không được dùng để kết luận tin đã gửi/đã xem.")


def _value_hint(pairs: list[tuple[str, object, object]]) -> str:
    """Câu diễn giải giá trị theo VALUE_LABELS (do người dùng khai báo), nếu có."""
    parts = []
    for column, old, new in pairs:
        mapping = VALUE_LABELS.get(column.lower())
        if not mapping:
            continue
        before, after = mapping.get(old), mapping.get(new)
        if before or after:
            parts.append(f"«{column}»: {_clip(old)} = {before or _clip(old)} → {_clip(new)} = {after or _clip(new)}")
    if not parts:
        return ""
    return " Diễn giải theo bảng giá trị đã khai báo: " + "; ".join(parts) + "."


def describe(kind: str, rowid: int | None, columns: list[str], values: tuple, live: tuple | None,
             changed: tuple[str, ...], content_col: str, labels: dict[str, str]) -> tuple[str, str]:
    """Trả về (nhãn trạng thái, giải thích đầy đủ) cho một bản ghi phục hồi.

    `values`/`live` sắp theo thứ tự `columns`; `labels` chỉ là tên cột hiển thị thân thiện.
    """
    rid = f" (rowid {rowid})" if rowid is not None else ""
    if kind == "deleted":
        return DELETED.label, f"Tin nhắn này không còn trong cơ sở dữ liệu hiện tại{rid}."

    idx = {c: i for i, c in enumerate(columns)}

    def lab(column: str) -> str:        # nhãn cột hiển thị cho người đọc
        return labels.get(column) or column

    pairs = [(c, values[idx[c]], live[idx[c]] if live is not None else None) for c in changed if c in idx]

    if content_col in changed:
        now = _clip(live[idx[content_col]]) if live is not None and content_col in idx else ""
        other = [lab(c) for c in changed if c != content_col]
        extra = f" Đồng thời đổi: {', '.join(other)}." if other else ""
        return EDITED.label, (f"Đây là nội dung TRƯỚC khi bị sửa hoặc thu hồi{rid}. "
                              f"Hiện tại trong cơ sở dữ liệu, tin này là: «{now}».{extra}")

    detail = "; ".join(f"«{lab(c)}»: {_clip(old)} → {_clip(new)}" for c, old, new in pairs[:6]) or "thuộc tính khác"
    note = (f"Bản ghi cũ của tin nhắn{rid}; nội dung giữ nguyên. Cột thay đổi (trước → hiện tại): {detail}. "
            f"Đây là phiên bản trước khi thay đổi, không phải tin bị xóa hay sửa nội dung.")
    return CHANGED.label, note + _value_hint(pairs) + _name_hint(pairs)


__all__ = [
    "ALL_RECOVERED", "CHANGED", "DELETED", "EDITED", "LABELS", "LEGACY_STATUSES", "STATUSES", "Status",
    "STATUS_ATTR", "STATUS_DELETED", "STATUS_EDITED", "VALUE_LABELS", "column_kind", "describe",
    "matches", "normalize", "status_of",
]
