"""JobRunner: chạy tác vụ nặng (analyze / export / extract) trên luồng công nhân.

Gọi thẳng các hàm của zalo_analyzer.core.jobs (analyze_job, export_job,
extract_file_job). Chúng độc lập với giao diện (nhận Reporter, trả về dict nhỏ),
nên không cần pickle kết quả lớn: dữ liệu đi qua case DB.

Vì sao dùng luồng (threading.Thread) mà không dùng multiprocessing:
- không phải marshal dữ liệu qua pickle, không cần freeze_support khi đóng gói;
- phần "nặng" là đọc SQLite và parse BinNet — SQLite nhả GIL nên luồng công
  nhân vẫn chạy song song được với luồng giao diện.

Hai luồng giao tiếp qua callback listener(event, payload). UI nhận sự kiện trên
luồng chính qua Qt signal (QueuedConnection) để an toàn.
"""
from __future__ import annotations

import time
import traceback
from collections.abc import Callable
from pathlib import Path
from threading import Lock, Thread
from typing import Any

from ..domain.entities import (
    AnalyzeRequest,
    ExportRequest,
    JobStatus,
    ReportRequest,
)
from ..domain.protocols import JobListener


# ----------------------------------------------------------------- lazy imports
def _core_modules():
    """Import core muộn để tránh Qt lúc khởi tạo domain."""
    from zalo_analyzer.core import jobs
    from zalo_analyzer.core.evidence.integrity import AuditLog
    from zalo_analyzer.core.reporter import Reporter
    return jobs, AuditLog, Reporter


