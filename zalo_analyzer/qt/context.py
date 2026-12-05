"""AppContext: composition root.

- Khởi tạo các use case + adapter + cấu hình mặc định.
- Cung cấp 1 đối tượng duy nhất cho MainWindow.
- Tách khỏi Qt: chỉ chứa logic, không widget.

Đường dẫn dữ liệu mặc định:
- Thư mục làm việc: %LOCALAPPDATA%\\ZaloAnalyzer (đổi bằng ZALO_ANALYZER_DATA)
- Bằng chứng: <data>/evidence.json
- Case DB: <data>/cases/*.zalocase.sqlite

Nếu thư mục mặc định không ghi được (máy bị chặn quyền, profile mạng...),
tự động lùi về ~/.zalo_analyzer rồi thư mục tạm của hệ thống để ứng dụng vẫn
chạy. Repo không phải nơi lưu dữ liệu: chỉ tạo thư mục khi mã nguồn dùng được
và dữ liệu người dùng không ghi được (chạy từ USB, đóng gói portable).
"""
from __future__ import annotations

import os
import sys
import tempfile
from dataclasses import dataclass
from pathlib import Path

from zalo_analyzer.config.constants import DEFAULT_TZ_HOURS, PROJECT_ROOT

from .application.analyze_case import AnalyzeCaseUseCase
from .application.dashboard_stats import DashboardStatsUseCase
from .application.export_data import ExportDataUseCase
from .application.generate_report import GenerateReportUseCase
from .domain.protocols import (CaseRepository, EvidenceRepository,
                               JobRunner, SettingsStore)
from .infrastructure.auth_service import AuthService, SettingsAccountStore
from .infrastructure.case_repository import CaseRepository as CaseRepoImpl
from .infrastructure.evidence_repository import JsonEvidenceRepository
from .infrastructure.job_runner import JobRunner as JobRunnerImpl
from .infrastructure.settings_store import QtSettingsStore


def _default_data_dir() -> Path:
    base = os.environ.get("ZALO_ANALYZER_DATA")
    if base:
        return Path(base)
    local = os.environ.get("LOCALAPPDATA")
    if local:
        return Path(local) / "ZaloAnalyzer"
    return Path.home() / ".zalo_analyzer"


def _is_inside(path: Path, root: Path) -> bool:
    """True nếu `path` nằm trong `root` (so sánh trên đường dẫn tuyệt đối, chưa cần tồn tại)."""
    try:
        path.resolve().relative_to(root.resolve())
        return True
    except (OSError, ValueError):
        return False


def _ensure_writable(folder: Path) -> bool:
    """Tạo thư mục và thử ghi một tệp tạm; trả về False nếu bị chặn."""
    try:
        folder.mkdir(parents=True, exist_ok=True)
        probe = folder / ".write_test"
        probe.write_text("ok", encoding="utf-8")
        probe.unlink()
        return True
    except OSError:
        return False


@dataclass(frozen=True)
class AppPaths:
    data_dir: Path
    evidence_db: Path
    case_dir: Path
    work_dir: Path
    cache_dir: Path


def _paths_for(root: Path) -> AppPaths:
    return AppPaths(
        data_dir=root,
        evidence_db=root / "evidence.json",
        case_dir=root / "cases",
        work_dir=root / "work",
        cache_dir=root / "cache",
    )


class AppContext:
    """Composition root cho UI mới."""

    def __init__(self, paths: AppPaths | None = None,
                 settings: SettingsStore | None = None) -> None:
        self.paths = paths or self._build_paths()
        if not _ensure_writable(self.paths.data_dir):
            for candidate in self._fallback_dirs():
                if _ensure_writable(candidate):
                    self.paths = _paths_for(candidate)
                    break
        for folder in (self.paths.case_dir, self.paths.work_dir,
                       self.paths.cache_dir):
            try:
                folder.mkdir(parents=True, exist_ok=True)
            except OSError:
                # Môi trường chỉ đọc: vẫn cho phép mở case có sẵn để tra cứu.
                pass

        # Settings
        self.settings = settings or QtSettingsStore()
        try:
            self.tz_hours = float(self.settings.get("tz_hours", "") or DEFAULT_TZ_HOURS)
        except (TypeError, ValueError):
            self.tz_hours = float(DEFAULT_TZ_HOURS)
        self.theme = self.settings.get("theme", "light") or "light"
        collapsed = str(self.settings.get("sidebar_collapsed", "")).strip().lower()
        self.sidebar_collapsed = collapsed in ("1", "true", "yes", "on")

        # Đăng nhập: bắt buộc trước khi xuất dữ liệu / tạo báo cáo
        self.auth = AuthService(SettingsAccountStore(self.settings))

        # Adapters
        self.evidence_repo: EvidenceRepository = JsonEvidenceRepository(
            self.paths.evidence_db)
        self.case_repo: CaseRepository = CaseRepoImpl(self.paths.case_dir)
        self.job_runner: JobRunner = JobRunnerImpl()

        # Use cases
        self.use_dashboard = DashboardStatsUseCase(self.case_repo)
        self.use_analyze = AnalyzeCaseUseCase(self.job_runner)
        self.use_export = ExportDataUseCase(self.job_runner)
        self.use_report = GenerateReportUseCase(self.job_runner)

    # ----------------------------------------------------------------- helpers
    @staticmethod
    def _build_paths() -> AppPaths:
        return _paths_for(_default_data_dir())

    @staticmethod
    def _fallback_dirs() -> list[Path]:
        """Nơi lưu dự phòng, theo thứ tự ưu tiên.

        Repo đứng cuối và bị bỏ qua khi đóng gói: người dùng cài ứng dụng vào
        Program Files sẽ không có quyền ghi ở đó, còn bản chạy mã nguồn vẫn
        dùng được như phương án cuối.
        """
        dirs = [Path.home() / ".zalo_analyzer"]
        try:
            # Thư mục tạm có thể bị dọn khi khởi động lại máy: chỉ là nơi cuối.
            temp_dir = Path(tempfile.gettempdir()) / "ZaloAnalyzer"
            # Vài môi trường (bản portable, TEMP trỏ vào ổ chứa project) trả về
            # chính thư mục project: bỏ qua để không sinh thư mục trong project.
            if not _is_inside(temp_dir, PROJECT_ROOT):
                dirs.append(temp_dir)
        except OSError:
            pass
        if not getattr(sys, "frozen", False):
            dirs.append(Path(PROJECT_ROOT) / "data")
        return dirs

    def save_theme(self) -> None:
        self.settings.set("theme", self.theme)

    def save_tz(self) -> None:
        self.settings.set("tz_hours", f"{self.tz_hours:g}")

    def save_sidebar_collapsed(self) -> None:
        self.settings.set("sidebar_collapsed",
                          "1" if self.sidebar_collapsed else "0")

