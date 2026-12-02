"""Entry point giao diện PySide6 (Zalo Analyzer v3).

`python main.py`      → giao diện Tkinter cũ (giữ nguyên).
`python main_qt.py`   → giao diện PySide6 mới.

Cả hai dùng chung engine trong zalo_analyzer/core nên kết quả phân tích,
phục hồi và bản ghi phục hồi là như nhau.
"""
from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from zalo_analyzer.qt.bootstrap import run  # noqa: E402


def main() -> int:
    return run(sys.argv)


if __name__ == "__main__":
    raise SystemExit(main())

