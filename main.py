"""Điểm vào của ứng dụng: một cửa sổ gốc duy nhất, chuyển Login -> MainView."""
import multiprocessing
import tkinter as tk
from tkinter import ttk

from zalo_analyzer.app.auth import login_required
from zalo_analyzer.app.login_view import LoginView
from zalo_analyzer.app.main_view import MainView
from zalo_analyzer.app.settings import load_settings
from zalo_analyzer.app.theme import load_themes, use_theme
from zalo_analyzer.config.constants import APP_AUTHOR, APP_NAME, APP_VERSION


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
        self._center(470, 420)
        self.resizable(False, False)
        self._swap(LoginView(self, on_success=self._show_main))

    def _show_main(self) -> None:
        self.resizable(True, True)
        self.minsize(1000, 680)
        self._center(1280, 840)
        self._swap(MainView(self))


if __name__ == "__main__":
    multiprocessing.freeze_support()   # bắt buộc khi đóng gói .exe: tiến trình nền được tạo bằng "spawn"
    App().mainloop()
