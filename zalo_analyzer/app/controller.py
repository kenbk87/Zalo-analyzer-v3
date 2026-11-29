"""Controller: điều phối tác vụ nền và cập nhật giao diện.

Nguyên tắc chống treo giao diện
-------------------------------
1. Tác vụ nặng chạy trong TIẾN TRÌNH riêng (core/tasks.py), không dùng thread tranh GIL.
2. Kết quả lớn đi qua file case DB; giao diện chỉ truy vấn từng trang (widgets.ResultTable).
3. Log/tiến độ được GOM lại và vẽ tối đa một lần mỗi chu kỳ; hàng đợi sự kiện chỉ được xử lý trong
   một ngân sách thời gian cố định mỗi chu kỳ nên luồng giao diện không bao giờ bị chiếm lâu.
4. Giao diện luôn thao tác được trong lúc tác vụ chạy; các tác vụ khác loại có thể chạy song song và hủy được.
"""
from __future__ import annotations

import collections
import hashlib
import queue
import shutil
import time
import traceback
from pathlib import Path
from typing import Any, Callable

from zalo_analyzer.app.system import open_attachment_file
from zalo_analyzer.config.constants import REPORT_TEMPLATE
from zalo_analyzer.core.evidence.extractor import EXTRACT_MARKER
from zalo_analyzer.core.evidence.integrity import AuditLog
from zalo_analyzer.core.procmon import UsageMeter, hhmmss
from zalo_analyzer.core.store.case_store import CaseStore
from zalo_analyzer.core.tasks import Task, TaskRunner
from zalo_analyzer.core.thumbnails import THUMB_SIZE

JOBS_MODULE = "zalo_analyzer.core.jobs"
EXPORT_LABELS = {"messages": "tin nhắn", "contacts": "danh bạ", "profile": "hồ sơ liên hệ",
                 "calls": "cuộc gọi", "conversations": "hội thoại", "logs": "nhật ký"}
DEFAULT_CASE_DIR = Path.home() / ".zalo_analyzer" / "cases"
DEFAULT_CACHE_DIR = Path.home() / ".zalo_analyzer" / "cache"
DEFAULT_THUMB_DIR = Path.home() / ".zalo_analyzer" / "thumbs"
PUMP_BUDGET_S = 0.012
MAX_LOG_LINES_PER_TICK = 400
MONITOR_EVERY_S = 1.0        # nhịp cập nhật bảng theo dõi tiến trình (CPU/RAM/giờ đã chạy)


