"""Xác định tệp đính kèm của tin nhắn và kiểm tra tệp đó có trong ảnh hay không.

Cột LocalPath của tin nhắn là đường dẫn TRÊN THIẾT BỊ (vd. /storage/emulated/0/.../abc.jpg), còn tệp thực tế nằm
trong thư mục media của ảnh. Hai bên được ghép theo TÊN TỆP (không phân biệt hoa/thường).
"""
from __future__ import annotations

import os
import re
from collections.abc import Iterable
from pathlib import Path

from zalo_analyzer.core.models import AttachmentSource, Message

NOT_IN_IMAGE = " (không có trong ảnh)"
OUTGOING, INCOMING = "Gửi", "Nhận"
_SPLIT = re.compile(r"[\\/]")

# attachment_files: tên tệp (chữ thường) -> (chỉ số nguồn trong ParseResult.attachments, đường dẫn tương đối trong nguồn)
AttachmentIndex = dict[str, tuple[int, str]]


def basename_of(local_path: str) -> str:
    p = (local_path or "").strip()
    return _SPLIT.split(p)[-1].strip() if p else ""


def referenced_basenames(messages: Iterable[Message]) -> set[str]:
    """Tên tệp (chữ thường) mà các tin nhắn nhắc tới qua LocalPath."""
    out: set[str] = set()
    for m in messages:
        base = basename_of(m.local_path)
        if base:
            out.add(base.lower())
    return out


def resolve_attachment(local_path: str, files: AttachmentIndex, have_sources: bool) -> tuple[str, str | None]:
    """-> (văn bản hiển thị, tham chiếu 'chỉ_số<TAB>đường_dẫn' nếu tìm thấy trong ảnh).

    Chỉ ghi "(không có trong ảnh)" khi thật sự có nguồn media để đối chiếu; nếu không có nguồn nào thì không kết luận.
    """
    base = basename_of(local_path)
    if not base:
        return "", None
    hit = files.get(base.lower())
    if hit:
        return base, f"{hit[0]}\t{hit[1]}"
    return (base + NOT_IN_IMAGE if have_sources else base), None


def direction_ids(sender_id, account_id) -> str:
    """Gửi đi (do chủ thiết bị gửi) hay Nhận, tính từ hai mã số. Rỗng nếu không xác định được."""
    if sender_id is None or account_id is None:
        return ""
    return OUTGOING if sender_id == account_id else INCOMING


def direction_of(m: Message) -> str:
    """Gửi đi (do chủ thiết bị gửi) hay Nhận. Rỗng nếu không xác định được."""
    return direction_ids(m.sender_id, m.account_id)


def index_directory(root: Path, source_index: int, out: AttachmentIndex) -> None:
    for cur, _dirs, names in os.walk(root):
        for n in names:
            rel = (Path(cur) / n).relative_to(root).as_posix()
            out.setdefault(n.lower(), (source_index, rel))


def index_archive_names(names: Iterable[str], sources: list[AttachmentSource], out: AttachmentIndex) -> None:
    """Dựng chỉ mục từ danh sách tên trong archive (không cần giải nén)."""
    names = list(names)
    for idx, src in enumerate(sources):
        if src.archive_prefix is None:
            continue
        low = src.archive_prefix.rstrip("/").lower() + "/"
        for n in names:
            if n.lower().startswith(low):
                rel = n[len(low):]
                out.setdefault(rel.rsplit("/", 1)[-1].lower(), (idx, rel))


def build_directory_index(sources: list[AttachmentSource]) -> AttachmentIndex:
    out: AttachmentIndex = {}
    for idx, src in enumerate(sources):
        if src.path is not None and src.path.is_dir():
            index_directory(src.path, idx, out)
    return out


def keep_used_sources(sources: list[AttachmentSource], files: AttachmentIndex,
                      used_names: Iterable[str]) -> tuple[list[AttachmentSource], AttachmentIndex]:
    """Chỉ giữ những nguồn đính kèm có tệp được tin nhắn nhắc tới, rồi đánh số lại tham chiếu.

    Ảnh điện thoại thường có nhiều thư mục media (Pictures/Zalo, Zalo/Pictures, files của ứng dụng...).
    Xuất tất cả sẽ kéo theo hàng loạt tệp không liên quan tới vụ việc, nên chỉ thư mục nào có ít nhất một
    tệp được LocalPath của tin nhắn nhắc tới mới được giữ lại. Khi không tin nhắn nào nhắc tới tệp nào (ảnh
    không có cột LocalPath) thì giữ nguyên mọi nguồn để không làm mất dữ liệu.
    """
    used = {n for n in used_names if n}
    if not used or not sources:
        return sources, files
    hit = [0] * len(sources)
    for base, (idx, _rel) in files.items():
        if base in used:
            hit[idx] += 1
    keep = [i for i, n in enumerate(hit) if n]
    if not keep:                       # có nhắc tới tệp nhưng không nguồn nào có tệp đó: giữ nguyên để còn báo thiếu
        return sources, files
    remap = {old: new for new, old in enumerate(keep)}
    return ([sources[i] for i in keep],
            {base: (remap[idx], rel) for base, (idx, rel) in files.items() if idx in remap})
