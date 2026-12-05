"""Use case: phân tích bằng chứng (analyze_job của core cũ).

UI gọi use case này, use case gọi JobRunner.analyze(). Mọi callback log /
progress / status được JobRunner đẩy lên UI qua listener.
"""
from __future__ import annotations

import tempfile
from pathlib import Path

from ..domain.entities import AnalyzeRequest, JobStatus
from ..domain.protocols import JobListener, JobRunner


class AnalyzeCaseUseCase:
    def __init__(self, runner: JobRunner) -> None:
        self._runner = runner

    @staticmethod
    def password_required(source: str | Path) -> tuple[bool, str]:
        """Dò nhanh ảnh sao lưu có mã hóa hay không (không cần mở case)."""
        from zalo_analyzer.core.evidence.itunes_backup import encryption_status
        return encryption_status(source)

    @staticmethod
    def find_password(source: str | Path, kind: str, options, on_progress=None, stop=None,
                      on_gpu=None):
        """Dò mật khẩu ảnh sao lưu bằng danh sách/mẫu ứng viên.

        Chạy trong luồng nền; callback tiến độ chỉ nhận số lần thử và thời gian,
        không nhận mật khẩu. Mật khẩu tìm được chỉ nằm trong đối tượng kết quả trả về.
        Khi hashcat có sẵn, danh sách lớn được thử trên GPU; nếu không, tự quay lại CPU.
        """
        from zalo_analyzer.core.evidence import android_backup, itunes_backup
        from zalo_analyzer.core.evidence.extractor import default_work_root
        from zalo_analyzer.core.evidence.gpu_search import (
            GpuSearchError,
            GpuSnapshot,
            HashcatSearcher,
            detect_gpu_environment,
            min_gpu_candidates,
        )
        from zalo_analyzer.core.evidence.password_search import search_password

        p = Path(source)
        checker = None

        def cpu(note: str = ""):
            if on_gpu is not None:
                on_gpu(GpuSnapshot(backend="CPU", note=note, active=False))
            return search_password(checker.check, options, on_progress, stop)

        try:
            if kind == "Android Backup":
                checker = android_backup.PasswordChecker(p)
            elif kind == "iTunes/Finder":
                checker = itunes_backup.PasswordChecker(p)
            else:
                raise ValueError("Không hỗ trợ dò mật khẩu cho loại ảnh này")

            if getattr(options, "use_gpu", False):
                env = detect_gpu_environment(getattr(options, "hashcat_path", ""))
                target = checker.hashcat_hash() if env.available else None
                if env.available and target is not None:
                    mode, line = target
                    searcher = HashcatSearcher(env.hashcat, mode, line,
                                               env.supports_profile_dir)
                    device = env.device
                    try:
                        result = searcher.search(
                            options, on_progress, stop, on_gpu,
                            device_name=device.name if device else "",
                            memory_total=device.memory_total if device else 0,
                            min_candidates=min_gpu_candidates(
                                mode, getattr(options, "gpu_min_candidates", 10_000)),
                            work_dir=(getattr(options, "work_dir", "")
                                      or str(default_work_root() / "hashcat")))
                    except GpuSearchError:
                        return cpu("GPU gặp lỗi — đang dò lại bằng CPU.")
                    if result is not None:
                        if result.found and not checker.check(result.password):
                            # hashcat chỉ kiểm tra key/checksum; xác minh lại toàn bộ ảnh.
                            return cpu("Kết quả GPU chưa khớp — đang kiểm tra lại bằng CPU.")
                        return result
                    return cpu("Danh sách nhỏ — dùng CPU để tránh thời gian khởi tạo GPU.")
                if not env.available:
                    return cpu(env.error + " — dùng CPU.")
                return cpu("Định dạng này chưa hỗ trợ GPU — dùng CPU.")
            return cpu()
        finally:
            if checker is not None:
                checker.close()

    @staticmethod
    def verify_password(source: str | Path, kind: str, password: str) -> bool:
        """Thử mật khẩu giải mã ảnh sao lưu mà không trích xuất dữ liệu.

        Hàm chạy trong luồng nền của hộp thoại mật khẩu, nên tuyệt đối không
        ghi mật khẩu vào log / audit / case DB.
        """
        from zalo_analyzer.core.evidence import android_backup, itunes_backup
        from zalo_analyzer.core.evidence.archive import ArchiveReader

        p = Path(source)
        if kind == "Android Backup":
            return android_backup.verify_password(p, password)
        if kind == "iTunes/Finder":
            if p.is_dir():
                return itunes_backup.verify_password(p, password)
            reader = ArchiveReader(p)
            with tempfile.TemporaryDirectory(prefix="zalo_pw_probe_") as tmp:
                return itunes_backup.verify_archive_password(reader, tmp, password)
        return True

    def execute(self, req: AnalyzeRequest, listener: JobListener) -> int:
        return self._runner.analyze(req, listener)

    @staticmethod
    def status_text(status: str) -> str:
        try:
            return JobStatus(status).value
        except ValueError:
            return status
