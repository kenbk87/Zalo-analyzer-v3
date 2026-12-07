"""Bộ dựng sách PDF cho Zalo Analyzer: QTextDocument -> QPdfWriter (không cần thư viện ngoài).

Cách dùng (xem tools/sach/dung_sach.py --help):
    python tools/sach/xuat_pdf.py            # dựng lại docs/sach-zalo-analyzer.pdf

Đặc điểm: khổ A4, chân trang có số trang, mục lục tự tính số trang (dựng hai lượt), khối mã
được lấy TRỰC TIẾP từ mã nguồn (đường dẫn + khoảng dòng) nên sách không thể lệch với code.
"""
from __future__ import annotations

import sys
import textwrap
from dataclasses import dataclass, field
from datetime import date
from pathlib import Path

from PySide6.QtCore import QMarginsF, QRectF, QSizeF, Qt
from PySide6.QtGui import (
    QColor, QFont, QPageLayout, QPageSize, QPainter, QPdfWriter, QPen,
    QTextBlockFormat, QTextCharFormat, QTextCursor, QTextDocument, QTextFormat,
)
from PySide6.QtWidgets import QApplication

ROOT = Path(__file__).resolve().parents[2]
BODY_FONT = "Segoe UI"
MONO_FONT = "Consolas"
MM = 25.4
DPI = 300

NAVY = "#1a365d"
ACCENT = "#2b6cb0"
GREEN = "#276749"
GREY = "#4a5568"
LIGHT = "#f5f7fa"
CODE_BG = "#f2f4f7"


@dataclass
class Block:
    """Một khối nội dung. kind: h1 h2 h3 p list bullet code table box figure note pagebreak subtitle."""
    kind: str
    text: str = ""
    items: list = field(default_factory=list)
    code: list[str] = field(default_factory=list)
    caption: str = ""
    meta: dict = field(default_factory=dict)


def esc(text: str) -> str:
    """Thoát ký tự HTML nhưng giữ lại các thẻ <b> <i> <code> mà tác giả cố ý dùng."""
    for tag in ("b", "i", "code", "u"):
        text = text.replace("&", "&amp;")
    return text


def inline(text: str) -> str:
    """Chuyển cú pháp Markdown tối giản (**đậm**, *nghiêng*, `mã`) thành thẻ HTML."""
    out = []
    i = 0
    while i < len(text):
        ch = text[i]
        if text.startswith("**", i):
            end = text.find("**", i + 2)
            if end > 0:
                out.append("<b>" + html_escape(text[i + 2:end]) + "</b>")
                i = end + 2
                continue
        if ch == "`":
            end = text.find("`", i + 1)
            if end > 0:
                out.append(f'<span style="font-family:{MONO_FONT};font-size:9pt;color:#1a202c">'
                           + html_escape(text[i + 1:end]) + "</span>")
                i = end + 1
                continue
        j = i
        while j < len(text) and text[j] != "`" and not text.startswith("**", j):
            j += 1
        out.append(html_escape(text[i:j]))
        i = j
    return "".join(out)


def html_escape(text: str) -> str:
    return (text.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;"))


class Sach:
    """Thu thập nội dung rồi dựng PDF."""

    def __init__(self, tieu_de: str, phu_de: str, tac_gia: str, phien_ban: str):
        self.tieu_de = tieu_de
        self.phu_de = phu_de
        self.tac_gia = tac_gia
        self.phien_ban = phien_ban
        self.blocks: list[Block] = []
        self.headings: list[tuple[int, str, str]] = []   # (cấp, tiêu đề, id)

    # ---------------------------------------------------------------- thêm khối
    def h1(self, text: str) -> None:
        self.blocks.append(Block("h1", text))

    def h2(self, text: str) -> None:
        self.blocks.append(Block("h2", text))

    def h3(self, text: str) -> None:
        self.blocks.append(Block("h3", text))

    def p(self, text: str) -> None:
        self.blocks.append(Block("p", text))

    def note(self, text: str, tieu_de: str = "Ghi chú kỹ thuật") -> None:
        self.blocks.append(Block("note", text, meta={"title": tieu_de}))

    def bullet(self, items: list[str], numbered: bool = False) -> None:
        self.blocks.append(Block("list", items=items, meta={"numbered": numbered}))

    def code_src(self, duong_dan: str, dau: int, cuoi: int, chu_thich: str = "") -> None:
        """Chèn mã TRỰC TIẾP từ tệp nguồn (1-based, bao gồm cả hai đầu)."""
        path = ROOT / duong_dan
        lines = path.read_text(encoding="utf-8").splitlines()[dau - 1:cuoi]
        self.blocks.append(Block("code", code=lines, caption=chu_thich,
                                 meta={"file": duong_dan, "from": dau, "to": cuoi}))

    def code_text(self, lines: list[str], chu_thich: str = "") -> None:
        self.blocks.append(Block("code", code=list(lines), caption=chu_thich))

    def table(self, header: list[str], rows: list[list[str]], chu_thich: str = "", widths: list[int] | None = None) -> None:
        self.blocks.append(Block("table", items=[header, *rows], caption=chu_thich,
                                 meta={"widths": widths}))

    def figure(self, lines: list[str], chu_thich: str = "") -> None:
        self.blocks.append(Block("figure", code=list(lines), caption=chu_thich))

    def pagebreak(self) -> None:
        self.blocks.append(Block("pagebreak"))
