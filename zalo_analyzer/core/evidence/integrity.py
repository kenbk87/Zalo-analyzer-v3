"""Toàn vẹn chứng cứ: hash SHA-256 và nhật ký thao tác (audit log)."""
from __future__ import annotations

import hashlib
import json
import platform
import sys
from datetime import datetime, timezone
from pathlib import Path
from typing import Callable

from zalo_analyzer.config.constants import APP_NAME, APP_VERSION


def sha256_file(path: str | Path, progress: Callable[[float], None] | None = None) -> str:
    p = Path(path)
    total = p.stat().st_size or 1
    h, done = hashlib.sha256(), 0
    with open(p, "rb") as fd:
        for chunk in iter(lambda: fd.read(4 * 1024 * 1024), b""):
            h.update(chunk)
            done += len(chunk)
            if progress:
                progress(round(done / total * 100, 2))
    return h.hexdigest()


def environment_info() -> dict:
    return {
        "tool": f"{APP_NAME} {APP_VERSION}",
        "python": sys.version.split()[0],
        "os": platform.platform(),
    }


class AuditLog:
    def __init__(self) -> None:
        self.entries: list[dict] = []
        self.add("start", environment_info())

    @classmethod
    def from_entries(cls, entries: list[dict]) -> "AuditLog":
        """Dựng lại nhật ký từ danh sách đã lưu (không thêm mục 'start' mới)."""
        obj = cls.__new__(cls)
        obj.entries = list(entries)
        return obj

    def add(self, action: str, detail: object = "") -> None:
        self.entries.append({
            "time_utc": datetime.now(timezone.utc).isoformat(timespec="seconds"),
            "action": action,
            "detail": detail,
        })

    def to_json(self) -> str:
        return json.dumps(self.entries, ensure_ascii=False, indent=2, default=str)

    def write(self, path: str | Path) -> Path:
        p = Path(path)
        p.write_text(self.to_json(), encoding="utf-8")
        return p
