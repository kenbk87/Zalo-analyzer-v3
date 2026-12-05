"""Kiểm tra đường dẫn dữ liệu: không tạo thư mục rỗng trong repo khi chạy."""
from __future__ import annotations

import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from zalo_analyzer.config.constants import PROJECT_ROOT
from zalo_analyzer.qt.context import AppContext, _ensure_writable, _paths_for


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
