"""Mở tệp đính kèm bằng ứng dụng mặc định - có chặn các loại tệp có thể thực thi.

Tệp đính kèm là DỮ LIỆU CHỨNG CỨ từ thiết bị không tin cậy: chỉ mở trực tiếp ảnh/video/âm thanh/PDF/văn bản.
Mọi loại khác (exe, bat, js, html, apk, lnk...) KHÔNG được mở; chỉ hiện thư mục chứa tệp.
"""
from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path

SAFE_EXTENSIONS = {
    ".jpg", ".jpeg", ".png", ".gif", ".webp", ".bmp", ".heic", ".heif", ".tif", ".tiff",
    ".mp4", ".mov", ".avi", ".mkv", ".3gp", ".webm", ".m4v",
    ".mp3", ".m4a", ".aac", ".wav", ".amr", ".ogg", ".opus",
    ".pdf", ".txt",
}


def is_safe_to_open(path: str | Path) -> bool:
    return Path(path).suffix.lower() in SAFE_EXTENSIONS


def open_with_default_app(path: str | Path) -> None:
    p = str(path)
    if sys.platform.startswith("win"):
        os.startfile(p)  # type: ignore[attr-defined]  # noqa: S606
    elif sys.platform == "darwin":
        subprocess.Popen(["open", p])
    else:
        subprocess.Popen(["xdg-open", p])


def reveal_in_folder(path: str | Path) -> None:
    p = Path(path)
    if sys.platform.startswith("win"):
        subprocess.Popen(["explorer", "/select,", str(p)])
    elif sys.platform == "darwin":
        subprocess.Popen(["open", "-R", str(p)])
    else:
        subprocess.Popen(["xdg-open", str(p.parent)])


def open_attachment_file(path: str | Path) -> bool:
    """True nếu đã mở tệp; False nếu loại tệp không an toàn và chỉ hiện thư mục chứa nó."""
    if is_safe_to_open(path):
        open_with_default_app(path)
        return True
    reveal_in_folder(path)
    return False
