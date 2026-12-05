"""Xuất PDF tóm tắt hồ sơ bằng Qt (không cần thư viện PDF ngoài)."""
from __future__ import annotations

import html
from pathlib import Path
from typing import Any

from PySide6.QtGui import QPdfWriter, QTextDocument


def _value(context: dict, key: str) -> str:
    value = context.get(key)
    return "" if value is None else str(value)


def _rows(context: dict) -> list[tuple[str, str]]:
    return [
        ("Tên hồ sơ", _value(context, "ten_ho_so")),
        ("Số hồ sơ", _value(context, "so_ho_so")),
        ("Chủ thiết bị", _value(context, "chu_thiet_bi")),
        ("Thiết bị", _value(context, "thiet_bi")),
        ("Giám định viên", _value(context, "giam_dinh_vien")),
        ("Trạng thái", _value(context, "trang_thai_ho_so")),
        ("Nhãn", _value(context, "nhan_ho_so")),
        ("Ưu tiên", _value(context, "muc_uu_tien")),
        ("Lý do đóng", _value(context, "ly_do_dong")),
        ("Người đóng", _value(context, "nguoi_dong")),
        ("Thời điểm đóng", _value(context, "thoi_diem_dong")),
        ("Nền tảng", _value(context, "nen_tang")),
        ("Số tài khoản Zalo", _value(context, "so_tk_zalo")),
        ("Số hội thoại", _value(context, "so_hoi_thoai")),
        ("Số tin nhắn", _value(context, "so_tin_nhan")),
        ("Tin nhắn phục hồi", _value(context, "phuc_hoi_tom_tat")),
        ("SHA-256 ảnh gốc", _value(context, "sha256_anh")),
        ("Kiểm tra toàn vẹn", _value(context, "trang_thai_toan_ven")),
        ("Múi giờ hiển thị", _value(context, "mui_gio")),
        ("Phiên bản công cụ", _value(context, "phien_ban_tool")),
        ("Thời điểm phân tích", _value(context, "thoi_diem_phan_tich")),
        ("Người xuất", _value(context, "nguoi_xuat")),
    ]


def _history_table(context: dict) -> str:
    history = context.get("lich_su_trang_thai") or []
    if not history:
        return ""
    cells = "".join(
        "<tr><td>" + html.escape(str(item.get("thoi_gian") or "")) + "</td>"
        "<td>" + html.escape(str(item.get("tu") or "")) + "</td>"
        "<td>" + html.escape(str(item.get("den") or "")) + "</td>"
        "<td>" + html.escape(str(item.get("ly_do") or "")) + "</td></tr>"
        for item in history if isinstance(item, dict))
    return ("<h2>Lịch sử trạng thái</h2>"
            "<table><tr><th>Thời gian</th><th>Từ</th><th>Đến</th>"
            "<th>Lý do</th></tr>" + cells + "</table>")


def _html(context: dict) -> str:
    body = "".join("<tr><th>" + html.escape(label) + "</th><td>" +
                   html.escape(value or "—") + "</td></tr>"
                   for label, value in _rows(context))
    return ("<html><body style=\"font-family: Arial, sans-serif;\">"
            "<h1>BÁO CÁO TÓM TẮT HỒ SƠ</h1>"
            "<table border=\"1\" cellspacing=\"0\" cellpadding=\"5\">" + body + "</table>"
            + _history_table(context) +
            "<h2>Phương pháp</h2><p>" + html.escape(_value(context, "phuong_phap")) + "</p>"
            "<h2>Giới hạn phục hồi</h2><p>" + html.escape(_value(context, "gioi_han")) + "</p>"
            "<p><i>Tài liệu này chỉ tóm tắt metadata hồ sơ. Báo cáo đầy đủ "
            "theo mẫu đơn vị được tạo ở định dạng .docx.</i></p>"
            "</body></html>")


class ReportPdfService:
    """Tạo PDF tóm tắt từ context của ReportService."""

    def create(self, context: dict[str, Any], output: str | Path) -> Path:
        out = Path(output)
        if out.suffix.lower() != ".pdf":
            out = out.with_suffix(".pdf")
        out.parent.mkdir(parents=True, exist_ok=True)
        doc = QTextDocument()
        doc.setHtml(_html(context))
        writer = QPdfWriter(str(out))
        doc.print_(writer)
        return out
