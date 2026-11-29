"""Lưu cài đặt người dùng (giao diện, múi giờ, thư mục gần nhất) vào ~/.zalo_analyzer/settings.json."""
from __future__ import annotations

import json
import os
from pathlib import Path

DEFAULTS = {
    "dark": True,
    "tz": "UTC+7",
    "format": "xlsx",
    "with_attachments": True,
    "last_source_dir": "",
    "last_workdir": "",
    "last_export_dir": "",
    "full_extract": False,
    "recover": True,
    "theme_dir": "",
    "show_thumbs": False,             # mặc định không bật ảnh thu nhỏ: dòng thấp, thấy được nhiều tin một lúc
    "row_height": 22,                 # chiều cao dòng bảng tin nhắn (điểm); chỉnh trong menu Xem
}


def settings_path() -> Path:
    override = os.environ.get("ZALO_ANALYZER_SETTINGS")
    return Path(override) if override else Path.home() / ".zalo_analyzer" / "settings.json"


def load_settings() -> dict:
    data = dict(DEFAULTS)
    try:
        loaded = json.loads(settings_path().read_text(encoding="utf-8"))
        if isinstance(loaded, dict):
            data.update({k: v for k, v in loaded.items() if k in DEFAULTS})
    except (OSError, ValueError):
        pass
    return data


def save_settings(data: dict) -> None:
    path = settings_path()
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps({k: data.get(k, v) for k, v in DEFAULTS.items()},
                                   ensure_ascii=False, indent=2), encoding="utf-8")
    except OSError:
        pass  # không lưu được cài đặt không phải lỗi nghiêm trọng
