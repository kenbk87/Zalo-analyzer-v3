"""Xuất dữ liệu: XLSX thật, HTML, CSV; sao chép tệp đính kèm; ghi audit log."""
from __future__ import annotations

import csv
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
from zalo_analyzer.core.services.xlsx import write_xlsx

_LEADING_ZERO = re.compile(r"0\d+")      # Excel bỏ số 0 đầu -> bọc dạng ="..."
FORMATS = ("xlsx", "html", "csv")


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

    # -- xuất theo lô (dữ liệu lớn) ------------------------------------------
    def export_by_batches(self, headers: list[str], batches, dest_dir: str | Path, fmt: str,
                          info: dict | None = None, links=None, stem: str = "Zalo messages") -> Path:
        """Xuất khi KHÔNG dựng cả bảng trong RAM: `batches` sinh ra từng lô dòng (đúng thứ tự cột `headers`).

        CSV/HTML ghi nối tiếp; XLSX cũng ghi thẳng ra file nên bộ nhớ chỉ còn một lô.
        """
        if fmt not in FORMATS:
            raise ValueError(f"Định dạng không hỗ trợ: {fmt}")
        dest = Path(dest_dir)
        dest.mkdir(parents=True, exist_ok=True)
        out = dest / f"{stem}.{fmt}"
        if fmt == "csv":
            rows = self._csv_batches(headers, batches, out)
        elif fmt == "html":
            rows = self._html_batches(headers, batches, out, info or {}, title=stem)
        else:
            rows = self._xlsx_batches(headers, batches, out, info or {}, links)
        if not rows:
            raise ValueError("Chưa có dữ liệu để trích xuất")
        digest = sha256_file(out)
        self.audit.add("export", {"file": str(out), "rows": rows, "sha256": digest})
        self.reporter.log(f"Đã xuất {out.name} (SHA-256: {digest[:16]}...)")
        return out

    @staticmethod
    def _excel_safe(value):
        return f'="{value}"' if isinstance(value, str) and _LEADING_ZERO.fullmatch(value) else value

    def _csv_batches(self, headers: list[str], batches, out: Path) -> int:
        rows = 0
        with open(out, "w", encoding="utf-8-sig", newline="") as fd:
            writer = csv.writer(fd)
            writer.writerow(headers)
            for batch in batches:
                writer.writerows([self._excel_safe(v) for v in row] for row in batch)
                rows += len(batch)
        return rows

    @staticmethod
    def _html_batches(headers: list[str], batches, out: Path, info: dict, title: str = "Zalo messages") -> int:
        meta = "".join(f"<li><b>{html.escape(str(k))}:</b> {html.escape(str(v))}</li>" for k, v in info.items())
        esc = html.escape
        rows = 0
        with open(out, "w", encoding="utf-8") as fd:
            fd.write(f"<!DOCTYPE html><html><head><meta charset='utf-8'><title>{html.escape(title)}</title>"
                     "<style>body{font-family:Segoe UI,Arial,sans-serif;font-size:13px}"
                     "table{border-collapse:collapse}td,th{border:1px solid #bbb;padding:3px 6px;vertical-align:top}"
                     "th{background:#eee}</style></head><body>"
                     f"<ul>{meta}</ul><table><thead><tr>"
                     + "".join(f"<th>{esc(str(h))}</th>" for h in headers) + "</tr></thead><tbody>")
            for batch in batches:
                for row in batch:
                    fd.write("<tr>" + "".join(f"<td>{esc('' if v is None else str(v))}</td>" for v in row) + "</tr>")
                rows += len(batch)
            fd.write("</tbody></table></body></html>")
        return rows

    def _xlsx_batches(self, headers: list[str], batches, out: Path, info: dict, links) -> int:
        status = COLUMN_LABELS["status"]
        attachment = COLUMN_LABELS["attachment"]
        return write_xlsx(
            out, headers, (row for batch in batches for row in batch), info=info,
            highlight_idx=headers.index(status) if status in headers else None,
            links=links, link_idx=headers.index(attachment) if attachment in headers else None)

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
        headers = [str(df.index.name or "")] + [str(c) for c in df.columns]
        rows = ([index] + ["" if pd.isna(v) else v for v in values]
                for index, values in zip(df.index, df.itertuples(index=False, name=None), strict=False))
        status = COLUMN_LABELS["status"]
        attachment = COLUMN_LABELS["attachment"]
        write_xlsx(out, headers, rows, info=info,
                   highlight_idx=headers.index(status) if status in headers else None,
                   links=links, link_idx=headers.index(attachment) if attachment in headers else None)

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
                if src.archive is None or not src.archive_prefix:
                    # metadata hồ sơ hỏng: nói rõ tệp nào thay vì lỗi thuộc tính khó hiểu
                    raise ValueError(f"Tệp đính kèm «{src.label}» thiếu thông tin ảnh nén")
                self.reporter.log(f"Đang trích xuất {src.archive_prefix} từ {src.archive.name} -> {target}")
                ArchiveReader(src.archive).extract_prefix(src.archive_prefix, target, self.reporter)
                origin = f"{src.archive}!{src.archive_prefix}"
            total += sum(1 for p in target.rglob("*") if p.is_file())
            self.audit.add("copy_attachments", {"from": origin, "to": str(target)})
        return total
