"""Quét thư mục ảnh MỘT lần (os.scandir), sau đó tra cứu theo tên/hậu tố trên bộ nhớ.

Đường dẫn được chuẩn hóa về '/' và chữ thường để so khớp, nên không phụ thuộc dấu '\\' của Windows.
Chỉ tạo đối tượng Path khi trả kết quả (tạo Path cho hàng trăm nghìn file rất tốn thời gian).
"""
from __future__ import annotations

import os
from collections import defaultdict
from pathlib import Path


def _key(path: str) -> str:
    return path.replace("\\", "/").lower()


class FsIndex:
    def __init__(self, root: str | Path):
        self.root = Path(root)
        self._files: list[tuple[str, str]] = []
        self._dirs: list[tuple[str, str]] = []
        self._by_name: dict[str, list[tuple[str, str]]] = defaultdict(list)
        self._children: dict[str, list[str]] = defaultdict(list)

        stack = [str(self.root)]
        while stack:
            cur = stack.pop()
            try:
                it = os.scandir(cur)
            except OSError:
                continue
            with it:
                for entry in it:
                    try:
                        is_dir = entry.is_dir(follow_symlinks=False)
                    except OSError:
                        continue
                    item = (entry.path, _key(entry.path))
                    if is_dir:
                        self._dirs.append(item)
                        self._children[cur].append(entry.path)
                        stack.append(entry.path)
                    else:
                        self._files.append(item)
                        self._by_name[entry.name.lower()].append(item)

    @staticmethod
    def _under(key: str, under: Path | None) -> bool:
        return under is None or key.startswith(_key(str(under)) + "/")

    @staticmethod
    def _ends(key: str, suffix: str) -> bool:
        suffix = suffix.lower().replace("\\", "/").strip("/")
        return key == suffix or key.endswith("/" + suffix)

    def dirs_ending(self, suffix: str, under: Path | None = None, contains: str | None = None) -> list[Path]:
        return [Path(p) for p, k in self._dirs
                if self._ends(k, suffix) and self._under(k, under) and (contains is None or contains in k)]

    def child_dirs(self, directory: Path) -> list[Path]:
        return [Path(p) for p in self._children.get(str(directory), [])]

    def files_named(self, name: str, under: Path | None = None) -> list[Path]:
        return [Path(p) for p, k in self._by_name.get(name.lower(), []) if self._under(k, under)]

    def files_ending(self, suffix: str, under: Path | None = None) -> list[Path]:
        if suffix.startswith("."):  # phần mở rộng
            suffix = suffix.lower()
            return [Path(p) for p, k in self._files if k.endswith(suffix) and self._under(k, under)]
        return [Path(p) for p, k in self._files if self._ends(k, suffix) and self._under(k, under)]

    @property
    def file_count(self) -> int:
        return len(self._files)
