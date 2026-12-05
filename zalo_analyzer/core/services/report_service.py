"""Tạo báo cáo .docx từ template (docxtpl, có dự phòng không phụ thuộc)."""
from __future__ import annotations

import re
import zipfile
from datetime import datetime, timezone
from pathlib import Path
from xml.sax.saxutils import escape

from zalo_analyzer.config.constants import APP_NAME, APP_VERSION
from zalo_analyzer.core.models import ParseResult
from zalo_analyzer.core.recovery.coverage import RECOVERY_LIMITATIONS, RecoveryCoverage
from zalo_analyzer.core.timeutil import format_iso, format_ms, format_tz

_WORD_XML_PART = re.compile(r"^word/(document|header\d*|footer\d*|footnotes|endnotes)\.xml$")


def _state_label(value: str) -> str:
    return "Đã đóng" if (value or "") in ("closed", "archived") else "Đang mở"


def _state_history_rows(meta: dict,
                        tz_hours: float = 7.0) -> list[dict]:
    rows = []
    for item in meta.get("state_history") or []:
        if not isinstance(item, dict):
            continue
        rows.append({
            "thoi_gian": format_iso(item.get("time_utc"), tz_hours),
            "tu": _state_label(str(item.get("from") or "")),
            "den": _state_label(str(item.get("to") or "")),
            "ly_do": item.get("reason") or "",
            "nguoi_thuc_hien": item.get("actor") or "",
        })
    return rows


def _case_fields(meta: dict, tz_hours: float = 7.0) -> dict:
    return {
        "ten_ho_so": meta.get("case_name") or "",
        "so_ho_so": meta.get("case_number") or "",
        "chu_thiet_bi": meta.get("owner") or "",
        "thiet_bi": meta.get("device") or "",
        "giam_dinh_vien": meta.get("officer") or "",
        "ghi_chu_ho_so": meta.get("note") or "",
        "trang_thai_ho_so": _state_label(str(meta.get("state") or "")),
        "nhan_ho_so": ", ".join(str(tag) for tag in (meta.get("tags") or [])),
        "muc_uu_tien": {"high": "Cao", "urgent": "Khẩn"}.get(
            str(meta.get("priority") or "normal"), "Bình thường"),
        "ly_do_dong": meta.get("close_reason") or "",
        "nguoi_dong": meta.get("closed_by") or "",
        "thoi_diem_dong": format_iso(meta.get("closed_at"), tz_hours),
        "lich_su_trang_thai": _state_history_rows(meta, tz_hours),
        "phuong_phap": (
            "Dữ liệu được trích xuất từ ảnh sao lưu, chuẩn hóa về tin nhắn / "
            "liên hệ / cuộc gọi, sắp xếp theo thời gian UTC và đối chiếu SHA-256 "
            "của ảnh gốc với manifest bằng chứng."),
        "gioi_han": " ".join(RECOVERY_LIMITATIONS),
    }


def _replace_in_paragraph(paragraph, context: dict) -> None:
    """Thay biến Jinja đơn giản trong một đoạn văn (giữ định dạng run đầu)."""
    text = paragraph.text
    if "{{" not in text:
        return
    replaced = text
    for key, value in context.items():
        for token in ("{{ " + str(key) + " }}", "{{" + str(key) + "}}"):
            if token in replaced:
                replaced = replaced.replace(token, "" if value is None else str(value))
    if replaced == text:
        return
    if paragraph.runs:
        paragraph.runs[0].text = replaced
        for run in paragraph.runs[1:]:
            run.text = ""
    else:
        paragraph.add_run(replaced)


def _replace_in_tables(tables, context: dict) -> None:
    for table in tables:
        for row in table.rows:
            for cell in row.cells:
                for paragraph in cell.paragraphs:
                    _replace_in_paragraph(paragraph, context)
                _replace_in_tables(cell.tables, context)


def _placeholder_pattern(key: str) -> re.Pattern:
    """Khớp {{ key }} kể cả khi Word cắt placeholder thành nhiều run."""
    gap = r"(?:<[^>]+>|\s)*"
    body = gap.join(re.escape(char) for char in str(key))
    return re.compile(r"\{\{" + gap + body + gap + r"\}\}")


def _render_with_zip_xml(template: Path, context: dict, output: Path) -> Path:
    """Điền placeholder trực tiếp trong XML của .docx – không cần thư viện ngoài.

    Word thường cắt một placeholder thành nhiều run; biểu thức chèn cho phép thẻ XML
    nằm giữa các ký tự nên vẫn thay đúng. Định dạng của run chứa placeholder được giữ.
    """
    output.parent.mkdir(parents=True, exist_ok=True)
    tmp = output.with_name(output.name + ".tmp")
    try:
        with zipfile.ZipFile(template) as src, zipfile.ZipFile(tmp, "w") as dst:
            for info in src.infolist():
                data = src.read(info.filename)
                if _WORD_XML_PART.match(info.filename):
                    text = data.decode("utf-8")
                    for key, value in context.items():
                        replacement = escape("" if value is None else str(value))
                        text = _placeholder_pattern(key).sub(replacement, text)
                    data = text.encode("utf-8")
                dst.writestr(info, data)
        tmp.replace(output)
    finally:
        try:
            tmp.unlink(missing_ok=True)
        except OSError:
            pass
    return output


