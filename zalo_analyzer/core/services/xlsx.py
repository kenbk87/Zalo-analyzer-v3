"""Ghi tệp XLSX chỉ bằng thư viện chuẩn (zipfile + XML), không cần openpyxl hay pandas.

Vì sao: xuất Excel là chức năng chính nhưng máy người dùng thường chỉ có pandas (thiếu openpyxl), khi đó
pandas.read_excel/to_excel báo "ModuleNotFoundError: No module named 'openpyxl'" và không xuất được gì.
Một tệp .xlsx chỉ là vài phần XML trong một ZIP nên tự ghi được, lại ghi thẳng ra đĩa theo lô: bộ nhớ chỉ
còn một lô dù vụ việc có hàng triệu tin nhắn.

Kiểu hiển thị (để nhìn được nhiều dòng và dễ đọc):
- tiêu đề nền đậm chữ trắng, đóng băng dòng tiêu đề, bật bộ lọc sẵn;
- mọi dòng cao đúng 15 điểm (không tự giãn theo nội dung) và không bật xuống dòng tự động;
- nền trắng, chỉ tô vàng rất nhạt cho dòng tin nhắn phục hồi; ô đính kèm là liên kết xanh.
"""
from __future__ import annotations

import re
import zipfile
from collections.abc import Callable
from itertools import chain, islice
from pathlib import Path
from xml.sax.saxutils import escape, quoteattr

__all__ = ["write_xlsx"]

_ILLEGAL = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f]")
_INT = re.compile(r"(?:0|[1-9]\d{0,11})")   # số nguyên vừa phải: ghi dạng số, không ghi dạng văn bản
_MAX_CELL = 32700                 # giới hạn 1 ô của Excel là 32767 ký tự
_SAMPLE = 300                     # số dòng đầu dùng để ước lượng độ rộng cột
_DATA_HEIGHT, _HEADER_HEIGHT = 15, 26
_W_MIN, _W_MAX = 8, 60

_HEADER = ('<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
           '<worksheet xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main"'
           ' xmlns:r="http://schemas.openxmlformats.org/officeDocument/2006/relationships">')

_STYLES = ('<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
           '<styleSheet xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main">'
           '<fonts count="3">'
           '<font><sz val="10"/><color rgb="FF1F2328"/><name val="Calibri"/><family val="2"/></font>'
           '<font><b/><sz val="10"/><color rgb="FFFFFFFF"/><name val="Calibri"/><family val="2"/></font>'
           '<font><u/><sz val="10"/><color rgb="FF1155CC"/><name val="Calibri"/><family val="2"/></font>'
           '</fonts>'
           '<fills count="4"><fill><patternFill patternType="none"/></fill>'
           '<fill><patternFill patternType="gray125"/></fill>'
           '<fill><patternFill patternType="solid"><fgColor rgb="FF1F2A37"/><bgColor indexed="64"/></patternFill></fill>'
           '<fill><patternFill patternType="solid"><fgColor rgb="FFFFF4E0"/><bgColor indexed="64"/></patternFill></fill>'
           '</fills>'
           '<borders count="1"><border><left/><right/><top/><bottom/><diagonal/></border></borders>'
           '<cellStyleXfs count="1"><xf numFmtId="0" fontId="0" fillId="0" borderId="0"/></cellStyleXfs>'
           '<cellXfs count="4">'
           '<xf numFmtId="0" fontId="0" fillId="0" borderId="0" xfId="0"/>'
           '<xf numFmtId="0" fontId="1" fillId="2" borderId="0" xfId="0" applyFont="1" applyFill="1"/>'
           '<xf numFmtId="0" fontId="0" fillId="3" borderId="0" xfId="0" applyFill="1"/>'
           '<xf numFmtId="0" fontId="2" fillId="0" borderId="0" xfId="0" applyFont="1"/>'
           '</cellXfs>'
           '<cellStyles count="1"><cellStyle name="Normal" xfId="0" builtinId="0"/></cellStyles>'
           '</styleSheet>')

_ROOT_RELS = ('<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
              '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
              '<Relationship Id="rId1" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/officeDocument"'
              ' Target="xl/workbook.xml"/></Relationships>')

_HEADER_STYLE, _HIGHLIGHT_STYLE, _LINK_STYLE = 1, 2, 3


def _text(value: object) -> str:
    s = "" if value is None else str(value)
    return _ILLEGAL.sub("", s)[:_MAX_CELL]


