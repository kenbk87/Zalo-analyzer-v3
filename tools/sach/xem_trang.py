"""Xuất một số trang PDF ra ảnh PNG để kiểm tra bố cục (dùng PySide6.QtPdf)."""
from __future__ import annotations

import sys
from pathlib import Path

from PySide6.QtCore import QSize
from PySide6.QtGui import QGuiApplication
from PySide6.QtPdf import QPdfDocument

pdf = Path(sys.argv[1])
pages = [int(x) for x in sys.argv[2].split(",")] if len(sys.argv) > 2 else [0]
out = Path(sys.argv[3]) if len(sys.argv) > 3 else pdf.parent
out.mkdir(parents=True, exist_ok=True)
app = QGuiApplication(sys.argv[:1])
doc = QPdfDocument()
if doc.load(str(pdf)) != QPdfDocument.Error.None_:
    raise SystemExit("Không đọc được PDF")
print("Số trang:", doc.pageCount())
for p in pages:
    size = doc.pagePointSize(p)
    target = QSize(int(size.width() * 2.0), int(size.height() * 2.0))
    image = doc.render(p, target)
    path = out / f"trang-{p + 1:03d}.png"
    image.save(str(path))
    print("Đã lưu", path)
