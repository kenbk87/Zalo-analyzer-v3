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

import contextlib
import os
import re
import shutil
import sys
import tempfile
from dataclasses import dataclass
from pathlib import Path

from zalo_analyzer.config.constants import DEFAULT_TZ_HOURS, PROJECT_ROOT

from .application.analyze_case import AnalyzeCaseUseCase
from .application.case_history import CaseHistoryUseCase
from .application.dashboard_stats import DashboardStatsUseCase
from .application.export_case_list import ExportCaseListUseCase
from .application.export_data import ExportDataUseCase
from .application.generate_report import GenerateReportUseCase
from .application.generate_report_pdf import GenerateReportPdfUseCase
from .application.manage_accounts import ManageAccountsUseCase
from .application.package_case import PackageCaseUseCase
from .domain.auth_entities import ADMIN_EMAIL, is_admin_email
from .domain.protocols import CaseRepository, EvidenceRepository, JobRunner, SettingsStore
from .infrastructure.auth_service import AuthService, SettingsAccountStore
from .infrastructure.case_repository import CaseRepository as CaseRepoImpl
from .infrastructure.evidence_repository import JsonEvidenceRepository
from .infrastructure.firebase_directory import FirestoreDirectoryStore
from .infrastructure.job_runner import JobRunner as JobRunnerImpl
from .infrastructure.settings_store import QtSettingsStore
from .infrastructure.user_directory import JsonUserDirectory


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


