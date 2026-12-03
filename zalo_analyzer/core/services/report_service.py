"""Tạo báo cáo .docx từ template (docxtpl)."""
from __future__ import annotations

from datetime import datetime, timezone
from pathlib import Path

from zalo_analyzer.config.constants import APP_NAME, APP_VERSION
from zalo_analyzer.core.models import ParseResult
from zalo_analyzer.core.recovery.coverage import RECOVERY_LIMITATIONS, RecoveryCoverage
from zalo_analyzer.core.timeutil import format_tz


class ReportService:
    def __init__(self, template: str | Path):
        self.template = Path(template)

    def build_context(self, result: ParseResult, tz_hours: float, evidence_sha256: str = "") -> dict:
        owners = result.accounts
        return {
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
            "thoi_diem_phan_tich": datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M:%S UTC"),
        }

    def build_context_from_meta(self, meta: dict, tz_hours: float, evidence_sha256: str = "") -> dict:
        """Giống build_context nhưng dùng metadata của case DB (không cần giữ ParseResult trong bộ nhớ)."""
        owners = meta.get("accounts", [])
        return {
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
            "thoi_diem_phan_tich": datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M:%S UTC"),
        }

    def create(self, context: dict, output: str | Path) -> Path:
        if not self.template.is_file():
            raise FileNotFoundError(f"Không tìm thấy template báo cáo: {self.template}")
        from docxtpl import DocxTemplate  # import muộn: chỉ cần khi tạo báo cáo
        doc = DocxTemplate(str(self.template))
        doc.render(context)  # docxtpl dùng render(); 'merge' của bản cũ không tồn tại
        out = Path(output)
        doc.save(str(out))
        return out
