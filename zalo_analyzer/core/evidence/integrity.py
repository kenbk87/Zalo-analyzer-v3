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


def _entry_hash(entry: dict) -> str:
    """Băm phần cốt lõi của một mục audit, gồm cả hash mục trước."""
    payload = {key: entry.get(key) for key in
               ("time_utc", "action", "detail", "prev")}
    raw = json.dumps(payload, ensure_ascii=False, sort_keys=True, default=str)
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()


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

    @staticmethod
    def verify(entries: list[dict]) -> tuple[bool, str]:
        """Kiểm tra chuỗi hash của audit; bỏ qua mục cũ chưa có hash."""
        last = ""
        checked = 0
        for index, entry in enumerate(entries, start=1):
            digest = str(entry.get("hash") or "")
            if not digest:
                if last:
                    return False, (f"Mục audit #{index} thiếu hash sau khi chuỗi "
                                   "đã bắt đầu.")
                continue
            if str(entry.get("prev") or "") != last:
                return False, f"Chuỗi audit đứt tại mục #{index}."
            if _entry_hash(entry) != digest:
                return False, f"Mục audit #{index} đã bị sửa."
            last = digest
            checked += 1
        if not checked:
            return True, "Audit chưa có chuỗi hash (dữ liệu cũ)."
        return True, f"Chuỗi audit hợp lệ ({checked:,} mục có hash)."

    def add(self, action: str, detail: object = "") -> None:
        prev = ""
        for existing in reversed(self.entries):
            if existing.get("hash"):
                prev = str(existing["hash"])
                break
        entry = {
            "time_utc": datetime.now(timezone.utc).isoformat(timespec="seconds"),
            "action": action,
            "detail": detail,
            "prev": prev,
        }
        entry["hash"] = _entry_hash(entry)
        self.entries.append(entry)

    def to_json(self) -> str:
        return json.dumps(self.entries, ensure_ascii=False, indent=2, default=str)

    def write(self, path: str | Path) -> Path:
        p = Path(path)
        p.write_text(self.to_json(), encoding="utf-8")
        return p
