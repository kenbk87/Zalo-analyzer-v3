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
# Dấu phân cách do công cụ pháp chứng khác dùng khi đặt tên tệp đính kèm (UFED/XRY thay "/" bằng ")")
_TAIL = re.compile(r"[()\[\]]")

# attachment_files: tên tệp (chữ thường) -> (chỉ số nguồn trong ParseResult.attachments, đường dẫn tương đối trong nguồn)
# Khóa có thể là tên đầy đủ ("anh.jpg") hoặc phần gốc tên có tiền tố STEM_KEY ("anh"): Zalo PC ghi trong DB
# "...jpg" nhưng trên đĩa giữ ảnh nén "...jxl" CÙNG GỐC TÊN, nên chỉ so tên đầy đủ sẽ bỏ sót một nửa số tệp.
AttachmentIndex = dict[str, tuple[int, str]]
STEM_KEY = "\x00stem:"
# Thư mục ảnh thu nhỏ (Zalo PC: `richThumb`; Android/iOS: `Thumb`, `.thumbnails`...): chỉ dùng khi thiếu bản thật.
_THUMB_DIRS = frozenset({"thumb", "thumbs", "thumbnail", "thumbnails", "richthumb", ".thumbnails"})
# Khóa của ảnh thu nhỏ nằm ở không gian riêng: bản thật luôn thắng, kể cả khi chỉ bản thu nhỏ đúng đuôi tệp.
THUMB_KEY = "\x00thumb:"


def stem_of(name: str) -> str:
    """Phần gốc tên tệp, chữ thường ("anh.jpg" -> "anh"); tên không có dấu chấm giữ nguyên."""
    low = (name or "").strip().lower()
    return low.rsplit(".", 1)[0] if "." in low else low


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


def resolve_attachment(local_path: str, files: AttachmentIndex, have_sources: bool,
                       base_dir: str | Path | None = None) -> tuple[str, str | None]:
    """-> (văn bản hiển thị, tham chiếu 'chỉ_số<TAB>đường_dẫn' nếu tìm thấy trong ảnh).

    Chỉ ghi "(không có trong ảnh)" khi thật sự có nguồn media để đối chiếu; nếu không có nguồn nào thì không kết luận.
    `base_dir` là thư mục nguồn đang đọc: LocalPath có thể là đường dẫn tuyệt đối trên máy lấy dữ liệu
    (Zalo PC lưu sẵn đường dẫn tệp), khi đó tra thẳng tệp đó trước - nhưng chỉ khi nó nằm TRONG nguồn.
    """
    base = basename_of(local_path)
    if not base:
        return "", None
    if base_dir is not None:
        inside = source_relative(local_path, base_dir)
        if inside is not None:
            exact = {rel: idx for idx, rel in files.values()}.get(inside)
            if exact is not None:
                return base, f"{exact}\t{inside}"
    hit = _lookup(files, base)
    if hit:
        return base, f"{hit[0]}\t{hit[1]}"
    return (base + NOT_IN_IMAGE if have_sources else base), None


def source_relative(local_path: str, base_dir: str | Path | None) -> str | None:
    """Đường dẫn tương đối trong nguồn nếu `local_path` trỏ đúng một tệp nằm trong nguồn, ngược lại None."""
    text = (local_path or "").strip()
    if not text or base_dir is None:
        return None
    try:
        base = Path(base_dir).resolve()
        candidate = Path(text).resolve()
        candidate.relative_to(base)
    except (OSError, ValueError):          # đường dẫn của thiết bị khác (Android/iOS) hoặc ngoài nguồn
        return None
    return candidate.relative_to(base).as_posix() if candidate.is_file() else None


def direction_ids(sender_id, account_id) -> str:
    """Gửi đi (do chủ thiết bị gửi) hay Nhận, tính từ hai mã số. Rỗng nếu không xác định được."""
    if sender_id is None or account_id is None:
        return ""
    return OUTGOING if sender_id == account_id else INCOMING


def direction_of(m: Message) -> str:
    """Gửi đi (do chủ thiết bị gửi) hay Nhận. Rỗng nếu không xác định được."""
    return direction_ids(m.sender_id, m.account_id)