# ----------------------------------------------------------------- runner
class JobRunner:
    """Chạy tác vụ trên QThread độc lập với engine cũ."""

    def __init__(self) -> None:
        self._jobs: dict[int, dict[str, Any]] = {}
        self._cancelled: set[int] = set()
        self._lock = Lock()
        self._next_id = 1

    # -------------------------------------------------------- public API
    def analyze(self, req: AnalyzeRequest, listener: JobListener) -> int:
        return self._start(
            label="Phân tích bằng chứng",
            kind="analyze",
            target=self._run_analyze,
            args=(req,),
            listener=listener,
        )

    def export(self, req: ExportRequest, audit_entries: list[dict],
               listener: JobListener) -> int:
        return self._start(
            label=f"Xuất {req.dataset}",
            kind="export",
            target=self._run_export,
            args=(req, audit_entries),
            listener=listener,
        )

    def report(self, req: ReportRequest, listener: JobListener) -> int:
        return self._start(
            label="Tạo báo cáo",
            kind="report",
            target=self._run_report,
            args=(req,),
            listener=listener,
        )

    def extract_file(self, archive: Path, member: str, dest: Path,
                     listener: JobListener) -> int:
        return self._start(
            label="Trích xuất tệp",
            kind="extract",
            target=self._run_extract_file,
            args=(Path(archive), str(member), Path(dest)),
            listener=listener,
        )

    def extract_prefix(self, archive: Path, prefix: str, dest: Path,
                       listener: JobListener) -> int:
        return self._start(
            label="Trích xuất thư mục",
            kind="extract",
            target=self._run_extract_prefix,
            args=(Path(archive), str(prefix), Path(dest)),
            listener=listener,
        )

    def task(self, label: str, kind: str, func: Callable[[Any], dict],
             listener: JobListener) -> int:
        """Chạy một hàm Python bất kỳ (nhận Reporter) trên luồng công nhân.

        Dùng cho các thao tác nặng không nằm trong core/jobs.py (kiểm tra toàn vẹn,
        đóng gói hồ sơ, xuất PDF/danh sách) để giao diện không bị đứng.
        """
        return self._start(
            label=label,
            kind=kind,
            target=self._run_task,
            args=(func,),
            listener=listener,
        )

    def cancel(self, job_id: int) -> None:
        with self._lock:
            if job_id in self._jobs:
                self._cancelled.add(job_id)

    def active(self) -> list[dict]:
        with self._lock:
            return [
                {"id": jid, "kind": j["kind"], "label": j["label"],
                 "status": j["status"], "started": j["started"]}
                for jid, j in self._jobs.items()
                if j["status"] in (JobStatus.QUEUED.value, JobStatus.RUNNING.value)
            ]

    # -------------------------------------------------------- internals
    def _start(self, *, label: str, kind: str, target: Callable,
               args: tuple, listener: JobListener) -> int:
        with self._lock:
            jid = self._next_id
            self._next_id += 1
            self._jobs[jid] = {
                "id": jid, "kind": kind, "label": label,
                "status": JobStatus.QUEUED.value, "started": time.monotonic(),
                "result": None,
            }

        def wrapped() -> None:
            with self._lock:
                self._jobs[jid]["status"] = JobStatus.RUNNING.value
            try:
                target(listener, jid, *args)
            except BaseException:  # noqa: BLE001 - chặn mọi lỗi
                listener("error", traceback.format_exc())
                with self._lock:
                    self._jobs[jid]["status"] = JobStatus.FAILED.value

        t = Thread(target=wrapped, daemon=True, name=f"job-{kind}-{jid}")
        with self._lock:
            self._jobs[jid]["thread"] = t
        t.start()
        return jid

    def _is_cancelled(self, job_id: int) -> bool:
        with self._lock:
            return job_id in self._cancelled

    def _finalise(self, job_id: int, status: JobStatus, result: Any) -> None:
        with self._lock:
            self._jobs[job_id]["status"] = status.value
            self._jobs[job_id]["result"] = result
            self._cancelled.discard(job_id)

    # -------------------------------------------------------- runners
    def _run_analyze(self, listener: JobListener, job_id: int,
                     req: AnalyzeRequest) -> None:
        jobs, AuditLog, Reporter = _core_modules()
        params = {
            "source": str(req.source),
            "work_dir": str(req.work_dir),
            "case_dir": str(req.case_dir),
            "recover": bool(req.recover),
            "full_extract": bool(req.full_extract),
            "backup_password": req.backup_password,
            "desktop_uin": req.desktop_uin,
            "case_name": req.case_name,
            "case_number": req.case_number,
            "owner": req.owner,
            "device": req.device,
            "officer": req.officer,
            "note": req.note,
            "tags": list(req.tags),
            "priority": req.priority,
            "sample_images": [str(item) for item in req.sample_images],
        }
        result = self._invoke(jobs.analyze_job, params, listener, job_id)
        if result:
            self._finalise(job_id, JobStatus.DONE, result)
            self._emit(listener, "done", result)

    def _run_export(self, listener: JobListener, job_id: int,
                    req: ExportRequest, audit_entries: list[dict]) -> None:
        jobs, AuditLog, Reporter = _core_modules()
        params = {
            "case_path": str(req.case_path),
            "dest": str(req.dest),
            "fmt": req.fmt,
            "dataset": req.dataset,
            "tz": float(req.tz_hours),
            "with_attachments": bool(req.with_attachments),
            "profile_uid": req.profile_uid,
            "log_text": req.log_text,
            "audit": audit_entries,
            "user": req.user,
            "owner_dir": str(req.owner_dir) if req.owner_dir else "",
            # Thư mục xuất dự phòng luôn ghi được: cạnh case DB của tài khoản.
            "fallback_dir": (str(Path(req.owner_dir).parent / "exports")
                             if req.owner_dir else ""),
        }
        result = self._invoke(jobs.export_job, params, listener, job_id)
        if result:
            self._finalise(job_id, JobStatus.DONE, result)
            self._emit(listener, "done", result)

    def _run_report(self, listener: JobListener, job_id: int,
                    req: ReportRequest) -> None:
        from zalo_analyzer.core.services.report_service import ReportService
        from zalo_analyzer.core.store.case_store import CaseStore

        from .report_template import ensure_report_template

        self._emit(listener, "status", "Đang chuẩn bị báo cáo")
        self._emit(listener, "progress", 5)
        if req.owner_dir:
            try:
                Path(req.case_path).resolve().relative_to(Path(req.owner_dir).resolve())
            except (OSError, ValueError):
                listener("error", "Chỉ được tạo báo cáo cho hồ sơ thuộc thư mục "
                                  "của tài khoản đang đăng nhập")
                self._finalise(job_id, JobStatus.FAILED, None)
                return

        try:
            store = CaseStore(req.case_path)
        except Exception as exc:  # noqa: BLE001
            listener("error", f"Không mở được case: {exc}")
            self._finalise(job_id, JobStatus.FAILED, None)
            return
        try:
            meta = store.meta()
        finally:
            store.close()

        self._emit(listener, "progress", 25)
        self._emit(listener, "status", "Đang dựng báo cáo")
        try:
            svc = ReportService(req.template or ensure_report_template())
            ctx = svc.build_context_from_meta(meta, req.tz_hours)
            ctx["nguoi_tao_bao_cao"] = req.user or "(chưa đăng nhập)"
            output = svc.create(ctx, req.output)
        except Exception as exc:  # noqa: BLE001
            listener("error", f"Tạo báo cáo lỗi: {exc}")
            self._finalise(job_id, JobStatus.FAILED, None)
            return
        self._emit(listener, "progress", 100)
        self._emit(listener, "log", f"Đã tạo báo cáo: {output}")
        self._finalise(job_id, JobStatus.DONE, {"path": str(output)})
        self._emit(listener, "done", {"path": str(output)})

    def _run_extract_file(self, listener: JobListener, job_id: int,
                          archive: Path, member: str, dest: Path) -> None:
        jobs, _AuditLog, _Reporter = _core_modules()
        self._emit(listener, "status", "Đang trích xuất tệp")
        params = {"archive": str(archive), "member": member, "dest": str(dest)}
        result = self._invoke(jobs.extract_file_job, params, listener, job_id)
        if result:
            self._finalise(job_id, JobStatus.DONE, result)
            self._emit(listener, "done", result)

    def _run_extract_prefix(self, listener: JobListener, job_id: int,
                            archive: Path, prefix: str, dest: Path) -> None:
        from zalo_analyzer.core.evidence.archive import ArchiveReader

        def call(rp, params: dict) -> dict:
            count = ArchiveReader(params["archive"]).extract_prefix(
                params["prefix"], params["dest"], rp)
            return {"count": count, "dest": params["dest"]}

        self._emit(listener, "status", "Đang trích xuất thư mục")
        params = {"archive": str(archive), "prefix": prefix, "dest": str(dest)}
        result = self._invoke(call, params, listener, job_id)
        if result:
            self._finalise(job_id, JobStatus.DONE, result)
            self._emit(listener, "done", result)

    def _run_task(self, listener: JobListener, job_id: int,
                  func: Callable[[Any], dict]) -> None:
        """Gọi `func(reporter)` trên luồng công nhân; giữ nguyên cách báo lỗi/hủy của _invoke."""
        result = self._invoke(lambda rp, _params: func(rp), {}, listener, job_id)
        if result:
            self._finalise(job_id, JobStatus.DONE, result)
            self._emit(listener, "done", result)

    def _invoke(self, fn, params: dict, listener: JobListener, job_id: int) -> dict:
        """Gọi một hàm job của core, cầu nối callback Reporter -> JobListener."""
        jobs, _AuditLog, Reporter = _core_modules()

        def log(msg: str) -> None:
            if self._is_cancelled(job_id):
                raise _CancelledError
            listener("log", msg)

        def progress(pct: float) -> None:
            listener("progress", pct)

        def status(text: str) -> None:
            listener("status", text)

        try:
            rp = Reporter(log=log, progress=progress, status=status)
            return fn(rp, params) or {}
        except _CancelledError:
            listener("cancelled", "Đã hủy tác vụ")
            self._finalise(job_id, JobStatus.CANCELLED, None)
            return {}
        except BaseException as exc:  # noqa: BLE001
            listener("error", f"{type(exc).__name__}: {exc}\n{traceback.format_exc()}")
            self._finalise(job_id, JobStatus.FAILED, None)
            return {}

    @staticmethod
    def _emit(listener: JobListener, event: str, payload: Any) -> None:
        listener(event, payload)


class _CancelledError(Exception):
    """Báo hiệu người dùng yêu cầu hủy — không phải lỗi thật."""
