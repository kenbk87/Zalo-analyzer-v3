"""Xuất dữ liệu: XLSX thật, HTML, CSV; sao chép tệp đính kèm; ghi audit log."""
from __future__ import annotations

import contextlib
import csv
import html
import os
import re
import shutil
import tempfile
import threading
import time
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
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
                        links: list[str | None] | None = None,
                        progress: Callable[[float], None] | None = None,
                        fallbacks: list[Path] | None = None) -> Path:
        if fmt not in FORMATS:
            raise ValueError(f"Định dạng không hỗ trợ: {fmt}")
        if df.empty:
            raise ValueError("Chưa có dữ liệu để trích xuất")

        def write(target: Path) -> None:
            if fmt == "xlsx":
                self._xlsx(df, target, info or {}, links, progress=progress)
            else:
                {"html": self._html, "csv": self._csv}[fmt](
                    df, target, info or {}, progress=progress, total_rows=len(df))

        out = self._run_write(Path(dest_dir), "Zalo messages", fmt, write, fallbacks)
        digest = sha256_file(out)
        self.audit.add("export", {"file": str(out), "rows": len(df), "sha256": digest})
        self.reporter.log(f"Đã xuất {out.name} (SHA-256: {digest[:16]}...)")
        return out

    # -- xuất theo lô (dữ liệu lớn) ------------------------------------------
    def export_by_batches(self, headers: list[str], batches, dest_dir: str | Path, fmt: str,
                          info: dict | None = None, links=None, stem: str = "Zalo messages",
                          total_rows: int | None = None,
                          progress: Callable[[float], None] | None = None,
                          fallbacks: list[Path] | None = None) -> Path:
        """Xuất khi KHÔNG dựng cả bảng trong RAM: `batches` sinh ra từng lô dòng (đúng thứ tự cột `headers`).

        CSV/HTML ghi nối tiếp; XLSX cũng ghi thẳng ra file nên bộ nhớ chỉ còn một lô.
        """
        if fmt not in FORMATS:
            raise ValueError(f"Định dạng không hỗ trợ: {fmt}")
        written = {"rows": 0}

        def write(target: Path) -> None:
            if fmt == "csv":
                written["rows"] = self._csv_batches(headers, batches, target,
                                                    total_rows, progress)
            elif fmt == "html":
                written["rows"] = self._html_batches(headers, batches, target,
                                                     info or {}, title=stem,
                                                     total_rows=total_rows, progress=progress)
            else:
                written["rows"] = self._xlsx_batches(headers, batches, target,
                                                     info or {}, links,
                                                     total_rows=total_rows, progress=progress)

        out = self._run_write(Path(dest_dir), stem, fmt, write, fallbacks)
        rows = written["rows"]
        if not rows:
            raise ValueError("Chưa có dữ liệu để trích xuất")
        digest = sha256_file(out)
        self.audit.add("export", {"file": str(out), "rows": rows, "sha256": digest})
        self.reporter.log(f"Đã xuất {out.name} (SHA-256: {digest[:16]}...)")
        return out

    def _run_write(self, dest: Path, stem: str, fmt: str, write,
                   fallbacks: list[Path] | None = None) -> Path:
        """Chọn thư mục/tệp ghi được rồi ghi; tự chuyển thư mục khác nếu thư mục bị chặn."""
        folder = self._resolve_dest(dest, fallbacks)
        out = self._pick_output(folder, stem, fmt)
        try:
            write(out)
            return out
        except PermissionError:
            # Tệp bị khóa ngay sau khi kiểm tra: thử một tên đánh số khác cùng thư mục.
            alt = self._pick_output(folder, stem, fmt, skip=out)
            try:
                write(alt)
            except PermissionError as exc2:
                raise self._write_error(alt, exc2) from exc2
            self.reporter.log(
                f"Tệp {out.name} đang được mở hoặc bị khóa; ghi sang {alt.name}.")
            return alt

    def _resolve_dest(self, dest: Path, fallbacks: list[Path] | None = None) -> Path:
        """Thư mục ghi được: nếu thư mục đích bị chặn quyền thì dùng thư mục dự phòng."""
        if self._folder_writable(dest):
            self._ensure_free_space(dest)
            return dest
        candidates = [*(fallbacks or []), *self._fallback_dirs(dest)]
        seen: set[Path] = set()
        for candidate in candidates:
            if candidate in seen:
                continue
            seen.add(candidate)
            if self._folder_writable(candidate):
                self._ensure_free_space(candidate)
                self.reporter.log(
                    f"Không ghi được vào thư mục {dest} (bị chặn quyền hoặc không cho phép ghi). "
                    f"Đã chuyển sang thư mục {candidate}.")
                return candidate
        raise PermissionError(
            f"Không ghi được vào thư mục {dest} và không có thư mục thay thế nào ghi được. "
            "Hãy chọn thư mục khác trong hộp thoại Xuất dữ liệu.")

    @staticmethod
    def _ensure_free_space(folder: Path, minimum_mb: int = 200) -> None:
        """Kiểm tra dung lượng trống của ổ chứa thư mục đích; báo lỗi rõ ràng nếu gần đầy."""
        try:
            free = shutil.disk_usage(folder).free
        except OSError:
            return
        if free < minimum_mb * 1024 * 1024:
            raise RuntimeError(
                f"Không đủ dung lượng trống trong {folder}: còn {free // (1024 * 1024)} MB, "
                f"cần ít nhất {minimum_mb} MB.")

    @staticmethod
    def _fallback_dirs(dest: Path) -> list[Path]:
        """Thư mục dự phòng khi thư mục đích không cho ghi (Desktop bị chặn, ổ chỉ đọc…)."""
        home = Path.home()
        candidates: list[Path] = []
        for base in (home / "Documents" / "ZaloAnalyzer",
                     Path(os.environ.get("LOCALAPPDATA") or home) / "ZaloAnalyzer" / "exports",
                     Path(tempfile.gettempdir()) / "ZaloAnalyzer" / "exports"):
            if base not in candidates and base != dest:
                candidates.append(base)
        return candidates

    @staticmethod
    def _folder_writable(folder: Path) -> bool:
        """Thử ghi rồi xóa một tệp tạm trong thư mục để biết có ghi được không.

        Không dùng tempfile.mkstemp: trên Windows, khi thư mục bị chặn quyền (Desktop/Documents bị
        phần mềm bảo vệ chặn), mkstemp thử lại hàng trăm tên và treo rất lâu. Mở thẳng một tệp thì
        PermissionError trả về ngay.
        """
        try:
            folder.mkdir(parents=True, exist_ok=True)
        except OSError:
            return False
        probe = folder / f".za_write_{os.getpid()}_{time.time_ns()}"
        try:
            with open(probe, "wb") as fh:
                fh.write(b"ok")
            return True
        except OSError:
            return False
        finally:
            with contextlib.suppress(OSError):
                probe.unlink()

    def _pick_output(self, dest: Path, stem: str, fmt: str,
                     skip: Path | None = None) -> Path:
        """Chọn tệp đích ghi được: nếu tệp cũ đang mở (Excel khóa) thì dùng tên mới."""
        candidates = [dest / f"{stem}.{fmt}"]
        candidates += [dest / f"{stem} ({n}).{fmt}" for n in range(2, 100)]
        for out in candidates:
            if out == skip:
                continue
            if not out.exists() or self._writable(out):
                if out.name != f"{stem}.{fmt}":
                    self.reporter.log(
                        f"Tệp {stem}.{fmt} đang được mở hoặc bị khóa; ghi sang {out.name}.")
                return out
        raise PermissionError(f"Không ghi được tệp {dest / (stem + '.' + fmt)}: "
                              "tệp đang được mở hoặc bị khóa. "
                              "Hãy đóng tệp trong Excel rồi thử lại.")

    @staticmethod
    def _writable(path: Path) -> bool:
        try:
            with open(path, "r+b"):
                return True
        except OSError:
            return False

    @staticmethod
    def _write_error(out: Path, exc: PermissionError) -> PermissionError:
        return PermissionError(
            f"Không ghi được tệp {out}. Tệp có thể đang mở trong Excel (hoặc bị khóa), "
            f"hoặc thư mục không cho phép ghi. Hãy đóng tệp rồi thử lại. ({exc})")

    @staticmethod
    def _excel_safe(value):
        return f'="{value}"' if isinstance(value, str) and _LEADING_ZERO.fullmatch(value) else value

    def _csv_batches(self, headers: list[str], batches, out: Path,
                     total_rows: int | None = None,
                     progress: Callable[[float], None] | None = None) -> int:
        rows = 0
        with open(out, "w", encoding="utf-8-sig", newline="") as fd:
            writer = csv.writer(fd)
            writer.writerow(headers)
            for batch in batches:
                writer.writerows([self._excel_safe(v) for v in row] for row in batch)
                rows += len(batch)
                if progress is not None and total_rows:
                    progress(min(99.0, rows / total_rows * 100.0))
        if progress is not None:
            progress(100.0)
        return rows

    @staticmethod
    def _html_batches(headers: list[str], batches, out: Path, info: dict,
                      title: str = "Zalo messages", total_rows: int | None = None,
                      progress: Callable[[float], None] | None = None) -> int:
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
                if progress is not None and total_rows:
                    progress(min(99.0, rows / total_rows * 100.0))
            fd.write("</tbody></table></body></html>")
        if progress is not None:
            progress(100.0)
        return rows

    def _xlsx_batches(self, headers: list[str], batches, out: Path, info: dict, links,
                      total_rows: int | None = None,
                      progress: Callable[[float], None] | None = None) -> int:
        status = COLUMN_LABELS["status"]
        attachment = COLUMN_LABELS["attachment"]
        return write_xlsx(
            out, headers, (row for batch in batches for row in batch), info=info,
            highlight_idx=headers.index(status) if status in headers else None,
            links=links, link_idx=headers.index(attachment) if attachment in headers else None,
            progress=progress, total_rows=total_rows)

    # -- định dạng -------------------------------------------------------------
    @staticmethod
    def _csv(df: pd.DataFrame, out: Path, info: dict,
             progress: Callable[[float], None] | None = None,
             total_rows: int | None = None) -> None:
        content = COLUMN_LABELS["content"]
        safe = df.copy()
        # Excel bỏ số 0 đầu của chuỗi toàn chữ số (vd. số điện thoại): bọc dạng ="..." chỉ cho các ô đó
        mask = safe[content].str.fullmatch(r"0\d+")
        safe.loc[mask, content] = safe.loc[mask, content].map('="{}"'.format)
        chunk = 5000
        total = len(safe)
        with open(out, "w", encoding="utf-8-sig", newline="") as fd:
            for start in range(0, total, chunk):
                safe.iloc[start:start + chunk].to_csv(fd, header=start == 0, na_rep="")
                if progress is not None and total_rows:
                    progress(min(99.0, min(start + chunk, total) / total_rows * 100.0))
        if progress is not None:
            progress(100.0)

    @staticmethod
    def _html(df: pd.DataFrame, out: Path, info: dict,
              progress: Callable[[float], None] | None = None,
              total_rows: int | None = None) -> None:
        headers = [str(df.index.name or "")] + [str(c) for c in df.columns]
        chunk = 2000

        def batches():
            for start in range(0, len(df), chunk):
                part = df.iloc[start:start + chunk]
                yield [[index] + ["" if pd.isna(v) else v for v in values]
                       for index, values in zip(part.index,
                                                part.itertuples(index=False, name=None),
                                                strict=False)]

        ExportService._html_batches(headers, batches(), out, info, title="Zalo messages",
                                    total_rows=total_rows if total_rows is not None else len(df),
                                    progress=progress)

    @staticmethod
    def _xlsx(df: pd.DataFrame, out: Path, info: dict, links: list[str | None] | None = None,
              progress: Callable[[float], None] | None = None) -> None:
        headers = [str(df.index.name or "")] + [str(c) for c in df.columns]
        rows = ([index] + ["" if pd.isna(v) else v for v in values]
                for index, values in zip(df.index, df.itertuples(index=False, name=None), strict=False))
        status = COLUMN_LABELS["status"]
        attachment = COLUMN_LABELS["attachment"]
        write_xlsx(out, headers, rows, info=info,
                   highlight_idx=headers.index(status) if status in headers else None,
                   links=links, link_idx=headers.index(attachment) if attachment in headers else None,
                   progress=progress, total_rows=len(df))

    # -- tệp đính kèm -------------------------------------------------------
    def copy_attachments(self, sources: list[AttachmentSource], dest_dir: str | Path,
                         files: list[str] | None = None,
                         archive_password: str = "",
                         refs: list[tuple[int, str]] | None = None,
                         progress: Callable[[float], None] | None = None) -> int:
        """Sao chép tệp đính kèm vào `dest_dir/Attachments`. -> số tệp đã sao chép.

        `files`: đường dẫn tuyệt đối của ĐÚNG tệp đính kèm từng tin nhắn đã trỏ tới (thứ tự tùy ý). Khi có,
        chỉ những tệp này được sao chép và giữ đường dẫn tương đối trong nguồn, khớp với cột "File đính kèm"
        và liên kết trong báo cáo. `refs`: cặp (chỉ số nguồn, đường dẫn tương đối) lấy từ case DB — dùng khi
        ảnh nguồn đã bị xóa/không còn đường dẫn tuyệt đối. Khi không có cả hai (hồ sơ rất cũ), sao chép cả
        thư mục nguồn.
        """
        dest_root = Path(dest_dir) / "Attachments"
        labels = {src.label: src for src in sources}
        exact = [Path(f) for f in (files or []) if f]
        if exact:
            return self._copy_exact(labels, exact, dest_root, archive_password, progress)
        if refs:
            return self._copy_refs(sources, refs, dest_root, archive_password, progress)
        total_sources = max(1, len(sources))
        total = 0
        for i, src in enumerate(sources):
            target = dest_root / src.label
            local = self._sub_reporter(i, total_sources, progress)
            if src.path is not None:
                self.reporter.log(f"Đang sao chép {src.path} -> {target}")
                shutil.copytree(src.path, target, dirs_exist_ok=True)
                origin = str(src.path)
            else:  # lấy trực tiếp từ file ảnh nén, lúc này mới giải nén phần đính kèm
                if src.archive is None or not src.archive_prefix:
                    # metadata hồ sơ hỏng: nói rõ tệp nào thay vì lỗi thuộc tính khó hiểu
                    raise ValueError(f"Tệp đính kèm «{src.label}» thiếu thông tin ảnh nén")
                self.reporter.log(f"Đang trích xuất {src.archive_prefix} từ {src.archive.name} -> {target}")
                ArchiveReader(src.archive).extract_prefix(src.archive_prefix, target, local)
                origin = f"{src.archive}!{src.archive_prefix}"
            total += sum(1 for p in target.rglob("*") if p.is_file())
            self.audit.add("copy_attachments", {"from": origin, "to": str(target)})
            if progress is not None:
                progress((i + 1) / total_sources * 100.0)
        return total

    def _sub_reporter(self, index: int, count: int,
                      progress: Callable[[float], None] | None) -> Reporter:
        """Reporter con: tiến độ 0..100 của một nguồn được ánh xạ vào lát [index, index+1)/count."""
        if progress is None:
            return self.reporter

        def mapped(pct: float) -> None:
            try:
                value = max(0.0, min(100.0, float(pct)))
            except (TypeError, ValueError):
                return
            progress(min(100.0, (index + value / 100.0) / count * 100.0))

        return Reporter(log=self.reporter.log, status=self.reporter.status, progress=mapped)

    def _copy_refs(self, sources: list[AttachmentSource], refs: list[tuple[int, str]],
                   dest_root: Path, archive_password: str,
                   progress: Callable[[float], None] | None = None) -> int:
        """Sao chép đúng các tệp mà tin nhắn trỏ tới (`attachment_ref`), không giải nén cả thư mục.

        Mỗi ảnh nén chỉ được quét MỘT lượt cho mọi tệp cần lấy. Trước đây hồ sơ Android trích cả
        Pictures/Zalo, Movies/Zalo… (hàng chục GB) và quét lại ảnh cho từng thư mục nên lần xuất
        gần như không bao giờ xong.
        """
        todo: dict[int, dict[str, str]] = {}
        for idx, rel in refs:
            if not (0 <= idx < len(sources)):
                continue
            clean = str(rel or "").replace("\\", "/").lstrip("/")
            if not clean or ".." in clean.split("/"):
                continue
            todo.setdefault(idx, {})[clean] = clean
        total = sum(len(items) for items in todo.values())
        copied = 0
        done = 0
        missing: list[str] = []
        lock = threading.Lock()

        def advance(n: int = 1) -> None:
            nonlocal done
            with lock:
                done += n
                current = min(done, total)
                if progress is not None and total:
                    progress(min(100.0, current / total * 100.0))
                if total and (current >= total or current % max(1, total // 20) == 0):
                    self.reporter.status(f"Đang sao chép tệp đính kèm… {current}/{total}")

        def process_source(idx: int, items: dict[str, str]) -> tuple[int, list[str]]:
            src = sources[idx]
            target_dir = dest_root / src.label
            local_copied = 0
            local_missing: list[str] = []
            if src.path is not None:
                for rel in items:
                    source = src.path / rel
                    if source.is_file():
                        dest = target_dir / rel
                        dest.parent.mkdir(parents=True, exist_ok=True)
                        shutil.copyfile(source, dest)
                        local_copied += 1
                    else:
                        local_missing.append(rel)
                    advance()
                return local_copied, local_missing
            if src.archive is None or not src.archive_prefix:
                advance(len(items))
                local_missing.extend(items)
                return 0, local_missing
            prefix = src.archive_prefix.strip("/")
            wanted = {f"{prefix}/{rel}" if prefix else rel: target_dir / rel for rel in items}
            reader = ArchiveReader(src.archive, password=archive_password)
            found, miss = reader.extract_members(wanted, on_file=lambda _name, _dest: advance())
            local_copied += found
            if found < len(items):
                advance(len(items) - found)
            for m in miss:
                local_missing.append(m)
            return local_copied, local_missing

        # Sao chép song song theo từng nguồn (mỗi ảnh nén một luồng riêng).
        with ThreadPoolExecutor(max_workers=min(4, max(1, len(todo)))) as pool:
            futures = [pool.submit(process_source, idx, items) for idx, items in todo.items()]
            for fut in futures:
                c, m = fut.result()
                copied += c
                missing.extend(m)
        if total:
            self.reporter.log(f"Đã sao chép {copied}/{total} tệp đính kèm -> {dest_root}")
            if missing:
                preview = ", ".join(missing[:10])
                self.reporter.log(f"Thiếu {len(missing)} tệp đính kèm: {preview}"
                                  + ("…" if len(missing) > 10 else ""))
                self.reporter.log("Gợi ý: kiểm tra ảnh nguồn, đường dẫn tệp đính kèm hoặc trích xuất lại từ ảnh nén.")
            self.audit.add("copy_attachments", {"files": copied, "missing": len(missing),
                                            "to": str(dest_root)})
        return copied

    def _copy_exact(self, labels: dict[str, AttachmentSource], files: list[Path],
                    dest_root: Path, archive_password: str,
                    progress: Callable[[float], None] | None = None) -> int:
        """Sao chép đúng các tệp đã đối chiếu được, giữ cấu trúc thư mục nguồn dưới Attachments/<nhãn>/."""
        todo: dict[str, tuple[str, AttachmentSource]] = {}      # tệp đích -> (đường dẫn trong nguồn, nguồn)
        for file in files:
            for label in sorted(labels, key=len, reverse=True):   # nhãn dài nhất trước: thư mục lồng nhau
                src = labels[label]
                base = src.path
                if base is None:
                    continue
                try:
                    rel = file.resolve().relative_to(Path(base).resolve()).as_posix()
                except (OSError, ValueError):
                    continue
                todo[str(dest_root / label / rel)] = (rel, src)
                break
        if not todo:
            return 0
        reader: ArchiveReader | None = None
        copied = 0
        for target, (rel, src) in todo.items():
            dest = Path(target)
            dest.parent.mkdir(parents=True, exist_ok=True)
            if src.path is not None:
                shutil.copyfile(src.path / rel, dest)
                copied += 1
            elif src.archive is not None:
                reader = reader or ArchiveReader(src.archive, password=archive_password)
                if reader.extract_member(rel, dest):
                    copied += 1
            if progress is not None:
                progress(copied / len(todo) * 100.0)
            if copied == len(todo) or copied % max(1, len(todo) // 20) == 0:
                self.reporter.status(f"Đang sao chép tệp đính kèm… {copied}/{len(todo)}")
        self.reporter.log(f"Đã sao chép {copied}/{len(todo)} tệp đính kèm -> {dest_root}")
        self.audit.add("copy_attachments", {"files": copied, "to": str(dest_root)})
        return copied