class AppController:
    def __init__(self, view) -> None:
        self.view = view
        self.events: "queue.Queue[Callable[[], None]]" = queue.Queue()
        self.runner = TaskRunner(self.events.put)
        self.audit = AuditLog()
        self.case_path: str | None = None
        self.meta: dict | None = None
        self.tz_hours = 7.0
        self.evidence_sha256 = ""
        self.extracted_dir: Path | None = None
        self._logs: "collections.deque[str]" = collections.deque()
        self._progress: float | None = None
        self._pending_thumbs: list | None = None
        self.meter = UsageMeter()                   # đổi giây CPU luỹ kế thành % CPU giữa hai lần đọc
        self._monitor_at = 0.0
        self._monitor_shown = False
        self.last_analyze_seconds: float | None = None   # thời gian chạy của lần phân tích vừa xong
        self._stage = ""                                 # bước đang chạy (do tiến trình nền báo về)
        self._stage_shown = ""

    # ================================================================ vòng lặp UI
    def pump(self) -> None:
        """Gọi định kỳ từ luồng UI (chu kỳ ~100 ms). Luôn trả về nhanh."""
        if self._logs:
            lines = []
            while self._logs and len(lines) < MAX_LOG_LINES_PER_TICK:
                lines.append(self._logs.popleft())
            self.view.append_logs(lines)
        if self._progress is not None:
            pct, self._progress = self._progress, None
            self.view.set_progress(pct)
        if self._stage != self._stage_shown:
            self._stage_shown = self._stage
            setter = getattr(self.view, "set_stage", None)     # giao diện giả lập trong test không có hàm này
            if setter is not None:
                setter(self._stage)
        now = time.monotonic()
        if now - self._monitor_at >= MONITOR_EVERY_S:
            self._monitor_at = now
            try:
                self._refresh_monitor()
            except Exception as exc:       # số đo là phụ: lỗi ở đây không được làm chết vòng lặp giao diện
                self._logs.append(f"LỖI đọc số đo tiến trình: {type(exc).__name__}: {exc}")
        deadline = time.monotonic() + PUMP_BUDGET_S
        while time.monotonic() < deadline:
            try:
                event = self.events.get_nowait()
            except queue.Empty:
                break
            try:
                event()
            except Exception as exc:  # noqa: BLE001 - một callback lỗi không được làm chết vòng lặp giao diện
                tail = chr(10).join(traceback.format_exc().strip().splitlines()[-6:])
                self.audit.add("ui_error", {"error": f"{type(exc).__name__}: {exc}"})
                self._logs.append(f"LỖI giao diện (chương trình vẫn chạy tiếp):{chr(10)}{tail}")

    # ================================================================ theo dõi tiến trình
    def process_rows(self) -> list[dict]:
        """Mỗi tác vụ đang chạy -> một dòng cho bảng theo dõi: nhãn, PID, giây đã chạy, % CPU, RAM, số luồng."""
        now = time.monotonic()
        rows = []
        for task in self.runner.running():
            usage = self.meter.read(task.pid)
            rows.append({"label": task.label, "pid": task.pid or 0, "seconds": now - task.started,
                         "cpu_pct": usage["cpu_pct"] if usage else None,
                         "ram_mb": usage["rss_mb"] if usage else None,
                         "threads": usage.get("threads") if usage else None})
        return rows

    def _refresh_monitor(self) -> None:
        """Chỉ gọi giao diện khi có gì để vẽ (đang chạy) hoặc vừa hết (cần xóa bảng)."""
        rows = self.process_rows()
        if rows or self._monitor_shown:
            self._monitor_shown = bool(rows)
            self.view.set_process_rows(rows)

    # ================================================================ chạy tác vụ
    def _start(self, kind: str, label: str, func: str, params: dict,
               on_done: Callable[[Any], None], quiet: bool = False) -> Task | None:
        """quiet=True: tác vụ phụ (vd. ảnh thu nhỏ) - không ghi 'Bắt đầu' và lỗi chỉ ghi nhật ký, không hiện hộp thoại."""
        if kind == "analyze" and self.runner.running("analyze"):
            self.view.show_warning("Đang có một tác vụ phân tích chạy. Hãy đợi hoặc bấm Hủy.")
            return None

        def finished(task: Task, status: str, payload: Any) -> None:
            seconds = max(0.0, time.monotonic() - task.started)
            if task.kind == "analyze":
                self.last_analyze_seconds = seconds
            self._monitor_at = 0.0                  # vẽ lại bảng theo dõi ngay ở chu kỳ kế tiếp
            self._monitor_shown = True
            self._stage = ""                        # hết việc: bỏ dòng "bước đang chạy"
            self._refresh_tasks()
            done_in = hhmmss(seconds)
            if status == "done":
                self.view.append_logs([f"Xong sau {done_in}: {task.label}"])
                on_done(payload)
            elif status == "cancelled":
                self.view.append_logs([f"Đã hủy sau {done_in}: {task.label}"])
            else:
                self.audit.add("error", {"task": task.label, "detail": str(payload)[-4000:]})
                # giữ vài dòng cuối của traceback: chỉ dòng cuối thì không biết lỗi xảy ra ở bước nào
                lines = str(payload).strip().splitlines()
                detail = chr(10).join(lines[-8:]) if lines else ""
                self.view.append_logs([f"LỖI ({task.label}): {detail}"])
                if not quiet:
                    self.view.show_error(f"{task.label} không thành công:{chr(10)}{chr(10)}{detail}")

        task = self.runner.start(kind, label, JOBS_MODULE, func, params,
                                 on_log=self._logs.append,
                                 on_progress=lambda p: setattr(self, "_progress", p),
                                 on_finish=finished,
                                 on_status=lambda text: setattr(self, "_stage", text))
        if not quiet:
            self.view.append_logs([f"Bắt đầu: {label}"])
        self._monitor_at = 0.0                  # hiện bảng theo dõi ngay, không đợi nhịp 1 giây
        self._refresh_tasks()
        return task

    def _refresh_tasks(self) -> None:
        tasks = self.runner.running()
        self.view.set_tasks([t.label for t in tasks], {t.kind for t in tasks})

    def cancel_all(self) -> None:
        self.runner.cancel_all()

    def shutdown(self) -> None:
        self.runner.cancel_all()

    # ================================================================ phân tích
    def analyze(self, source: str, out_dir: str, full_extract: bool = False, recover: bool = False) -> None:
        if not source:
            self.view.show_warning("Hãy chọn file ảnh hoặc thư mục ảnh.")
            return
        is_dir = Path(source).is_dir()
        if not is_dir and not out_dir:
            self.view.show_warning("Hãy chọn thư mục làm việc để lưu các file trích xuất.")
            return
        params = {"source": source, "work_dir": out_dir, "case_dir": out_dir or str(DEFAULT_CASE_DIR),
                  "full_extract": bool(full_extract), "recover": bool(recover)}
        self._start("analyze", f"Phân tích {Path(source).name}", "analyze_job", params, self._analyze_done)

    def _analyze_done(self, payload: dict) -> None:
        self.open_case(payload["case_path"])    # qua open_case để lỗi hiện thành hộp thoại, không làm chết UI

    # ================================================================ mở / hiển thị kết quả
    def open_case(self, path: str) -> None:
        try:
            self._open(path)
        except Exception as exc:  # noqa: BLE001 - mọi lỗi mở kết quả phải nhìn thấy được
            tail = chr(10).join(traceback.format_exc().strip().splitlines()[-6:])
            self.audit.add("error", {"task": "open_case", "detail": tail[-4000:]})
            self.view.append_logs([f"LỖI mở kết quả: {tail}"])
            self.view.show_error(f"Không mở được file kết quả:{chr(10)}{chr(10)}{tail}")

    def _open(self, path: str) -> None:
        store = CaseStore(path)
        try:
            meta = store.meta()
        finally:
            store.close()
        self.case_path, self.meta = path, meta
        self.audit = AuditLog.from_entries(meta.get("audit") or [])
        self.evidence_sha256 = meta.get("sha256", "")
        extracted = Path(meta["extracted_dir"]) if meta.get("extracted_dir") else None
        self.extracted_dir = extracted if extracted and (extracted / EXTRACT_MARKER).is_file() else None
        self.view.append_logs([f"Kết quả lưu tại: {path}"])
        self.view.show_result(meta, path)

    def change_timezone(self, hours: float) -> None:
        """Chỉ định dạng lại cách hiển thị; không cần phân tích lại."""
        self.tz_hours = hours
        self.audit.add("timezone", f"{hours:+g}")
        self.view.apply_timezone(hours)

    # ================================================================ xuất / báo cáo
    def export(self, fmt: str, dest: str, with_attachments: bool, delete_after: bool = False,
               dataset: str = "messages", log_text: str = "", profile_uid: str = "") -> None:
        """Xuất đúng dữ liệu của tab đang xem; tab Nhật ký gửi kèm phần chữ đang hiển thị.

        Tab Hồ sơ liên hệ gửi kèm Zalo ID để xuất toàn bộ dòng thời gian của liên hệ đó.
        """
        if not self.case_path:
            self.view.show_warning("Chưa có dữ liệu để trích xuất.")
            return
        if not dest:
            return
        params = {"case_path": self.case_path, "fmt": fmt, "dest": dest, "tz": self.tz_hours,
                  "with_attachments": bool(with_attachments), "audit": list(self.audit.entries),
                  "dataset": dataset, "log_text": log_text, "profile_uid": profile_uid}

        def done(payload: dict) -> None:
            self.audit.entries.extend(payload["audit_new"])
            self.view.last_export_dir = payload["dest"]
            self.view.show_info(f"Đã xuất xong: {payload['file']}")
            if delete_after:   # chỉ xóa SAU khi xuất xong, và có xác nhận
                self.delete_extracted()

        label = EXPORT_LABELS.get(dataset, "dữ liệu")
        self._start("export", f"Xuất {label} ({fmt.upper()})", "export_job", params, done)

    def create_report(self, output: str, template: str | None = None) -> None:
        if not self.case_path:
            self.view.show_warning("Chưa có dữ liệu để tạo báo cáo.")
            return
        params = {"case_path": self.case_path, "template": str(template or REPORT_TEMPLATE),
                  "output": output, "tz": self.tz_hours}

        def done(payload: dict) -> None:
            self.audit.add("report", payload["output"])
            self.view.show_info(f"Đã tạo báo cáo: {payload['output']}")

        self._start("report", "Tạo báo cáo", "report_job", params, done)

    # ================================================================ ảnh thu nhỏ
    def request_thumbs(self, items: list) -> None:
        """Tạo ảnh thu nhỏ cho các dòng đang hiển thị. Một lúc chỉ chạy một tác vụ; yêu cầu mới nhất được giữ lại."""
        if not self.case_path or not self.meta:
            return
        if self.runner.running("thumbs"):
            self._pending_thumbs = items
            return
        params = {"items": items, "sources": self.meta.get("attachments", []),
                  "cache_dir": str(DEFAULT_THUMB_DIR), "size": THUMB_SIZE}
        self._start("thumbs", "Tạo ảnh thu nhỏ", "thumbs_job", params, self._thumbs_done, quiet=True)

    def _thumbs_done(self, _payload: Any) -> None:
        self.view.refresh_thumbs()
        if self._pending_thumbs:
            items, self._pending_thumbs = self._pending_thumbs, None
            self.request_thumbs(items)

    # ================================================================ mở tệp đính kèm
    def open_attachment(self, row_id: int) -> None:
        """Mở tệp đính kèm của một tin nhắn: thư mục thật -> mở thẳng; ảnh nén -> trích xuất đúng tệp đó rồi mở."""
        if not self.case_path:
            return
        store = CaseStore(self.case_path)
        try:
            ref, meta = store.attachment_ref(row_id), store.meta()
        finally:
            store.close()
        if ref is None:
            self.view.show_warning("Tệp đính kèm này không có trong ảnh nên không thể mở.")
            return
        idx, rel = ref
        src = meta["attachments"][idx]
        if src.get("path"):
            self._open_file(Path(src["path"]) / rel)
            return
        member = f"{src['archive_prefix']}/{rel}"
        key = hashlib.sha1(f"{src['archive']}|{member}".encode()).hexdigest()[:12]
        dest = DEFAULT_CACHE_DIR / key / Path(rel).name
        if dest.is_file():
            self._open_file(dest)
            return
        params = {"archive": src["archive"], "member": member, "dest": str(dest)}
        self._start("attachment", f"Mở {Path(rel).name}", "extract_file_job", params,
                    lambda payload: self._open_file(Path(payload["file"])))

    def _open_file(self, path: Path) -> None:
        if not path.is_file():
            self.view.show_warning(f"Không thấy tệp:\n{path}")
            return
        try:
            opened = open_attachment_file(path)
        except OSError as exc:
            self.view.show_error(f"Không mở được tệp:\n{exc}")
            return
        self.audit.add("open_attachment", str(path))
        if not opened:
            self.view.show_warning(f"Tệp loại «{path.suffix or 'không có đuôi'}» không được mở trực tiếp vì có thể chứa mã "
                                   f"thực thi (tệp lấy từ thiết bị không tin cậy). Đã hiển thị thư mục chứa tệp:\n{path}")

    # ================================================================ xóa thư mục làm việc
    def delete_extracted(self) -> None:
        d = self.extracted_dir
        if d is None or not (d / EXTRACT_MARKER).is_file():
            self.view.show_warning("Không có thư mục giải nén do công cụ tạo để xóa.")
            return
        if not self.view.confirm(f"Xóa vĩnh viễn thư mục đã giải nén?\n\n{d}"):
            return
        shutil.rmtree(d, ignore_errors=True)
        self.audit.add("delete_extracted", str(d))
        self.extracted_dir = None
        self.view.append_logs([f"Đã xóa {d}"])