def _account_key(email: str) -> str:
    """Tên thư mục an toàn cho một tài khoản (rỗng = chưa đăng nhập)."""
    text = (email or "").strip().lower()
    if not text:
        return ""
    safe = re.sub(r"[^a-z0-9._@-]+", "_", text).strip("._-")
    return safe or "_user"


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
        self._base_paths = self.paths
        self._active_account = ""
        for folder in (self.paths.case_dir, self.paths.work_dir,
                       self.paths.cache_dir):
            # Môi trường chỉ đọc: vẫn cho phép mở case có sẵn để tra cứu.
            with contextlib.suppress(OSError):
                folder.mkdir(parents=True, exist_ok=True)
        # Hồ sơ cũ ở thư mục gốc được chuyển ngay vào tài khoản quản trị:
        # chưa đăng nhập thì không thấy dữ liệu cũ nữa.
        self._migrate_legacy_data()

        # Settings
        self.settings = settings or QtSettingsStore()
        try:
            self.tz_hours = float(self.settings.get("tz_hours", "") or DEFAULT_TZ_HOURS)
        except (TypeError, ValueError):
            self.tz_hours = float(DEFAULT_TZ_HOURS)
        self.theme = self.settings.get("theme", "light") or "light"
        collapsed = str(self.settings.get("sidebar_collapsed", "")).strip().lower()
        self.sidebar_collapsed = collapsed in ("1", "true", "yes", "on")

        # Đăng nhập + phân quyền: danh bạ tài khoản lưu cạnh dữ liệu người dùng
        # và đồng bộ lên Firestore để mọi máy dùng chung danh sách/vai trò.
        self.user_directory = JsonUserDirectory(self._base_paths.data_dir / "users.json")
        self.auth = AuthService(SettingsAccountStore(self.settings),
                                directory=self.user_directory)
        # Mỗi lần mở ứng dụng đều phải đăng nhập lại: bỏ phiên còn sót của lần trước.
        self.auth.discard_saved_session()
        self.user_directory.set_remote(FirestoreDirectoryStore(
            token_provider=self._auth_token))
        # Đăng nhập / đăng xuất thì chuyển sang thư mục dữ liệu riêng của tài khoản đó.
        self.auth.changed.connect(self._on_auth_changed)

        # Adapters
        self.evidence_repo: EvidenceRepository = JsonEvidenceRepository(
            self._base_paths.evidence_db)
        self.case_repo: CaseRepository = CaseRepoImpl(
            root_provider=lambda: self.paths.case_dir)
        self.job_runner: JobRunner = JobRunnerImpl()

        # Use cases
        self.use_accounts = ManageAccountsUseCase(self.user_directory, self.auth,
                                                  runner=self.job_runner)
        self.use_dashboard = DashboardStatsUseCase(self.case_repo)
        self.use_analyze = AnalyzeCaseUseCase(self.job_runner)
        self.use_export = ExportDataUseCase(self.job_runner)
        self.use_report = GenerateReportUseCase(self.job_runner)
        # Các tác vụ nặng khác đều chạy nền: kiểm tra toàn vẹn/đóng gói/PDF/danh sách CSV
        self.use_history = CaseHistoryUseCase(self.case_repo, self.job_runner)
        self.use_package = PackageCaseUseCase(self.case_repo, self.job_runner)
        self.use_pdf = GenerateReportPdfUseCase(self.case_repo, runner=self.job_runner)
        self.use_export_list = ExportCaseListUseCase(self.job_runner)

    # ----------------------------------------------------------------- tài khoản
    def _on_auth_changed(self) -> None:
        auth = getattr(self, "auth", None)
        signed = bool(getattr(auth, "signed_in", False))
        email = str(getattr(auth, "email", "") or "") if signed else ""
        self.switch_account(email)

    def switch_account(self, email: str) -> AppPaths:
        """Đổi thư mục dữ liệu theo tài khoản đang đăng nhập (mỗi tài khoản tách riêng)."""
        raw = (email or "").strip().lower()
        key = _account_key(raw)
        if key == self._active_account:
            return self.paths
        self._active_account = key
        base = self._base_paths
        target = base
        if key:
            target = _paths_for(base.data_dir / "accounts" / key)
            for folder in (target.case_dir, target.work_dir, target.cache_dir):
                with contextlib.suppress(OSError):
                    folder.mkdir(parents=True, exist_ok=True)
            if is_admin_email(raw):
                self._adopt_legacy_data(base, target)
        self.paths = target
        clearer = getattr(self.case_repo, "clear_known", None)
        if callable(clearer):
            clearer()
        self.evidence_repo = JsonEvidenceRepository(target.evidence_db)
        return target

    def _migrate_legacy_data(self) -> None:
        """Chuyển hồ sơ/dữ liệu cũ ở thư mục gốc vào thư mục tài khoản quản trị."""
        base = self._base_paths
        admin = _paths_for(base.data_dir / "accounts" / _account_key(ADMIN_EMAIL))
        for folder in (admin.case_dir, admin.work_dir, admin.cache_dir):
            with contextlib.suppress(OSError):
                folder.mkdir(parents=True, exist_ok=True)
        self._adopt_legacy_data(base, admin)

    @staticmethod
    def _adopt_legacy_data(base: AppPaths, target: AppPaths) -> None:
        """Đưa hồ sơ cũ ở thư mục gốc về thư mục quản trị viên (chỉ lần đầu, nếu còn trống)."""
        try:
            old_cases = (list(base.case_dir.glob("*.zalocase.sqlite"))
                         if base.case_dir.is_dir() else [])
            if old_cases and not any(target.case_dir.glob("*.zalocase.sqlite")):
                for path in old_cases:
                    with contextlib.suppress(OSError):
                        shutil.move(str(path), str(target.case_dir / path.name))
            if base.evidence_db.is_file() and not target.evidence_db.exists():
                with contextlib.suppress(OSError):
                    shutil.move(str(base.evidence_db), str(target.evidence_db))
            for name in ("exports", "reports", "packages"):
                old_dir = base.data_dir / name
                new_dir = target.data_dir / name
                if old_dir.is_dir() and not new_dir.exists():
                    with contextlib.suppress(OSError):
                        shutil.move(str(old_dir), str(new_dir))
        except OSError:
            pass

    def case_belongs_to_account(self, case_path: str | Path) -> bool:
        """True chỉ khi đã đăng nhập và hồ sơ nằm trong thư mục của tài khoản hiện tại."""
        auth = getattr(self, "auth", None)
        if not getattr(auth, "signed_in", False):
            return False
        try:
            path = Path(case_path).resolve()
            root = self.paths.case_dir.resolve()
            path.relative_to(root)
        except (OSError, ValueError):
            return False
        return True

    # ----------------------------------------------------------------- helpers
    def _auth_token(self) -> str:
        account = self.auth.current() if getattr(self, "auth", None) is not None else None
        return account.id_token if account is not None else ""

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