def _letters(index: int) -> str:
    """1 -> A, 27 -> AA."""
    out = ""
    while index > 0:
        index, rem = divmod(index - 1, 26)
        out = chr(65 + rem) + out
    return out


def _cell(ref: str, value: object, style: int = 0) -> str:
    s = f' s="{style}"' if style else ""
    text = _text(value)
    # Số thứ tự... ghi dạng số thật, không thì Excel gắn cảnh báo "số lưu dạng văn bản" ở mọi dòng.
    # Chuỗi số có số 0 đầu (số điện thoại) vẫn phải là văn bản để không mất số 0.
    if isinstance(value, int) and not isinstance(value, bool) or _INT.fullmatch(text):
        return f'<c r="{ref}"{s}><v>{text}</v></c>'
    return f'<c r="{ref}"{s} t="inlineStr"><is><t xml:space="preserve">{escape(text)}</t></is></c>'


def _row(number: int, values, width: int, *, style: int = 0, height: int = _DATA_HEIGHT,
         highlight: int | None = None, link_idx: int | None = None, link: str | None = None,
         links_out: list | None = None) -> str:
    cells = []
    for i in range(width):
        value = values[i] if i < len(values) else ""
        cell_style = style
        if not style and highlight is not None and i == highlight and value:
            cell_style = _HIGHLIGHT_STYLE
        elif not style and links_out is not None and i == link_idx and link:
            cell_style = _LINK_STYLE
            links_out.append((number, i + 1, link))
        cells.append(_cell(f"{_letters(i + 1)}{number}", value, cell_style))
    return f'<row r="{number}" ht="{height}" customHeight="1">' + "".join(cells) + "</row>"


def _widths(headers, sample) -> list[int]:
    widths = []
    for i, head in enumerate(headers):
        longest = len(_text(head))
        for values in sample:
            if i < len(values):
                longest = max(longest, min(len(_text(values[i])), _W_MAX))
        widths.append(max(_W_MIN, min(longest + 2, _W_MAX)))
    return widths


def _info_xml(info: dict) -> str:
    rows = [("Mục", "Giá trị")] + [(str(k), str(v)) for k, v in info.items()]
    body = [_row(1, rows[0], 2, style=_HEADER_STYLE, height=_HEADER_HEIGHT)]
    for i, values in enumerate(rows[1:], start=2):
        body.append(_row(i, values, 2))
    return (_HEADER + '<sheetViews><sheetView workbookViewId="0"/></sheetViews>'
            '<sheetFormatPr defaultRowHeight="15"/>'
            '<cols><col min="1" max="1" width="26" customWidth="1"/>'
            '<col min="2" max="2" width="70" customWidth="1"/></cols>'
            '<sheetData>' + "".join(body) + '</sheetData></worksheet>')


def _workbook(sheet_name: str, with_info: bool) -> str:
    name = quoteattr(re.sub(r"[\[\]:*?/\\]", " ", sheet_name)[:31] or "Messages")
    sheets = f'<sheet name={name} sheetId="1" r:id="rId1"/>'
    if with_info:
        sheets += '<sheet name="Thông tin" sheetId="2" r:id="rId2"/>'
    return ('<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
            '<workbook xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main"'
            ' xmlns:r="http://schemas.openxmlformats.org/officeDocument/2006/relationships">'
            '<bookViews><workbookView activeTab="0"/></bookViews>'
            f'<sheets>{sheets}</sheets></workbook>')


def _workbook_rels(with_info: bool) -> str:
    parts = ['<Relationship Id="rId1" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/worksheet" Target="worksheets/sheet1.xml"/>']
    if with_info:
        parts.append('<Relationship Id="rId2" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/worksheet" Target="worksheets/sheet2.xml"/>')
    parts.append('<Relationship Id="rId3" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/styles" Target="styles.xml"/>')
    return ('<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
            '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
            + "".join(parts) + '</Relationships>')


def _content_types(with_info: bool) -> str:
    parts = [_sheet_override(1)]
    if with_info:
        parts.append(_sheet_override(2))
    return ('<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
            '<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types">'
            '<Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/>'
            '<Default Extension="xml" ContentType="application/xml"/>'
            '<Override PartName="/xl/workbook.xml" ContentType="application/vnd.openxmlformats-'
            'officedocument.spreadsheetml.sheet.main+xml"/>'
            + "".join(parts) +
            '<Override PartName="/xl/styles.xml" ContentType="application/vnd.openxmlformats-'
            'officedocument.spreadsheetml.styles+xml"/></Types>')


