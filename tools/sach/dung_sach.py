"""Dựng sách PDF từ tệp Markdown có phần mã trích trực tiếp từ mã nguồn.

Cú pháp (mỗi tệp .md trong tools/sach/noi_dung, sắp theo tên):
    # Tiêu đề chương          -> chương mới (sang trang)
    ## Mục / ### Mục nhỏ
    đoạn văn (cách nhau dòng trống), **đậm**, *nghiêng*, `mã`
    - gạch đầu dòng          |  1. danh sách đánh số
    > đoạn ghi chú (khung)   |  ---  -> ngắt trang
    ```py đường/dẫn/tệp.py 12-40   -> trích nguyên văn từ mã nguồn (dòng 12 đến 40)
    ```txt                         -> khối chữ thường (hình ASCII)
    ^ chú thích dưới khối mã / bảng
    | cột 1 | cột 2 |             -> bảng (dòng thứ hai là |---|---|)

Dùng: python tools/sach/dung_sach.py
"""
from __future__ import annotations

import re
import sys
import textwrap
from dataclasses import dataclass, field
from pathlib import Path
from typing import Iterable

from PySide6.QtCore import QRectF, QSizeF, Qt
from PySide6.QtGui import (
    QColor, QFont, QFontMetricsF, QPageSize, QPainter, QPdfWriter, QPen,
    QTextBlockFormat, QTextCursor, QTextDocument, QTextFormat,
)
from PySide6.QtWidgets import QApplication

ROOT = Path(__file__).resolve().parents[2]
NGUON = Path(__file__).resolve().parent / "noi_dung"
DICH = ROOT / "docs" / "sach-zalo-analyzer.pdf"

BODY_FONT = "Segoe UI"
MONO_FONT = "Consolas"
DPI = 300
NAVY = "#17365d"
ACCENT = "#2b6cb0"
GREY = "#4a5568"
CODE_BG = "#f2f4f7"
NOTE_BG = "#fffaf0"

# lề trang (mm)
MAR_L, MAR_R, MAR_T, MAR_B = 23.0, 20.0, 17.0, 22.0

TOI_DA_DONG = 100        # số ký tự tối đa mỗi dòng mã trước khi xuống dòng có đánh dấu


@dataclass
class Block:
    kind: str
    text: str = ""
    items: list = field(default_factory=list)
    code: list = field(default_factory=list)
    meta: dict = field(default_factory=dict)


def html_escape(text: str) -> str:
    return text.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")


_TOKEN = re.compile(r"\*\*(.+?)\*\*|`([^`]+)`|\*(.+?)\*")


def inline(text: str) -> str:
    out, pos = [], 0
    for m in _TOKEN.finditer(text):
        out.append(html_escape(text[pos:m.start()]))
        if m.group(1) is not None:
            out.append("<b>" + html_escape(m.group(1)) + "</b>")
        elif m.group(2) is not None:
            out.append('<span style="font-family:' + MONO_FONT + ';font-size:8.6pt;color:#1a202c">'
                       + html_escape(m.group(2)) + "</span>")
        else:
            out.append("<i>" + html_escape(m.group(3)) + "</i>")
        pos = m.end()
    out.append(html_escape(text[pos:]))
    return "".join(out)


# --------------------------------------------------------------------- đọc nội dung
def _kicker(title: str) -> str:
    """Nhãn nhỏ phía trên tiêu đề h1: chương, phụ lục, hay không có nhãn."""
    t = title.lstrip()
    if t.startswith("Phụ lục"):
        return "PHỤ LỤC"
    if t.startswith("Phần ") or t.startswith("Lời nói đầu"):
        return ""
    return "CHƯƠNG"


