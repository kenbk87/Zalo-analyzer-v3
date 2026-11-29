"""Ảnh thu nhỏ cho tệp đính kèm. Tk không đọc được JPEG nên dùng Pillow để tạo PNG nhỏ, lưu đệm trên đĩa.

Chạy trong tiến trình nền (core/jobs.py: thumbs_job) nên không làm khựng giao diện.
"""
from __future__ import annotations

import hashlib
from pathlib import Path

THUMB_SIZE = 40          # nhỏ để dòng không cao quá: bảng còn thấy được nhiều tin một lúc
IMAGE_EXT = {".jpg", ".jpeg", ".png", ".gif", ".webp", ".bmp", ".tif", ".tiff"}
VIDEO_EXT = {".mp4", ".mov", ".avi", ".mkv", ".3gp", ".webm", ".m4v"}
AUDIO_EXT = {".mp3", ".m4a", ".aac", ".wav", ".amr", ".ogg", ".opus"}
DOC_EXT = {".pdf", ".txt", ".doc", ".docx", ".xls", ".xlsx", ".ppt", ".pptx"}
_ICONS = {"video": ("VIDEO", (190, 80, 80)), "audio": ("AUDIO", (80, 150, 110)), "doc": ("DOC", (80, 120, 190)),
          "other": ("FILE", (120, 125, 135)), "broken": ("?", (150, 110, 60))}


def pillow_available() -> bool:
    try:
        import PIL  # noqa: F401
        return True
    except ImportError:
        return False


def kind_of(name: str) -> str:
    ext = Path(name).suffix.lower()
    if ext in IMAGE_EXT:
        return "image"
    if ext in VIDEO_EXT:
        return "video"
    if ext in AUDIO_EXT:
        return "audio"
    if ext in DOC_EXT:
        return "doc"
    return "other"


def source_identity(src: dict) -> str:
    """Định danh ổn định của một nguồn đính kèm (thư mục thật hoặc thư mục trong ảnh nén)."""
    return src.get("path") or f"{src.get('archive')}!{src.get('archive_prefix')}"


def thumb_key(identity: str, rel: str, size: int = THUMB_SIZE) -> str:
    return hashlib.sha1(f"{identity}|{rel.lower()}|{size}".encode("utf-8")).hexdigest()[:20]


def thumb_path(cache_dir: str | Path, key: str) -> Path:
    return Path(cache_dir) / key[:2] / f"{key}.png"


def _placeholder(kind: str, size: int):
    from PIL import Image, ImageDraw, ImageFont
    label, color = _ICONS[kind]
    img = Image.new("RGBA", (size, size), (0, 0, 0, 0))
    d = ImageDraw.Draw(img)
    d.rounded_rectangle((2, 2, size - 3, size - 3), radius=9, fill=color + (255,))
    try:
        font = ImageFont.load_default(size=11 if len(label) > 2 else 20)
    except TypeError:                                   # Pillow cũ không có tham số size
        font = ImageFont.load_default()
    box = d.textbbox((0, 0), label, font=font)
    d.text(((size - (box[2] - box[0])) / 2 - box[0], (size - (box[3] - box[1])) / 2 - box[1]), label,
           fill=(255, 255, 255, 255), font=font)
    return img


def make_thumbnail(src: str | Path, dest: str | Path, size: int = THUMB_SIZE) -> str:
    """Tạo PNG vuông `size` px. Trả về 'image' | loại biểu tượng ('video', 'audio', 'doc', 'other', 'broken')."""
    from PIL import Image, ImageOps
    src, dest = Path(src), Path(dest)
    dest.parent.mkdir(parents=True, exist_ok=True)
    kind = kind_of(src.name)
    if kind == "image":
        try:
            with Image.open(src) as im:
                im.draft("RGB", (size * 2, size * 2))       # JPEG: giải mã ở độ phân giải thấp -> nhanh
                im = ImageOps.exif_transpose(im).convert("RGBA")
                im.thumbnail((size, size))
                canvas = Image.new("RGBA", (size, size), (0, 0, 0, 0))
                canvas.paste(im, ((size - im.width) // 2, (size - im.height) // 2), im)
            canvas.save(dest, "PNG")
            return "image"
        except Exception:  # noqa: BLE001 - ảnh hỏng/quá lớn/định dạng lạ: dùng biểu tượng, không dừng cả lô
            kind = "broken"
    _placeholder(kind, size).save(dest, "PNG")
    return kind
