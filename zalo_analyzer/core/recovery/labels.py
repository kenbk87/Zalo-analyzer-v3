"""Nhãn trạng thái và lời giải thích cho tin nhắn phục hồi (một nơi duy nhất để đổi cách diễn đạt)."""
from __future__ import annotations

STATUS_DELETED = "Đã bị xóa"
STATUS_EDITED = "Đã bị sửa/thu hồi"
STATUS_ATTR = "Chỉ đổi thuộc tính"
ALL_RECOVERED = "Tất cả tin phục hồi"
STATUSES = (STATUS_DELETED, STATUS_EDITED, STATUS_ATTR)

_CLIP = 160


def _clip(value) -> str:
    text = "" if value is None else str(value).replace("\n", " ")
    return text if len(text) <= _CLIP else text[:_CLIP] + "…"


def describe(kind: str, rowid: int | None, wanted: list[str], values: tuple, live: tuple | None,
             changed: tuple[str, ...], content_col: str, labels: dict[str, str]) -> tuple[str, str]:
    """Trả về (trạng thái ngắn gọn, giải thích đầy đủ) cho một dòng phục hồi.

    * Đã bị xóa          : dòng không còn trong CSDL hiện tại.
    * Đã bị sửa/thu hồi  : cùng rowid vẫn còn nhưng NỘI DUNG khác; dòng phục hồi là nội dung TRƯỚC khi đổi.
    * Chỉ đổi thuộc tính : cùng rowid, nội dung giữ nguyên, chỉ khác cột khác (vd. trạng thái gửi/xem, BinNet).
    """
    rid = f" (rowid {rowid})" if rowid is not None else ""
    if kind == "deleted":
        return STATUS_DELETED, f"Tin nhắn này không còn trong cơ sở dữ liệu hiện tại{rid}."
    changed_vn = ", ".join(labels.get(c, c) for c in changed)
    if content_col in changed:
        idx = wanted.index(content_col)
        now = _clip(live[idx]) if live is not None else ""
        other = [c for c in changed if c != content_col]
        extra = f" Đồng thời đổi: {', '.join(labels.get(c, c) for c in other)}." if other else ""
        return STATUS_EDITED, (f"Đây là nội dung TRƯỚC khi bị sửa hoặc thu hồi{rid}. "
                               f"Hiện tại trong cơ sở dữ liệu, tin này là: «{now}».{extra}")
    return STATUS_ATTR, (f"Nội dung giữ nguyên; bản ghi{rid} từng khác ở: {changed_vn or 'thuộc tính khác'} "
                         "(thường là cập nhật trạng thái gửi/xem). Không phải tin bị xóa hay sửa nội dung.")
