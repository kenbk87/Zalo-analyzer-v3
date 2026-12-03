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
