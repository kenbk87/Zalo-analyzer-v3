"""Mẫu báo cáo .docx mặc định.

Engine cũ đọc mẫu tại `<repo>/Report.docx` (hằng REPORT_TEMPLATE). Repo mã
nguồn có thể không kèm tệp nhị phân này, nên lớp Qt tự sinh một mẫu tối
thiểu bằng python-docx (phụ thuộc sẵn có của docxtpl) và dùng đúng các biến
Jinja mà ReportService.build_context_from_meta() cung cấp.

Thứ tự ưu tiên:
1. <repo>/Report.docx nếu có (mẫu chính thức của đơn vị).
2. <data>/Report.docx — mẫu đã sinh, dùng lại cho các lần sau.
Nếu không ghi được thì trả về tệp tạm (ReportService vẫn đọc được).
"""
from __future__ import annotations

import tempfile
import zipfile
from pathlib import Path

from zalo_analyzer.config.constants import (APP_AUTHOR, APP_NAME, APP_VERSION,
                                            PROJECT_ROOT)

from ..context import _default_data_dir


def user_template_path() -> Path:
    return Path(_default_data_dir()) / "Report.docx"


def _template_current(path: Path) -> bool:
    """Mẫu cũ (trước khi có metadata vòng đời) cần được sinh lại."""
    try:
        with zipfile.ZipFile(path) as package:
            xml = package.read("word/document.xml").decode("utf-8")
        return "so_ho_so" in xml and "phuong_phap" in xml
    except (OSError, KeyError, zipfile.BadZipFile):
        return False


def ensure_report_template(dest: Path | None = None) -> Path:
    """Trả về đường dẫn mẫu báo cáo dùng được, sinh mới nếu còn thiếu."""
    shipped = Path(PROJECT_ROOT) / "Report.docx"
    if shipped.is_file() and shipped.stat().st_size > 0:
        return shipped
    target = Path(dest) if dest else user_template_path()
    if target.is_file() and target.stat().st_size > 0 and _template_current(target):
        return target
    try:
        target.parent.mkdir(parents=True, exist_ok=True)
        _build_default(target)
        return target
    except Exception:  # noqa: BLE001 - thiếu python-docx hoặc không ghi được
        try:
            fallback = Path(tempfile.gettempdir()) / "ZaloAnalyzer_Report.docx"
            _build_default(fallback)
            return fallback
        except Exception:  # noqa: BLE001
            return target


def _build_default(target: Path) -> None:
    from docx import Document
    from docx.enum.text import WD_ALIGN_PARAGRAPH
    from docx.shared import Pt

    doc = Document()
    style = doc.styles["Normal"]
    style.font.name = "Times New Roman"
    style.font.size = Pt(12)

    title = doc.add_paragraph()
    title.alignment = WD_ALIGN_PARAGRAPH.CENTER
    run = title.add_run("BÁO CÁO PHÂN TÍCH DỮ LIỆU ZALO")
    run.bold = True
    run.font.size = Pt(16)

    sub = doc.add_paragraph()
    sub.alignment = WD_ALIGN_PARAGRAPH.CENTER
    sub.add_run("{{ phien_ban_tool }}").italic = True

    doc.add_paragraph()
    doc.add_paragraph("I. THÔNG TIN VỤ VIỆC").runs[0].bold = True
    for label, value in (
        ("Thời điểm phân tích", "{{ thoi_diem_phan_tich }}"),
        ("Nền tảng", "{{ nen_tang }}"),
        ("Số tài khoản Zalo", "{{ so_tk_zalo }}"),
        ("ID chủ tài khoản", "{{ id_chu_tk }}"),
        ("Tên chủ tài khoản", "{{ ten_chu_tk }}"),
        ("Số hội thoại", "{{ so_hoi_thoai }}"),
        ("Số tin nhắn", "{{ so_tin_nhan }}"),
        ("Múi giờ hiển thị", "{{ mui_gio }}"),
        ("Số hồ sơ", "{{ so_ho_so }}"),
        ("Chủ thiết bị", "{{ chu_thiet_bi }}"),
        ("Thiết bị", "{{ thiet_bi }}"),
        ("Giám định viên", "{{ giam_dinh_vien }}"),
        ("Trạng thái hồ sơ", "{{ trang_thai_ho_so }}"),
        ("Nhãn", "{{ nhan_ho_so }}"),
        ("Ưu tiên", "{{ muc_uu_tien }}"),
        ("Lý do đóng", "{{ ly_do_dong }}"),
        ("Người đóng", "{{ nguoi_dong }}"),
        ("Thời điểm đóng", "{{ thoi_diem_dong }}"),
    ):
        doc.add_paragraph(f"{label}: {value}", style="List Bullet")

    doc.add_paragraph("II. XÁC THỰC BẰNG CHỨNG").runs[0].bold = True
    doc.add_paragraph("SHA-256 của ảnh bằng chứng: {{ sha256_anh }}", style="List Bullet")
    doc.add_paragraph("III. PHƯƠNG PHÁP VÀ GIỚI HẠN").runs[0].bold = True
    doc.add_paragraph("Phương pháp: {{ phuong_phap }}", style="List Bullet")
    doc.add_paragraph("Giới hạn phục hồi: {{ gioi_han }}", style="List Bullet")
    doc.add_paragraph(
        "Báo cáo được tạo tự động từ cơ sở dữ liệu vụ việc. Số liệu chi tiết "
        "kèm theo tệp xuất (XLSX/CSV/HTML) của từng bảng dữ liệu."
    )
    doc.add_paragraph()
    footer = doc.add_paragraph(f"{APP_NAME} {APP_VERSION} — {APP_AUTHOR}")
    footer.alignment = WD_ALIGN_PARAGRAPH.RIGHT
    doc.save(str(target))

