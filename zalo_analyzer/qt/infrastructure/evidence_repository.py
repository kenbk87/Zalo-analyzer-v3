"""EvidenceRepository: lưu danh sách bằng chứng (file/thư mục/case DB) vào JSON.

Dữ liệu nhỏ (đường dẫn + sha + size), không cần SQLite. Vị trí lưu mặc định là
thư mục do Settings chỉ định (thường là %LOCALAPPDATA%\\ZaloAnalyzer).
"""
from __future__ import annotations

import json
import os
from dataclasses import asdict
from pathlib import Path

from ..domain.entities import Evidence
from ..domain.protocols import EvidenceRepository


class JsonEvidenceRepository(EvidenceRepository):
    """EvidenceRepository ghi JSON, dùng cho UI demo và chạy thật."""

    def __init__(self, store_path: Path) -> None:
        self._path = Path(store_path)
        self._path.parent.mkdir(parents=True, exist_ok=True)
        self._items: list[Evidence] = []
        self._load()

    # ------------------------------------------------------------------ I/O
    def _load(self) -> None:
        if not self._path.is_file():
            return
        try:
            data = json.loads(self._path.read_text(encoding="utf-8"))
            self._items = [_normalize(Evidence(**row))
                       for row in data.get("evidence", [])]
        except (OSError, json.JSONDecodeError, TypeError):
            self._items = []

    def _save(self) -> None:
        data = {"evidence": [asdict(e) for e in self._items]}
        # Path không json hóa thẳng: chuyển sang chuỗi
        for row in data["evidence"]:
            row["path"] = str(row.get("path") or "")
        self._path.write_text(
            json.dumps(data, ensure_ascii=False, indent=2),
            encoding="utf-8",
        )

    # ------------------------------------------------------------------ API
    def list_evidence(self) -> list[Evidence]:
        return [_normalize(e) for e in self._items]

    def add_evidence(self, evidence: Evidence) -> None:
        evidence = _normalize(evidence)
        # cập nhật nếu đã có cùng đường dẫn
        for i, e in enumerate(self._items):
            if Path(e.path) == Path(evidence.path):
                self._items[i] = evidence
                self._save()
                return
        self._items.append(evidence)
        self._save()

    def remove_evidence(self, path: Path) -> None:
        self._items = [e for e in self._items if Path(e.path) != Path(path)]
        self._save()


def _normalize(evidence: Evidence) -> Evidence:
    """Đảm bảo đường dẫn luôn là Path (JSON chỉ lưu được chuỗi)."""
    return Evidence(
        path=Path(evidence.path),
        kind=evidence.kind,
        sha256=evidence.sha256,
        size_bytes=evidence.size_bytes,
        added_at=evidence.added_at,
    )
