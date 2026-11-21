"""Xuất dữ liệu: XLSX thật, HTML, CSV; sao chép tệp đính kèm; ghi audit log."""
from __future__ import annotations

import html
import re
import shutil
from pathlib import Path

import pandas as pd

from zalo_analyzer.config.constants import COLUMN_LABELS
from zalo_analyzer.core.evidence.archive import ArchiveReader
from zalo_analyzer.core.evidence.integrity import AuditLog, sha256_file
from zalo_analyzer.core.models import AttachmentSource
from zalo_analyzer.core.reporter import NULL_REPORTER, Reporter

_ILLEGAL_XLSX = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f]")
FORMATS = ("xlsx", "html", "csv")


def _clean(df: pd.DataFrame) -> pd.DataFrame:
    return df.apply(lambda col: col.map(lambda v: _ILLEGAL_XLSX.sub("", v) if isinstance(v, str) else v))


class ExportService:
    def __init__(self, audit: AuditLog, reporter: Reporter = NULL_REPORTER):
        self.audit = audit
        self.reporter = reporter

    def export_messages(self, df: pd.DataFrame, dest_dir: str | Path, fmt: str, info: dict | None = None,
                        links: list[str | None] | None = None) -> Path:
        if fmt not in FORMATS:
            raise ValueError(f"Định dạng không hỗ trợ: {fmt}")
        if df.empty:
            raise ValueError("Chưa có dữ liệu để trích xuất")
        dest = Path(dest_dir)
        dest.mkdir(parents=True, exist_ok=True)
        out = dest / f"Zalo messages.{fmt}"
        if fmt == "xlsx":
            self._xlsx(df, out, info or {}, links)
        else:
            {"html": self._html, "csv": self._csv}[fmt](df, out, info or {})
        digest = sha256_file(out)
        self.audit.add("export", {"file": str(out), "rows": len(df), "sha256": digest})
        self.reporter.log(f"Đã xuất {out.name} (SHA-256: {digest[:16]}...)")
        return out

    # -- định dạng -------------------------------------------------------------
    @staticmethod
    def _csv(df: pd.DataFrame, out: Path, info: dict) -> None:
        content = COLUMN_LABELS["content"]
        safe = df.copy()
        # Excel bỏ số 0 đầu của chuỗi toàn chữ số (vd. số điện thoại): bọc dạng ="..." chỉ cho các ô đó
        mask = safe[content].str.fullmatch(r"0\d+")
        safe.loc[mask, content] = safe.loc[mask, content].map('="{}"'.format)
        safe.to_csv(out, encoding="utf-8-sig", na_rep="")

    @staticmethod
    def _html(df: pd.DataFrame, out: Path, info: dict) -> None:
        meta = "".join(f"<li><b>{html.escape(str(k))}:</b> {html.escape(str(v))}</li>" for k, v in info.items())
        table = df.to_html(justify="center", bold_rows=False)
        out.write_text(
            "<!DOCTYPE html><html><head><meta charset='utf-8'><title>Zalo messages</title>"
            "<style>body{font-family:Segoe UI,Arial,sans-serif;font-size:13px}"
            "table{border-collapse:collapse}td,th{border:1px solid #bbb;padding:3px 6px;vertical-align:top}"
            "th{background:#eee}</style></head><body>"
            f"<ul>{meta}</ul>{table}</body></html>",
            encoding="utf-8")

    @staticmethod
    def _xlsx(df: pd.DataFrame, out: Path, info: dict, links: list[str | None] | None = None) -> None:
        with pd.ExcelWriter(out, engine="openpyxl") as writer:
            _clean(df).to_excel(writer, sheet_name="Messages")
            ws = writer.sheets["Messages"]
            ws.freeze_panes = "A2"
            ws.auto_filter.ref = ws.dimensions
            for i, col in enumerate(df.columns, start=2):
                width = min(max(len(str(col)), int(df[col].astype(str).str.len().quantile(0.9) or 0)) + 2, 60)
                ws.column_dimensions[ws.cell(row=1, column=i).column_letter].width = width
            status = COLUMN_LABELS["status"]
            if status in df.columns:  # tô nền đỏ nhạt các dòng tin nhắn phục hồi
                from openpyxl.styles import PatternFill
                fill = PatternFill("solid", start_color="FDE8E8", end_color="FDE8E8")
                for pos in [i for i, v in enumerate(df[status].to_numpy()) if v][:50_000]:
                    for cell in ws[pos + 2]:
                        cell.fill = fill
            att = COLUMN_LABELS["attachment"]
            if links and att in df.columns:   # liên kết tương đối tới tệp trong thư mục Attachments đã xuất
                col = list(df.columns).index(att) + 2
                for pos, link in [(i, l) for i, l in enumerate(links) if l][:50_000]:
                    cell = ws.cell(row=pos + 2, column=col)
                    cell.hyperlink = link
                    cell.style = "Hyperlink"
            if info:
                pd.DataFrame({"Mục": list(info), "Giá trị": [str(v) for v in info.values()]}) \
                    .to_excel(writer, sheet_name="Thông tin", index=False)

    # -- tệp đính kèm -------------------------------------------------------
    def copy_attachments(self, sources: list[AttachmentSource], dest_dir: str | Path) -> int:
        dest_root = Path(dest_dir) / "Attachments"
        total = 0
        for src in sources:
            target = dest_root / src.label
            if src.path is not None:
                self.reporter.log(f"Đang sao chép {src.path} -> {target}")
                shutil.copytree(src.path, target, dirs_exist_ok=True)
                origin = str(src.path)
            else:  # lấy trực tiếp từ file ảnh nén, lúc này mới giải nén phần đính kèm
                self.reporter.log(f"Đang trích xuất {src.archive_prefix} từ {src.archive.name} -> {target}")
                ArchiveReader(src.archive).extract_prefix(src.archive_prefix, target, self.reporter)
                origin = f"{src.archive}!{src.archive_prefix}"
            total += sum(1 for p in target.rglob("*") if p.is_file())
            self.audit.add("copy_attachments", {"from": origin, "to": str(target)})
        return total
