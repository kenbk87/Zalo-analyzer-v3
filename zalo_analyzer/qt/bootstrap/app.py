"""Điểm khởi động giao diện PySide6.

Trách nhiệm duy nhất: dựng QApplication, AppContext (composition root), áp
dụng theme và gắn MainWindow. Không chứa logic nghiệp vụ.

Không cài bộ xử lý lỗi toàn cục: mọi exception trong Qt slot đều được in qua
sys.excepthook mặc định và ứng dụng vẫn tiếp tục chạy.
"""
from __future__ import annotations

import logging
import os
import sys
from typing import TYPE_CHECKING

from PySide6.QtWidgets import QApplication

if TYPE_CHECKING:  # chỉ để chú thích kiểu; MainWindow được nhập muộn trong create_app
    from ..presentation.main_window import MainWindow

logger = logging.getLogger(__name__)


def _configure_logging() -> None:
    """Ghi log ra stderr và tệp trong thư mục dữ liệu nếu tạo được."""
    root = logging.getLogger()
    if root.handlers:
        return
    root.setLevel(logging.INFO)
    fmt = logging.Formatter("%(asctime)s %(levelname)s %(name)s: %(message)s")
    stream = logging.StreamHandler(sys.stderr)
    stream.setFormatter(fmt)
    root.addHandler(stream)
    try:
        from ..context import _default_data_dir
        logs = _default_data_dir() / "logs"
        logs.mkdir(parents=True, exist_ok=True)
        handler = logging.FileHandler(logs / "qt_app.log", encoding="utf-8")
        handler.setFormatter(fmt)
        root.addHandler(handler)
    except Exception:  # noqa: BLE001 - thiếu quyền ghi log không được chặn app
        pass


def _set_windows_app_id() -> None:
    """Gom cửa sổ vào một nhóm taskbar và giữ icon khi ghim."""
    if sys.platform != "win32":
        return
    try:
        import ctypes
        ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID(
            "K3n.ZaloAnalyzer.3")
    except Exception:  # noqa: BLE001 - không có API này cũng không chặn app
        pass


def create_app(argv: list[str] | None = None) -> tuple[QApplication, MainWindow]:
    """Tạo ứng dụng và cửa sổ chính (không gọi exec)."""
    from ..context import AppContext
    from ..presentation.main_window import MainWindow
    from ..presentation.theme.icons import app_icon
    from ..presentation.theme.qss import build_qss
    from ..presentation.theme.tokens import set_theme

    _configure_logging()

    app = QApplication.instance() or QApplication(argv or sys.argv)
    app.setApplicationName("Zalo Analyzer")
    app.setOrganizationName("K3n")
    app.setApplicationVersion("3.0.0")
    _set_windows_app_id()
    app.setWindowIcon(app_icon())

    ctx = AppContext()
    theme = set_theme(ctx.theme)
    app.setStyleSheet(build_qss(theme))

    window = MainWindow(ctx)
    return app, window


def run(argv: list[str] | None = None) -> int:
    """Chạy giao diện PySide6 và trả về mã thoát."""
    os.environ.setdefault("QT_AUTO_SCREEN_SCALE_FACTOR", "1")
    app, window = create_app(argv)
    window.show()
    return app.exec()


if __name__ == "__main__":
    raise SystemExit(run())

