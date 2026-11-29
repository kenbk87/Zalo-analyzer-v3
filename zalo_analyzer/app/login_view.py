"""Màn hình đăng nhập / đăng ký (Frame trong cùng một cửa sổ gốc)."""
from __future__ import annotations

import tkinter as tk
from tkinter import messagebox, ttk
from typing import Callable

from zalo_analyzer.app.auth import AuthError, FirebaseAuth
from zalo_analyzer.config.constants import APP_NAME, APP_VERSION


class LoginView(ttk.Frame):
    def __init__(self, master, on_success: Callable[[], None]):
        super().__init__(master, padding=30)
        self.on_success = on_success
        self._auth: FirebaseAuth | None = None
        self.register_mode = False

        ttk.Label(self, text=f"{APP_NAME} {APP_VERSION}", font=("Segoe UI", 18, "bold")).grid(
            row=0, column=0, columnspan=2, pady=(0, 20))
        self.title_label = ttk.Label(self, text="Đăng nhập", font=("Segoe UI", 13))
        self.title_label.grid(row=1, column=0, columnspan=2, pady=(0, 15))

        ttk.Label(self, text="Email:").grid(row=2, column=0, sticky="e", padx=5, pady=6)
        self.email = ttk.Entry(self, width=34)
        self.email.grid(row=2, column=1, pady=6)

        ttk.Label(self, text="Mật khẩu:").grid(row=3, column=0, sticky="e", padx=5, pady=6)
        self.password = ttk.Entry(self, width=34, show="*")
        self.password.grid(row=3, column=1, pady=6)

        self.confirm_label = ttk.Label(self, text="Nhập lại:")
        self.confirm = ttk.Entry(self, width=34, show="*")

        self.submit = ttk.Button(self, text="Đăng nhập", style="Accent.TButton", command=self._submit)
        self.submit.grid(row=5, column=0, columnspan=2, pady=(20, 8), ipadx=30)

        self.switch = ttk.Button(self, text="Chưa có tài khoản? Đăng ký", command=self._toggle)
        self.switch.grid(row=6, column=0, columnspan=2)

        self.password.bind("<Return>", lambda _e: self._submit())
        self.email.focus_set()

    def _get_auth(self) -> FirebaseAuth | None:
        if self._auth is None:
            try:
                self._auth = FirebaseAuth()
            except AuthError as exc:
                messagebox.showerror("Lỗi", str(exc))
                return None
        return self._auth

    def _toggle(self) -> None:
        self.register_mode = not self.register_mode
        if self.register_mode:
            self.title_label.config(text="Đăng ký")
            self.submit.config(text="Đăng ký")
            self.switch.config(text="Đã có tài khoản? Đăng nhập")
            self.confirm_label.grid(row=4, column=0, sticky="e", padx=5, pady=6)
            self.confirm.grid(row=4, column=1, pady=6)
        else:
            self.title_label.config(text="Đăng nhập")
            self.submit.config(text="Đăng nhập")
            self.switch.config(text="Chưa có tài khoản? Đăng ký")
            self.confirm_label.grid_remove()
            self.confirm.grid_remove()

    def _alive(self) -> bool:
        """Widget còn sống không; winfo_exists() cũng ném TclError khi lệnh Tcl đã bị xoá."""
        try:
            return bool(self.winfo_exists())
        except tk.TclError:
            return False

    def _submit(self) -> None:
        if not self._alive():            # cửa sổ đã đóng (đăng nhập xong / gõ Enter lần hai)
            return
        email, pw = self.email.get().strip(), self.password.get().strip()
        if not email or not pw:
            messagebox.showwarning("Thiếu thông tin", "Hãy nhập đầy đủ email và mật khẩu.")
            return
        if self.register_mode and pw != self.confirm.get().strip():
            messagebox.showwarning("Lỗi", "Mật khẩu nhập lại không khớp.")
            return
        auth = self._get_auth()
        if auth is None:
            return
        self._set_cursor("watch")
        try:
            self.update_idletasks()
        except tk.TclError:          # cửa sổ đã bị đóng trong lúc chờ
            return
        try:
            if self.register_mode:
                auth.register(email, pw)
                messagebox.showinfo("Thành công", "Đăng ký thành công. Hãy đăng nhập.")
                self._toggle()
            else:
                auth.sign_in(email, pw)
                self.on_success()
        except AuthError as exc:
            messagebox.showerror("Lỗi", f"Không thể thực hiện: {exc}")
        finally:
            self._set_cursor("")

    def _set_cursor(self, value: str) -> None:
        """Đổi con trỏ chuột; cửa sổ có thể đã đóng trong lúc chờ mạng (TclError: invalid command name)."""
        if self._alive():
            try:
                self.config(cursor=value)
            except tk.TclError:
                pass