def _sheet_override(n: int) -> str:
    return ('<Override PartName="/xl/worksheets/sheet%d.xml" ContentType="application/vnd.openxmlformats-'
            'officedocument.spreadsheetml.worksheet+xml"/>' % n)


def write_xlsx(out: str | Path, headers, rows, *, sheet_name: str = "Messages",
               widths: list[int] | None = None, info: dict | None = None,
               highlight_idx: int | None = None, links=None, link_idx: int | None = None,
               progress: Callable[[float], None] | None = None,
               total_rows: int | None = None) -> int:
    """Ghi một tờ 'Messages' (tiêu đề + `rows`) và tờ 'Thông tin' (nếu có). Trả về số dòng dữ liệu.

    highlight_idx: chỉ số cột mà ô có nội dung sẽ được tô vàng nhạt (tin nhắn phục hồi).
    links/link_idx: liên kết cho cột đính kèm (mỗi phần tử ứng với một dòng, None = không có tệp).
    """
    out = Path(out)
    headers = [str(h) for h in headers]
    width = len(headers)
    iterator = iter(rows)
    sample = list(islice(iterator, _SAMPLE))
    widths = widths or _widths(headers, sample)
    link_iter = iter(links) if link_idx is not None and links is not None else None
    hyper: list[tuple[int, int, str]] | None = [] if link_iter is not None else None
    total = 0
    with zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED, compresslevel=6) as zf:
        zf.writestr("[Content_Types].xml", _content_types(bool(info)))
        zf.writestr("_rels/.rels", _ROOT_RELS)
        zf.writestr("xl/workbook.xml", _workbook(sheet_name, bool(info)))
        zf.writestr("xl/_rels/workbook.xml.rels", _workbook_rels(bool(info)))
        zf.writestr("xl/styles.xml", _STYLES)
        with zf.open("xl/worksheets/sheet1.xml", "w") as fh:
            cols = "".join(f'<col min="{i + 1}" max="{i + 1}" width="{w}" customWidth="1"/>'
                           for i, w in enumerate(widths))
            fh.write((_HEADER + '<sheetViews><sheetView tabSelected="1" workbookViewId="0">'
                      '<pane ySplit="1" topLeftCell="A2" activePane="bottomLeft" state="frozen"/>'
                      '<selection pane="bottomLeft" activeCell="A2" sqref="A2"/></sheetView></sheetViews>'
                      f'<sheetFormatPr defaultRowHeight="{_DATA_HEIGHT}"/>'
                      f'<cols>{cols}</cols><sheetData>').encode("utf-8"))
            fh.write(_row(1, headers, width, style=_HEADER_STYLE, height=_HEADER_HEIGHT).encode("utf-8"))
            buffer = []
            for values in chain(sample, iterator):
                total += 1
                link = next(link_iter, None) if link_iter is not None else None
                buffer.append(_row(total + 1, values, width, highlight=highlight_idx, link_idx=link_idx,
                                   link=link, links_out=hyper))
                if len(buffer) >= 500:
                    fh.write("".join(buffer).encode("utf-8"))
                    buffer.clear()
                    if progress is not None and total_rows:
                        progress(min(99.0, total / total_rows * 100.0))
            if buffer:
                fh.write("".join(buffer).encode("utf-8"))
            if progress is not None:
                progress(100.0)
            fh.write(b"</sheetData>")
            if total:
                last = f"{_letters(width)}{total + 1}"
                fh.write(f'<autoFilter ref="A1:{last}"/>'.encode())
            if hyper:
                refs = "".join(f'<hyperlink ref="{_letters(col)}{row}" r:id="rId{n}"/>'
                               for n, (row, col, _t) in enumerate(hyper, start=1))
                fh.write(f'<hyperlinks>{refs}</hyperlinks>'.encode())
            fh.write(b"</worksheet>")
        if hyper:
            rels = "".join(
                f'<Relationship Id="rId{n}" Type="http://schemas.openxmlformats.org/officeDocument/2006/'
                f'relationships/hyperlink" Target={quoteattr(target)} TargetMode="External"/>'
                for n, (_row, _col, target) in enumerate(hyper, start=1))
            zf.writestr("xl/worksheets/_rels/sheet1.xml.rels",
                        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
                        '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
                        + rels + '</Relationships>')
        if info:
            zf.writestr("xl/worksheets/sheet2.xml", _info_xml(info))
    return total