def index_directory(root: Path, source_index: int, out: AttachmentIndex) -> None:
    """Ghi chỉ mục mọi tệp dưới `root`: theo tên đầy đủ và theo phần gốc tên.

    Tệp thật được ưu tiên trước ảnh thu nhỏ: Zalo PC lưu ảnh lớn ở `picture/z<msgId>_<mã băm>.jxl` và ảnh
    thu nhỏ ở `richThumb/z<msgId>_<mã băm>.jpg` - trùng GỐC TÊN, còn DB lại ghi "...jpg" nên nếu quét theo
    thứ tự thư mục thì bản thu nhỏ sẽ chen mất ảnh thật.
    """
    entries: list[tuple[bool, str, str]] = []      # (là ảnh thu nhỏ, tên tệp, đường dẫn tương đối)
    for cur, _dirs, names in os.walk(root):
        rel_dir = Path(cur).relative_to(root).as_posix()
        thumb = _is_thumbnail(rel_dir)
        for n in names:
            rel = (Path(cur) / n).relative_to(root).as_posix()
            entries.append((thumb, n, rel))
    for thumb, name, rel in entries:
        prefix = THUMB_KEY if thumb else ""
        out.setdefault(prefix + name.lower(), (source_index, rel))
        # Bản gốc không kèm đuôi: tên đầy đủ luôn được ưu tiên, khóa gốc chỉ là phương án dự phòng.
        out.setdefault(prefix + STEM_KEY + stem_of(name), (source_index, rel))


def _is_thumbnail(rel_dir: str) -> bool:
    """Đường dẫn nằm trong thư mục ảnh thu nhỏ (`richThumb`, `Thumb`...)? """
    return any(part.lower() in _THUMB_DIRS for part in rel_dir.split("/") if part)


def _lookup(files: AttachmentIndex, base: str) -> tuple[int, str] | None:
    """Tra tệp của tên `base`: đúng tên đầy đủ trước, rồi tới phần gốc tên; ảnh thu nhỏ chỉ là phương án cuối."""
    name, stem = base.lower(), stem_of(base)
    for prefix in ("", THUMB_KEY):
        hit = files.get(prefix + name) or files.get(prefix + STEM_KEY + stem)
        if hit:
            return hit
    return None


def index_archive_names(names: Iterable[str], sources: list[AttachmentSource], out: AttachmentIndex) -> None:
    """Dựng chỉ mục từ danh sách tên trong archive (không cần giải nén).

    Dùng đúng quy tắc của `index_directory` (tên đầy đủ, phần gốc tên, ưu tiên ảnh thật): cùng một dữ liệu
    điện thoại, dù nộp dưới dạng thư mục đã giải nén hay file tar/zip, phải cho ra cùng danh sách tệp đính kèm.
    """
    names = list(names)
    for idx, src in enumerate(sources):
        if src.archive_prefix is None:
            continue
        low = src.archive_prefix.rstrip("/").lower() + "/"
        for n in names:
            if not n.lower().startswith(low):
                continue
            rel = n[len(low):]
            name = rel.rsplit("/", 1)[-1]
            # Ảnh thu nhỏ nằm ở không gian khóa riêng: chỉ dùng khi thư mục không có bản thật.
            prefix = THUMB_KEY if _is_thumbnail(rel.rpartition("/")[0]) else ""
            out.setdefault(prefix + name.lower(), (idx, rel))
            out.setdefault(prefix + STEM_KEY + stem_of(name), (idx, rel))


def build_directory_index(sources: list[AttachmentSource]) -> AttachmentIndex:
    out: AttachmentIndex = {}
    for idx, src in enumerate(sources):
        if src.path is not None and src.path.is_dir():
            index_directory(src.path, idx, out)
    return out


