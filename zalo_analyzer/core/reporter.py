"""Kênh báo tiến độ/log trung lập với giao diện (core không import Tkinter)."""
from __future__ import annotations

from dataclasses import dataclass
from typing import Callable


@dataclass
class Reporter:
    log: Callable[[str], None] = lambda msg: None
    progress: Callable[[float], None] = lambda pct: None


NULL_REPORTER = Reporter()
