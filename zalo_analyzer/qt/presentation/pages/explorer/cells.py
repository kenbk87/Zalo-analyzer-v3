"""Chuyển bản ghi thô từ case DB thành các ô văn bản cho bảng."""
from __future__ import annotations


def fmt_int(n: int) -> str:
    return f"{n:,}".replace(",", ".")



def message_cells(row: tuple) -> list[str]:
    (rid, time, direction, status, sender, receiver, content,
     attachment, note, conv, sid, _origin) = row
    # Danh bạ chưa có tên thì hiện UIN của người gửi thay vì ô trống.
    return [str(rid), time, direction, status or "—", sender or sid, receiver,
            content.replace("\n", " "), attachment, conv]


def contact_cells(row: tuple) -> list[str]:
    uid, name, phone, messages, sent, last, _source = row
    return [uid, name, uid, phone, fmt_int(int(messages)), fmt_int(int(sent)), last]


def call_cells(row: tuple) -> list[str]:
    return [str(v) if v is not None else "" for v in row]