def _names_and_stems(names: Iterable[str]) -> tuple[set[str], set[str]]:
    """Tên so khớp công cụ đọc được: tên đầy đủ (có đuôi) và phần gốc tên, đều ở dạng chữ thường.

    Công cụ khác lưu tệp bằng tên tự do — UFED/XRY đặt tên `(root)storage_emulated_0_DCIM_Camera_<tên gốc>`
    (`)` thay cho `/`), nên phần gốc tên lấy tới dấu chấm ĐẦU TIÊN chứ không phải dấu chấm cuối.
    """
    out: set[str] = set()
    stems: set[str] = set()
    for n in names:
        low = (n or "").strip().lower()
        low = low.replace("\\", "/").rsplit("/", 1)[-1]
        if not low:
            continue
        out.add(low)
        base = low.replace("(", ").").replace("[", "}.")
        stems.add(stem_of(low))
        stems.add(base.split(".", 1)[0])
    stems.discard("")
    return out, stems


def _edge_stems(name: str) -> set[str]:
    """Các tên ghép được từ một tên tệp do công cụ khác đặt.

    UFED/XRY đổi "/" thành ")" và đặt tên `(root)storage_emulated_0_DCIM_Camera_20200604_152545`; cách đặt
    tên khác lại chèn tên gốc vào giữa chính đường dẫn cũ, nên xét mọi đoạn tách bởi dấu ngoặc: cả đoạn
    đầu, đoạn cuối lẫn phần đuôi sau mỗi dấu chia.
    """
    low = (name or "").replace("\\", "/").rsplit("/", 1)[-1].lower()
    parts = [p for p in _TAIL.split(low) if p]
    out = {stem_of(low)}
    for p in parts:
        out.add(stem_of(p))
        for i in range(1, len(p) + 1):
            out.add(stem_of(p[i:]))
    return {s.strip(" _-") for s in out if s.strip(" _-")}


def _key_matches(key: str, used: set[str], used_stems: set[str]) -> bool:
    """Khóa chỉ mục (`tên`, `STEM_KEY+stem`, có thể kèm THUMB_KEY) có ứng với tên nào tin nhắn nhắc tới?"""
    base = key[len(THUMB_KEY):] if key.startswith(THUMB_KEY) else key
    name = base[len(STEM_KEY):] if base.startswith(STEM_KEY) else base
    if name in used_stems:
        return True
    if name in used:
        return True
    # Tên do công cụ khác đặt ("(root)storage_emulated_0_DCIM_Camera_<tên gốc>"): so các đoạn đuôi của tên,
    # nhờ vậy ghép được cả khi tên gốc bị chèn vào giữa đường dẫn cũ.
    return any(part in used_stems for part in _edge_stems(name))


def keep_used_sources(sources: list[AttachmentSource], files: AttachmentIndex,
                      used_names: Iterable[str]) -> tuple[list[AttachmentSource], AttachmentIndex]:
    """Chỉ giữ những nguồn đính kèm có tệp được tin nhắn nhắc tới, rồi đánh số lại tham chiếu.

    Ảnh điện thoại thường có nhiều thư mục media (Pictures/Zalo, Zalo/Pictures, files của ứng dụng...).
    Xuất tất cả sẽ kéo theo hàng loạt tệp không liên quan tới vụ việc, nên chỉ thư mục nào có ít nhất một
    tệp được LocalPath của tin nhắn nhắc tới mới được giữ lại. Khi không tin nhắn nào nhắc tới tệp nào (ảnh
    không có cột LocalPath) thì giữ nguyên mọi nguồn để không làm mất dữ liệu.
    """
    used, used_stems = _names_and_stems(used_names)
    if not used or not sources:
        return sources, files          # DB không nêu tệp nào (ảnh thiếu cột LocalPath): giữ mọi nguồn
    hit = [0] * len(sources)
    for key, (idx, _rel) in files.items():
        # Đếm cả khóa theo phần gốc tên (và ảnh thu nhỏ): Zalo PC ghi "...jpg" trong DB còn đĩa giữ "...jxl",
        # nếu chỉ đếm tên đầy đủ thì thư mục media chỉ có tệp khớp theo gốc tên sẽ bị loại oan.
        if _key_matches(key, used, used_stems):
            hit[idx] += 1
    keep = [i for i, n in enumerate(hit) if n]
    if not keep:                       # có nhắc tới tệp nhưng không nguồn nào có tệp đó: giữ nguyên để còn báo thiếu
        return sources, files
    remap = {old: new for new, old in enumerate(keep)}
    return ([sources[i] for i in keep],
            {base: (remap[idx], rel) for base, (idx, rel) in files.items() if idx in remap})