def _render_with_python_docx(template: Path, context: dict, output: Path) -> Path:
    """Dự phòng khi thiếu docxtpl: điền các biến đơn giản bằng python-docx."""
    from docx import Document
    doc = Document(str(template))
    for paragraph in doc.paragraphs:
        _replace_in_paragraph(paragraph, context)
    _replace_in_tables(doc.tables, context)
    for section in doc.sections:
        for paragraph in section.header.paragraphs:
            _replace_in_paragraph(paragraph, context)
        for paragraph in section.footer.paragraphs:
            _replace_in_paragraph(paragraph, context)
    doc.save(str(output))
    return output


class ReportService:
    def __init__(self, template: str | Path):
        self.template = Path(template)

    def build_context(self, result: ParseResult, tz_hours: float, evidence_sha256: str = "") -> dict:
        owners = result.accounts
        context = _case_fields({}, tz_hours)
        context.update({
            # Các biến đã có trong Report.docx cũ - giữ nguyên tên để template tiếp tục dùng được
            "so_tk_zalo": str(len(owners)),
            "id_chu_tk": ", ".join(str(a.id) for a in owners),
            "ten_chu_tk": ", ".join(a.name for a in owners if a.name),
            # Biến mới (thêm vào template nếu cần)
            "nen_tang": result.platform,
            "so_hoi_thoai": str(result.conversation_count),
            "so_tin_nhan": str(len(result.messages)),
        "phuc_hoi_tom_tat": RecoveryCoverage.from_meta(result.recovery).summary_line(),
        "phuc_hoi_ghi_chu": RecoveryCoverage.from_meta(result.recovery).notes_line(),
        "phuc_hoi_gioi_han": " ".join(RECOVERY_LIMITATIONS),
            "mui_gio": format_tz(tz_hours),
            "sha256_anh": evidence_sha256,
            "phien_ban_tool": f"{APP_NAME} {APP_VERSION}",
            "thoi_diem_phan_tich": format_ms(
                datetime.now(timezone.utc).timestamp() * 1000, tz_hours)
            + " (" + format_tz(tz_hours) + ")",
        })
        return context

    def build_context_from_meta(self, meta: dict, tz_hours: float, evidence_sha256: str = "") -> dict:
        """Giống build_context nhưng dùng metadata của case DB (không cần giữ ParseResult trong bộ nhớ)."""
        owners = meta.get("accounts", [])
        context = _case_fields(meta, tz_hours)
        context.update({
            "so_tk_zalo": str(len(owners)),
            "id_chu_tk": ", ".join(str(a["id"]) for a in owners),
            "ten_chu_tk": ", ".join(a["name"] for a in owners if a.get("name")),
            "nen_tang": meta.get("platform", ""),
            "so_hoi_thoai": str(meta.get("conversation_count", 0)),
            "so_tin_nhan": str(meta.get("message_count", 0)),
        "phuc_hoi_tom_tat": RecoveryCoverage.from_meta(meta.get("recovery")).summary_line(),
        "phuc_hoi_ghi_chu": RecoveryCoverage.from_meta(meta.get("recovery")).notes_line(),
        "phuc_hoi_gioi_han": " ".join(RECOVERY_LIMITATIONS),
            "mui_gio": format_tz(tz_hours),
            "sha256_anh": evidence_sha256 or meta.get("sha256", ""),
            "phien_ban_tool": f"{APP_NAME} {APP_VERSION}",
            "thoi_diem_phan_tich": format_ms(
                datetime.now(timezone.utc).timestamp() * 1000, tz_hours)
            + " (" + format_tz(tz_hours) + ")",
        })
        return context

    def create(self, context: dict, output: str | Path) -> Path:
        if not self.template.is_file():
            raise FileNotFoundError(f"Không tìm thấy template báo cáo: {self.template}")
        out = Path(output)
        try:
            from docxtpl import DocxTemplate  # import muộn: chỉ cần khi tạo báo cáo
        except ModuleNotFoundError:
            # Máy chạy bằng Python hệ thống có thể chỉ có PySide6, thiếu docxtpl.
            # Mẫu chuẩn chỉ dùng biến đơn giản nên điền thẳng vào XML là đủ.
            try:
                return _render_with_zip_xml(self.template, context, out)
            except Exception:  # noqa: BLE001 - thử tiếp bằng python-docx nếu có
                return _render_with_python_docx(self.template, context, out)
        doc = DocxTemplate(str(self.template))
        doc.render(context)  # docxtpl dùng render(); 'merge' của bản cũ không tồn tại
        doc.save(str(out))
        return out
