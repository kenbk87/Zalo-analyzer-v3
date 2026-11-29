"""Điểm vào của ứng dụng: một cửa sổ gốc duy nhất, chuyển Login -> MainView."""
import faulthandler
import multiprocessing
import os
import tkinter as tk
from datetime import datetime
from pathlib import Path
from tkinter import ttk

from zalo_analyzer.app.auth import login_required
from zalo_analyzer.app.login_view import MIN_HEIGHT, MIN_WIDTH, LoginView
from zalo_analyzer.app.main_view import MainView
from zalo_analyzer.app.settings import load_settings
from zalo_analyzer.app.theme import load_themes, use_theme
from zalo_analyzer.config.constants import APP_AUTHOR, APP_NAME, APP_VERSION


_CRASH_FH = None


def enable_crash_log() -> None:
    """Cửa sổ biến mất không kèm traceback = tiến trình bị Windows đóng ở mức nhân (access violation, hết RAM).
    faulthandler ghi stack hiện tại vào ~/.zalo_analyzer/crash.log để biết chết ở đâu, ở luồng nào."""
    global _CRASH_FH
    try:
        path = Path.home() / ".zalo_analyzer" / "crash.log"
        path.parent.mkdir(parents=True, exist_ok=True)
        fh = open(path, "a", buffering=1, encoding="utf-8")   # noqa: SIM115 - giữ mở suốt phiên
        fh.write(f"{chr(10)}=== {datetime.now():%Y-%m-%d %H:%M:%S} pid={os.getpid()} ==={chr(10)}")
        faulthandler.enable(fh)
        _CRASH_FH = fh
    except Exception:  # noqa: BLE001 - không được cản ứng dụng khởi động
        pass


class App(tk.Tk):
    def __init__(self) -> None:
        super().__init__()
        self.title(f"{APP_NAME} {APP_VERSION} - Designed by {APP_AUTHOR}")
        self.rowconfigure(0, weight=1)
        self.columnconfigure(0, weight=1)
        self.style = ttk.Style(self)
        load_themes(self, [load_settings().get("theme_dir")])   # lý do nếu không nạp được: Trợ giúp > Chẩn đoán giao diện
        use_theme(self, self.style, dark=True)
        self.current: ttk.Frame | None = None

        if login_required():
            self._show_login()
        else:
            self._show_main()

    def _swap(self, frame: ttk.Frame) -> None:
        if self.current is not None:
            self.current.destroy()
        self.current = frame
        frame.grid(row=0, column=0, sticky="nsew")

    def _center(self, w: int, h: int) -> None:
        x, y = (self.winfo_screenwidth() - w) // 2, (self.winfo_screenheight() - h) // 2
        self.geometry(f"{w}x{h}+{x}+{y}")

    def _show_login(self) -> None:
        self.resizable(False, False)
        view = LoginView(self, on_success=self._show_main)
        self._swap(view)
        self.update_idletasks()
        self._center(max(MIN_WIDTH, view.winfo_reqwidth() + 12), max(MIN_HEIGHT, view.winfo_reqheight() + 12))

    def _show_main(self) -> None:
        self.resizable(True, True)
        self.minsize(1000, 680)
        self._center(1280, 840)
        self._swap(MainView(self))


if __name__ == "__main__":
    multiprocessing.freeze_support()   # bắt buộc khi đóng gói .exe: tiến trình nền được tạo bằng "spawn"
    enable_crash_log()
    App().mainloop()
