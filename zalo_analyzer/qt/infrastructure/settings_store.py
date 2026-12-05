"""SettingsStore: lưu/đọc cấu hình người dùng qua QSettings.

QSettings tự chọn registry Windows / plist macOS / ini Linux theo nền tảng;
tên tổ chức và ứng dụng lấy từ config.constants để đồng nhất với engine cũ.
"""
from __future__ import annotations

from typing import Any

from zalo_analyzer.config.constants import APP_AUTHOR, APP_NAME

from ..domain.protocols import SettingsStore


class QtSettingsStore(SettingsStore):
    """SettingsStore dùng QSettings (PySide6)."""

    def __init__(self) -> None:
        from PySide6.QtCore import QSettings  # import muộn: tránh Qt lúc khởi tạo domain
        self._s = QSettings(APP_AUTHOR, APP_NAME)

    def get(self, key: str, default: str = "") -> str:
        v = self._s.value(key, default)
        return "" if v is None else str(v)

    def set(self, key: str, value: str) -> None:
        self._s.setValue(key, value)
        self._s.sync()

    def all(self) -> dict[str, str]:
        out: dict[str, str] = {}
        for k in self._s.allKeys():
            v = self._s.value(k)
            if v is not None:
                out[str(k)] = str(v)
        return out

    def get_bool(self, key: str, default: bool = False) -> bool:
        v = self._s.value(key, default)
        if isinstance(v, bool):
            return v
        if isinstance(v, str):
            return v.lower() in ("1", "true", "yes", "on")
        return bool(v)

    def set_bool(self, key: str, value: bool) -> None:
        self._s.setValue(key, bool(value))
        self._s.sync()

    def get_float(self, key: str, default: float = 0.0) -> float:
        try:
            return float(self._s.value(key, default))
        except (TypeError, ValueError):
            return default

    def set_float(self, key: str, value: float) -> None:
        self._s.setValue(key, float(value))
        self._s.sync()


class InMemorySettingsStore(SettingsStore):
    """SettingsStore không phụ thuộc Qt, dùng cho test và headless seed."""

    def __init__(self) -> None:
        self._data: dict[str, str] = {}

    def get(self, key: str, default: str = "") -> str:
        return self._data.get(key, default)

    def set(self, key: str, value: str) -> None:
        self._data[key] = value

    def all(self) -> dict[str, str]:
        return dict(self._data)
