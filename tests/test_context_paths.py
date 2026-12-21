"""Kiểm tra đường dẫn dữ liệu: không tạo thư mục rỗng trong repo khi chạy."""
from __future__ import annotations

import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from zalo_analyzer.config.constants import PROJECT_ROOT
from zalo_analyzer.qt.context import AppContext, _paths_for
from zalo_analyzer.qt.domain.auth_entities import ADMIN_EMAIL


class _NullSettings:
    def get(self, key: str, default: object = None) -> object:
        return default

    def set(self, key: str, value: object) -> None:
        return None


class DataDirFallbackTests(unittest.TestCase):
    def test_fallback_order_and_repo_last(self) -> None:
        # Thư mục tạm giả định nằm ngoài project (không cần tồn tại: chỉ tính đường dẫn).
        fake_temp = Path.home() / "za_temp"
        with patch("zalo_analyzer.qt.context.tempfile.gettempdir",
                   return_value=str(fake_temp)):
            dirs = [str(p) for p in AppContext._fallback_dirs()]
            self.assertEqual(dirs, [str(Path.home() / ".zalo_analyzer"),
                                    str(fake_temp / "ZaloAnalyzer"),
                                    str(PROJECT_ROOT / "data")])
            with patch("zalo_analyzer.qt.context.sys.frozen", True, create=True):
                frozen = [str(p) for p in AppContext._fallback_dirs()]
        self.assertNotIn(str(PROJECT_ROOT / "data"), frozen)

    def test_temp_dir_inside_project_is_skipped(self) -> None:
        """TEMP trỏ vào project (bản portable, môi trường lạ) không được tạo thư mục ở đó."""
        with patch("zalo_analyzer.qt.context.tempfile.gettempdir",
                   return_value=str(PROJECT_ROOT)):
            dirs = [str(p) for p in AppContext._fallback_dirs()]
        self.assertNotIn(str(PROJECT_ROOT / "ZaloAnalyzer"), dirs)

    def test_writable_dir_is_used_without_fallback(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp) / "za"
            with patch.object(AppContext, "_fallback_dirs",
                              side_effect=AssertionError("khong can du phong")):
                ctx = AppContext(_paths_for(root), settings=_NullSettings())
            self.assertEqual(ctx.paths.data_dir, root)
            for folder in (ctx.paths.case_dir, ctx.paths.work_dir,
                           ctx.paths.cache_dir):
                self.assertTrue(folder.is_dir(), folder)

    def test_each_account_gets_separate_data_folder(self) -> None:
        from zalo_analyzer.qt.domain.entities import Evidence

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp) / "za"
            ctx = AppContext(_paths_for(root), settings=_NullSettings())
            ctx.switch_account("an@example.com")
            an_dir = ctx.paths.case_dir
            self.assertNotEqual(an_dir, root / "cases")
            self.assertTrue(an_dir.is_dir())
            (an_dir / "ho_so_an.zalocase.sqlite").write_bytes(b"x")
            ctx.evidence_repo.add_evidence(Evidence(path=Path("/bang/chung.zip"), kind="archive"))
            ctx.switch_account("binh@example.com")
            self.assertNotEqual(ctx.paths.case_dir, an_dir)
            self.assertFalse((ctx.paths.case_dir / "ho_so_an.zalocase.sqlite").exists())
            self.assertEqual(ctx.evidence_repo.list_evidence(), [])
            # Quay lại tài khoản cũ vẫn còn đúng dữ liệu của mình.
            ctx.switch_account("an@example.com")
            self.assertTrue((ctx.paths.case_dir / "ho_so_an.zalocase.sqlite").exists())
            self.assertEqual(len(ctx.evidence_repo.list_evidence()), 1)

    def test_legacy_root_cases_move_to_admin_at_startup(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp) / "za"
            (root / "cases").mkdir(parents=True)
            (root / "cases" / "cu.zalocase.sqlite").write_bytes(b"x")
            (root / "evidence.json").write_text('{"evidence": []}', encoding="utf-8")
            ctx = AppContext(_paths_for(root), settings=_NullSettings())
            # Chưa đăng nhập: thư mục gốc không còn hồ sơ cũ để thấy.
            self.assertEqual(list((root / "cases").glob("*.zalocase.sqlite")), [])
            self.assertEqual(list(ctx.paths.case_dir.glob("*.zalocase.sqlite")), [])
            admin_root = root / "accounts" / ADMIN_EMAIL
            self.assertTrue((admin_root / "cases" / "cu.zalocase.sqlite").is_file())
            self.assertTrue((admin_root / "evidence.json").is_file())
            ctx.switch_account(ADMIN_EMAIL)
            self.assertTrue((ctx.paths.case_dir / "cu.zalocase.sqlite").is_file())

    def test_case_ownership_follows_signed_in_account(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp) / "za"
            ctx = AppContext(_paths_for(root), settings=_NullSettings())
            ctx.auth = SimpleNamespace(signed_in=True, email="an@example.com")
            ctx.switch_account("an@example.com")
            own = ctx.paths.case_dir / "a.zalocase.sqlite"
            other = root / "accounts" / "binh@example.com" / "cases" / "b.zalocase.sqlite"
            self.assertTrue(ctx.case_belongs_to_account(own))
            self.assertFalse(ctx.case_belongs_to_account(other))
            ctx.auth.signed_in = False
            self.assertFalse(ctx.case_belongs_to_account(own))

    def test_blocked_dir_falls_back_to_first_writable(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            blocked = Path(tmp) / "blocked"
            usable = Path(tmp) / "usable"
            usable.mkdir()
            calls: list[Path] = []

            def writable(folder: Path) -> bool:
                calls.append(folder)
                return folder == usable

            with patch("zalo_analyzer.qt.context._ensure_writable", writable), patch.object(
                    AppContext, "_fallback_dirs", return_value=[blocked, usable]):
                ctx = AppContext(_paths_for(blocked), settings=_NullSettings())
            self.assertEqual(ctx.paths.data_dir, usable)
            self.assertEqual(calls, [blocked, blocked, usable])

    def test_writable_user_dir_does_not_create_repo_folder(self) -> None:
        repo_data = Path(PROJECT_ROOT) / "data"
        existed = repo_data.exists()
        with tempfile.TemporaryDirectory() as tmp:
            AppContext(_paths_for(Path(tmp) / "za"), settings=_NullSettings())
        self.assertEqual(repo_data.exists(), existed)


if __name__ == "__main__":  # pragma: no cover
    unittest.main()