def doc_tep(path: Path) -> list[Block]:
    lines = path.read_text(encoding="utf-8").splitlines()
    blocks: list[Block] = []
    i = 0

    def them_caption(text: str) -> None:
        if blocks:
            blocks[-1].meta["caption"] = text.strip()

    while i < len(lines):
        line = lines[i]
        stripped = line.strip()
        if not stripped:
            i += 1
            continue
        if stripped == "---":
            blocks.append(Block("break"))
            i += 1
            continue
        if stripped.startswith("```"):
            spec = stripped[3:].strip()
            body = []
            i += 1
            # Khối mã tự đóng ở dòng trống hoặc ở dòng chú thích "^ ..." (câu dẫn của hình/mã).
            while i < len(lines) and lines[i].strip() and not lines[i].strip().startswith(("```", "^ ")):
                body.append(lines[i])
                i += 1
            while i < len(lines) and lines[i].strip().startswith("```"):
                i += 1
            if spec.startswith("py "):
                where = spec[3:].strip()
                duong_dan, _, khoang = where.partition(" ")
                dau, _, cuoi = khoang.partition("-")
                src = (ROOT / duong_dan).read_text(encoding="utf-8").splitlines()
                body = src[int(dau) - 1:int(cuoi)]
                blocks.append(Block("code", code=body,
                                    meta={"file": duong_dan, "from": int(dau), "to": int(cuoi)}))
            else:
                blocks.append(Block("figure", code=body))
            continue
        if stripped.startswith("^ "):
            them_caption(stripped[2:])
            i += 1
            continue
        if stripped.startswith("#"):
            level = len(stripped) - len(stripped.lstrip("#"))
            blocks.append(Block(f"h{min(level, 3)}", stripped[level:].strip()))
            i += 1
            continue
        if stripped.startswith("|"):
            rows = []
            while i < len(lines) and lines[i].strip().startswith("|"):
                row = [c.strip() for c in lines[i].strip().strip("|").split("|")]
                if not all(re.fullmatch(r"-{2,}", c or "-") for c in row):
                    rows.append(row)
                i += 1
            blocks.append(Block("table", items=rows))
            continue
        if stripped.startswith("> "):
            text = [stripped[2:]]
            i += 1
            while i < len(lines) and lines[i].strip().startswith("> "):
                text.append(lines[i].strip()[2:])
                i += 1
            blocks.append(Block("note", " ".join(text)))
            continue
        if re.match(r"^(- |\* |\d+\. )", stripped):
            items, numbered = [], bool(re.match(r"^\d+\. ", stripped))
            while i < len(lines) and re.match(r"^(- |\* |\d+\. )", lines[i].strip()):
                items.append(re.sub(r"^(- |\* |\d+\. )", "", lines[i].strip()))
                i += 1
            blocks.append(Block("list", items=items, meta={"numbered": numbered}))
            continue
        para = [stripped]
        i += 1
        while i < len(lines) and lines[i].strip() and not re.match(
                r"^(#|```|\||> |- |\* |\d+\. |---|\^ )", lines[i].strip()):
            para.append(lines[i].strip())
            i += 1
        blocks.append(Block("p", " ".join(para)))
    return blocks

# ------------------------------------------------------------------ dựng tài liệu
PX = 96.0 / 25.4          # mm -> px theo hệ toạ độ 96 dpi của QTextDocument
PAGE_W, PAGE_H = 210.0 * PX, 297.0 * PX
LEFT = MAR_L * PX
TOP = MAR_T * PX
CW = PAGE_W - (MAR_L + MAR_R) * PX
CH = PAGE_H - (MAR_T + MAR_B) * PX


class DungSach:
    """Dựng PDF: trang bìa, mục lục có số trang, nội dung, chân trang."""

    def __init__(self, blocks: list[Block], tieu_de: str, phu_de: str, tac_gia: str,
                 phien_ban: str, ngay: str, chan_trai: str):
        self.blocks = blocks
        self.tieu_de, self.phu_de = tieu_de, phu_de
        self.tac_gia, self.phien_ban, self.ngay = tac_gia, phien_ban, ngay
        self.chan_trai = chan_trai

    # ------------------------------------------------------------- nội dung -> HTML
    @staticmethod
    def _wrap(lines: list[str]) -> list[str]:
        """Bẻ dòng mã quá dài, giữ thụt lề; đánh dấu dòng nối để người đọc biết là do trình bày."""
        out: list[str] = []
        for line in lines:
            if len(line) <= TOI_DA_DONG:
                out.append(line)
                continue
            indent = len(line) - len(line.lstrip())
            sub = textwrap.wrap(line, TOI_DA_DONG, subsequent_indent=" " * indent + "\u2026 ",
                                break_long_words=True, break_on_hyphens=False,
                                replace_whitespace=False, drop_whitespace=True)
            out.extend(sub)
        return out

    def _html(self, b: Block) -> str:
        if b.kind in ("h1", "h2", "h3"):
            size, color = {"h1": (21, NAVY), "h2": (13.5, NAVY), "h3": (11, ACCENT)}[b.kind]
            return (f'<span style="font-size:{size}pt;font-weight:600;color:{color}">'
                    + inline(b.text) + "</span>")
        if b.kind == "p":
            return inline(b.text)
        if b.kind == "note":
            tit = b.meta.get("title", "Ghi chú kỹ thuật")
            return ('<table border="0" cellspacing="0" cellpadding="7" width="100%">'
                    f'<tr><td bgcolor="{NOTE_BG}">'
                    f'<span style="font-size:9pt;font-weight:600;color:#b7791f">{html_escape(tit)}</span>'
                    '</td></tr><tr><td bgcolor="' + NOTE_BG + '">'
                    '<span style="font-size:9.5pt;color:#2d3748">' + inline(b.text)
                    + "</span></td></tr></table>")
        if b.kind == "list":
            out = []
            for n, item in enumerate(b.items, 1):
                mark = f"{n}." if b.meta.get("numbered") else "\u2022"
                out.append('<div style="margin-left:16pt;margin-top:5pt;font-size:10pt">'
                           f'<span style="color:{ACCENT};font-weight:600">{mark}</span> '
                           + inline(item) + "</div>")
            return "".join(out)
        if b.kind in ("code", "figure"):
            body = "<br/>".join(
                html_escape(line).replace(" ", "&nbsp;") or "&nbsp;" for line in self._wrap(b.code))
            bg = CODE_BG if b.kind == "code" else "#f7fafc"
            head = ""
            if b.meta.get("file"):
                head = ('<br/><span style="font-family:' + MONO_FONT + ';font-size:7.5pt;color:'
                        + GREY + '">nguồn: ' + html_escape(b.meta["file"]) + ", dòng "
                        + str(b.meta["from"]) + "\u2013" + str(b.meta["to"]) + "</span>")
            return ('<table border="0" cellspacing="0" cellpadding="6" width="100%"><tr>'
                    f'<td bgcolor="{bg}"><div style="font-family:{MONO_FONT};font-size:8pt;'
                    'color:#1a202c">' + body + "</div></td></tr></table>" + head)
        if b.kind == "table":
            header, *rows = b.items

            def cell(text: str, head: bool = False) -> str:
                bg = ' bgcolor="#e6ecf4"' if head else ""
                weight = "600" if head else "400"
                return ('<td' + bg + '><span style="font-size:8.6pt;font-weight:' + weight
                        + '">' + inline(text) + "</span></td>")

            head = "<tr>" + "".join(cell(c, True) for c in header) + "</tr>"
            body = "".join("<tr>" + "".join(cell(c) for c in r) + "</tr>" for r in rows)
            return ('<table border="1" cellspacing="0" cellpadding="4" width="100%">'
                    + head + body + "</table>")
        return ""

    # ------------------------------------------------------------- dựng QTextDocument
    def _build(self, toc: dict[int, int] | None, ngat: set[int] | None = None):
        self._head_pos: dict[int, int] = {}
        doc = QTextDocument()
        doc.setDocumentMargin(0)
        doc.setDefaultFont(QFont(BODY_FONT, 10))
        doc.setPageSize(QSizeF(CW, CH))
        cur = QTextCursor(doc)
        pos: dict[int, int] = {}
        state = {"first": True}

        def body_fmt(before=0.0, after=0.0, line=140, left=0.0, aligned=True):
            f = QTextBlockFormat()
            if aligned:
                f.setAlignment(Qt.AlignmentFlag.AlignJustify)
            f.setLineHeight(line, QTextBlockFormat.LineHeightTypes.ProportionalHeight.value)
            f.setTopMargin(before)
            f.setBottomMargin(after)
            f.setLeftMargin(left)
            return f

        def new_block(fmt=None, brk=False):
            f = fmt or QTextBlockFormat()
            if brk and not state["first"]:
                f.setPageBreakPolicy(QTextFormat.PageBreakFlag.PageBreak_AlwaysBefore)
            if state["first"]:
                cur.setBlockFormat(f)
                state["first"] = False
            else:
                cur.insertBlock(f)
            return f

        # 1) mục lục
        new_block(body_fmt(0, 12, 120, aligned=False), brk=True)
        cur.insertHtml('<span style="font-size:17pt;font-weight:600;color:' + NAVY + '">Mục lục</span>')
        # Một bảng duy nhất cho cả mục lục: Qt gộp/làm mất dòng khi chèn nhiều bảng liền nhau.
        hang: list[str] = []
        for i, b in enumerate(self.blocks):
            if b.kind not in ("h1", "h2"):
                continue
            cap1 = b.kind == "h1"
            so = (toc or {}).get(i, 0)
            size, weight = ("10pt", "600") if cap1 else ("9.3pt", "400")
            le = "" if cap1 else "&nbsp;" * 12
            tren = '<tr><td colspan="2"><span style="font-size:5pt">&nbsp;</span></td></tr>' if cap1 else ""
            hang.append(
                tren + '<tr><td width="88%"><span style="font-size:' + size
                + ";font-weight:" + weight + '">' + le + inline(b.text) + "</span></td>"
                + '<td width="12%" align="right"><span style="font-size:' + size
                + ";color:" + GREY + '">' + (str(so) if so else "\u00b7") + "</span></td></tr>")
        if hang:
            new_block(body_fmt(0, 4, 118, aligned=False))
            cur.insertHtml('<table border="0" cellspacing="0" cellpadding="1" width="100%">'
                           + "".join(hang) + "</table>")

        # 2) nội dung
        for i, b in enumerate(self.blocks):
            if b.kind == "h1":
                new_block(body_fmt(0, 2, 110, aligned=False), brk=True)
                kicker = _kicker(b.text)
                if kicker:
                    cur.insertHtml('<span style="font-size:8.5pt;font-weight:600;color:' + ACCENT
                                   + ';letter-spacing:1.5pt">' + kicker + "</span>")
                    new_block(body_fmt(0, 3, 110, aligned=False))
                pos[i] = cur.position()
                cur.insertHtml(self._html(b))
                new_block(body_fmt(0, 12, 110))
                cur.insertHtml('<table border="0" cellspacing="0" cellpadding="0" width="34%">'
                               '<tr><td bgcolor="' + ACCENT + '"><span style="font-size:2pt">&nbsp;'
                               '</span></td></tr></table>')
            elif b.kind in ("h2", "h3"):
                new_block(body_fmt(13 if b.kind == "h2" else 9, 4, 115, aligned=False),
                          brk=bool(ngat) and i in ngat)
                if b.kind == "h2":
                    pos[i] = cur.position()
                self._head_pos[i] = cur.position()
                cur.insertHtml(self._html(b))
            elif b.kind == "break":
                new_block(body_fmt(0, 0, 100, aligned=False), brk=True)
            elif b.kind == "list":
                for n, item in enumerate(b.items, 1):
                    mark = f"{n}." if b.meta.get("numbered") else "\u2022"
                    new_block(body_fmt(5, 0, 138, 16, aligned=False))
                    cur.insertHtml('<span style="color:' + ACCENT + ';font-weight:600">' + mark
                                   + "</span> " + inline(item))
                new_block(body_fmt(0, 6, 140, aligned=False))
            elif b.kind in ("p", "note"):
                new_block(body_fmt(0, 7 if b.kind == "p" else 9))
                cur.insertHtml(self._html(b))
            else:
                new_block(body_fmt(3, 6, 100, aligned=False))
                cur.insertHtml(self._html(b))
                if b.meta.get("caption"):
                    new_block(body_fmt(2, 10, 112, aligned=False))
                    cur.insertHtml('<span style="font-size:8.4pt;color:' + GREY
                                   + ';font-style:italic">' + inline(b.meta["caption"]) + "</span>")
        return doc, pos

    def _mo_coi(self, doc: QTextDocument) -> set[int]:
        """Tiêu đề (h2/h3) nằm trong 110 pt cuối trang: cho ngắt trang trước nó."""
        layout = doc.documentLayout()
        out: set[int] = set()
        for i, position in self._head_pos.items():
            top = layout.blockBoundingRect(doc.findBlock(position)).top()
            if top - (top // CH) * CH > CH - 110:
                out.add(i)
        return out

    @staticmethod
    def _page_of(doc: QTextDocument, position: int) -> int:
        block = doc.findBlock(position)
        layout = doc.documentLayout()
        top = layout.blockBoundingRect(block).top()
        return int(top // CH) + 1

    # ------------------------------------------------------------- vẽ
    @staticmethod
    def _f(pt: float, weight: int = 400, italic: bool = False) -> QFont:
        """Cỡ chữ tính theo điểm nhưng đặt bằng pixel của hệ 96 dpi (khung vẽ đã được phóng to)."""
        f = QFont(BODY_FONT)
        f.setPixelSize(max(1, int(round(pt * 96.0 / 72.0))))
        f.setWeight(QFont.Weight(weight))
        f.setItalic(italic)
        return f

    def _draw_cover(self, p: QPainter) -> None:
        white, navy = QColor("#ffffff"), QColor(NAVY)
        p.fillRect(QRectF(0, 0, PAGE_W, PAGE_H), white)
        band = PAGE_H * 0.47
        p.fillRect(QRectF(0, 0, PAGE_W, band), navy)
        p.fillRect(QRectF(0, band, PAGE_W, 5), QColor(ACCENT))
        right = PAGE_W - MAR_R * PX

        y = band * 0.20
        p.setFont(self._f(8.5, 600))
        p.setPen(QColor("#8fb4e0"))
        p.drawText(QRectF(LEFT, y, CW, 26), Qt.AlignmentFlag.AlignLeft,
                   "SỔ TAY KỸ THUẬT GIÁM ĐỊNH DỮ LIỆU SỐ")

        p.setPen(white)
        p.setFont(self._f(31, 600))
        lines = ["Dữ liệu Zalo", "trên từng nền tảng"]
        y = band * 0.30
        fm = QFontMetricsF(self._f(31, 600))
        for line in lines:
            p.drawText(QRectF(LEFT, y, CW, fm.height() + 4), Qt.AlignmentFlag.AlignLeft, line)
            y += fm.height() * 0.96

        p.setPen(QColor("#c9d9ee"))
        p.setFont(self._f(11.5, 400, italic=True))
        para = ("Android, iOS và Zalo PC: dữ liệu được lưu ở đâu, cấu trúc từng bảng, "
                "ý nghĩa từng cột — và cách trích xuất, phục hồi chúng.")
        fm2 = QFontMetricsF(self._f(11.5, 400, True))
        rect = fm2.boundingRect(QRectF(LEFT, 0, CW, 400),
                                int(Qt.AlignmentFlag.AlignLeft | Qt.TextFlag.TextWordWrap), para)
        p.drawText(QRectF(LEFT, band * 0.72, CW, rect.height() + 10),
                   Qt.AlignmentFlag.AlignLeft | Qt.TextFlag.TextWordWrap, para)

        y = band + 40
        p.setPen(navy)
        p.setFont(self._f(13.5, 600))
        p.drawText(QRectF(LEFT, y, CW, 30), Qt.AlignmentFlag.AlignLeft,
                   "Cấu trúc, cách xây dựng và ý nghĩa các chức năng của Zalo Analyzer")
        y += 34
        p.setPen(QColor(GREY))
        p.setFont(self._f(9.8))
        mo_ta = ("Viết cho người mới học Python: mỗi khái niệm kỹ thuật đều đi kèm đoạn mã "
                 "lấy nguyên văn từ chính phần mềm đang chạy, kèm đường dẫn và số dòng để bạn "
                 "mở ra đối chiếu.")
        fm3 = QFontMetricsF(self._f(9.8))
        r3 = fm3.boundingRect(QRectF(LEFT, 0, CW, 400),
                              int(Qt.AlignmentFlag.AlignLeft | Qt.TextFlag.TextWordWrap), mo_ta)
        p.drawText(QRectF(LEFT, y, CW, r3.height() + 12),
                   Qt.AlignmentFlag.AlignLeft | Qt.TextFlag.TextWordWrap, mo_ta)

        yb = PAGE_H - 150
        p.setPen(QPen(QColor("#cbd5e0"), 1))
        p.drawLine(int(LEFT), int(yb), int(right), int(yb))
        p.setPen(navy)
        p.setFont(self._f(10.5, 600))
        p.drawText(QRectF(LEFT, yb + 10, CW * 0.6, 20), Qt.AlignmentFlag.AlignLeft,
                   "Tác giả: " + self.tac_gia)
        p.setPen(QColor(GREY))
        p.setFont(self._f(9))
        p.drawText(QRectF(LEFT, yb + 32, CW, 18), Qt.AlignmentFlag.AlignLeft,
                   "Đi kèm Zalo Analyzer phiên bản " + self.phien_ban + "  \u00b7  " + self.ngay)
        p.drawText(QRectF(LEFT, yb + 50, CW, 18), Qt.AlignmentFlag.AlignLeft,
                   "Tài liệu nội bộ phục vụ giám định số — chỉ dùng cho công việc được phép.")

    def _draw_footer(self, p: QPainter, so_trang: int, tong: int) -> None:
        right = PAGE_W - MAR_R * PX
        y = PAGE_H - MAR_B * PX + 10
        p.setPen(QPen(QColor("#d5dbe4"), 0.7))
        p.drawLine(int(LEFT), int(y - 9), int(right), int(y - 9))
        p.setPen(QColor("#718096"))
        p.setFont(self._f(8))
        p.drawText(QRectF(LEFT, y, CW * 0.75, 14), Qt.AlignmentFlag.AlignLeft, self.chan_trai)
        p.drawText(QRectF(LEFT + CW * 0.55, y, CW * 0.45, 14), Qt.AlignmentFlag.AlignRight,
                   f"{so_trang} / {tong}")

    def render(self, dich: Path) -> tuple[int, int]:
        writer = QPdfWriter(str(dich))
        writer.setPageSize(QPageSize(QPageSize.PageSizeId.A4))
        writer.setResolution(DPI)
        writer.setTitle(self.tieu_de)
        writer.setCreator("Zalo Analyzer \u2014 tools/sach/dung_sach.py")
        p = QPainter()
        if not p.begin(writer):
            raise RuntimeError("Không mở được PDF writer")
        p.scale(DPI / 96.0, DPI / 96.0)

        # Hai vòng lặp lồng nhau: số trang cho mục lục, và chỗ ngắt trang cho tiêu đề mồ côi
        # (tiêu đề rơi xuống sát đáy trang, nội dung của nó sang trang sau).
        toc: dict[int, int] = {}
        ngat: set[int] = set()
        for _ in range(6):
            doc, pos = self._build(toc, ngat)
            moi = {i: self._page_of(doc, position) for i, position in pos.items()}
            them = self._mo_coi(doc) - ngat
            if not them and moi == toc:
                break
            toc = moi
            ngat |= them
        tong = doc.pageCount()

        self._draw_cover(p)
        for i in range(tong):
            p.save()
            writer.newPage()
            p.translate(LEFT, TOP)
            p.setClipRect(QRectF(0, 0, CW, CH))
            p.translate(0, -i * CH)
            doc.drawContents(p, QRectF(0, i * CH, CW, CH))
            p.resetTransform()
            p.scale(DPI / 96.0, DPI / 96.0)
            p.setClipping(False)
            self._draw_footer(p, i + 1, tong)
            p.restore()
        p.end()
        return tong, doc.pageCount()


def main() -> int:
    app = QApplication.instance() or QApplication(sys.argv)
    blocks: list[Block] = []
    files = sorted(NGUON.glob("*.md"))
    if not files:
        print("Chưa có nội dung trong", NGUON)
        return 1
    for f in files:
        blocks.extend(doc_tep(f))
    sach = DungSach(
        blocks,
        tieu_de="Dữ liệu Zalo trên từng nền tảng",
        phu_de="Nơi lưu trữ, cấu trúc bảng, cách trích xuất và phục hồi \u2014 kèm mã nguồn thực tế",
        tac_gia="Nhóm phát triển Zalo Analyzer",
        phien_ban="3.0.0",
        ngay="\u1ea2n b\u1ea3n 1.0",
        chan_trai="Zalo Analyzer \u00b7 Sổ tay kỹ thuật giám định dữ liệu Zalo",
    )
    DICH.parent.mkdir(parents=True, exist_ok=True)
    tong, _ = sach.render(DICH)
    print(f"Đã dựng {DICH} ({tong} trang nội dung).")
    del app
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

