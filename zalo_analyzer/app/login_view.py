'''Màn hình đăng nhập / đăng ký (Frame trong cùng một cửa sổ gốc).'''
from __future__ import annotations

import tkinter as tk
from tkinter import messagebox, ttk
from typing import Callable

from zalo_analyzer.app.auth import AuthError, FirebaseAuth
from zalo_analyzer.config.constants import APP_AUTHOR, APP_NAME, APP_VERSION

MIN_WIDTH, MIN_HEIGHT = 470, 400        # cửa sổ nhỏ nhất: vừa khối nhập liệu, không phải kéo rộng


class LoginView(ttk.Frame):
    '''Đăng nhập: MỘT cột duy nhất.

    Trước đây nhãn nằm cột 0 và ô nhập cột 1, còn hai nút thì đặt ipadx/nên rộng khác nhau và lệch nhau.
    Nay nhãn nằm TRÊN ô nhập, mọi ô nhập và mọi nút đều sticky='ew' trong cùng một cột nên thẳng hàng.
    '''

    def __init__(self, master, on_success: Callable[[], None]):
        super().__init__(master, padding=(40, 26))
        self.on_success = on_success
        self._auth: FirebaseAuth | None = None
        self.register_mode = False
        self.columnconfigure(0, weight=1)

        ttk.Label(self, text=APP_NAME, style='Title.TLabel').grid(row=0, column=0, sticky='w')
        ttk.Label(self, text=f'Phiên bản {APP_VERSION} · Phân tích dữ liệu Zalo từ ảnh thiết bị di động',
                  style='Muted.TLabel').grid(row=1, column=0, sticky='w', pady=(4, 0))
        ttk.Separator(self, orient='horizontal').grid(row=2, column=0, sticky='ew', pady=(16, 0))

        form = ttk.Frame(self)
        form.grid(row=3, column=0, sticky='ew', pady=(16, 0))
        form.columnconfigure(0, weight=1)

        self.title_label = ttk.Label(form, text='Đăng nhập để tiếp tục', style='Section.TLabel')
        self.title_label.grid(row=0, column=0, sticky='w', pady=(0, 12))

        ttk.Label(form, text='Email').grid(row=1, column=0, sticky='w')
        self.email = ttk.Entry(form)
        self.email.grid(row=2, column=0, sticky='ew', pady=(4, 10), ipady=5)

        # Ô "Hiện" nằm trên dòng nhãn (bên phải) để ô mật khẩu rộng đúng bằng ô email.
        ttk.Label(form, text='Mật khẩu').grid(row=3, column=0, sticky='w')
        self.show_var = tk.BooleanVar(value=False)
        ttk.Checkbutton(form, text='Hiện mật khẩu', variable=self.show_var,
                        command=self._toggle_password).grid(row=3, column=0, sticky='e')
        self.password = ttk.Entry(form, show='*')
        self.password.grid(row=4, column=0, sticky='ew', pady=(4, 0), ipady=5)

        # Ô nhập lại chỉ hiện ở chế độ đăng ký (hàng 5-6, ngay trên nút chính).
        self.confirm_label = ttk.Label(form, text='Nhập lại mật khẩu')
        self.confirm = ttk.Entry(form, show='*')

        self.submit = ttk.Button(form, text='Đăng nhập', style='Accent.TButton', command=self._submit)
        self.submit.grid(row=7, column=0, sticky='ew', pady=(20, 8), ipady=5)
        self.switch = ttk.Button(form, text='Chưa có tài khoản? Đăng ký', command=self._toggle)
        self.switch.grid(row=8, column=0, sticky='ew')

        ttk.Label(self, text=f'Thiết kế bởi {APP_AUTHOR}', style='Muted.TLabel').grid(
            row=4, column=0, sticky='w', pady=(16, 0))

        for widget in (self.email, self.password, self.confirm):
            widget.bind('<Return>', lambda _e: self._submit())
        self.email.focus_set()

    # ============================================================ chế độ đăng nhập / đăng ký
    def _toggle(self) -> None:
        self.register_mode = not self.register_mode
        if self.register_mode:
            self.title_label.config(text='Tạo tài khoản mới')
            self.submit.config(text='Đăng ký')
            self.switch.config(text='Đã có tài khoản? Đăng nhập')
            self.confirm_label.grid(row=5, column=0, sticky='w', pady=(12, 0))
            self.confirm.grid(row=6, column=0, sticky='ew', pady=(4, 0), ipady=5)
        else:
            self.title_label.config(text='Đăng nhập để tiếp tục')
            self.submit.config(text='Đăng nhập')
            self.switch.config(text='Chưa có tài khoản? Đăng ký')
            self.confirm_label.grid_remove()
            self.confirm.grid_remove()
        self._fit()

    def _toggle_password(self) -> None:
        mask = '' if self.show_var.get() else '*'
        self.password.config(show=mask)
        self.confirm.config(show=mask)

    def _fit(self) -> None:
        '''Cửa sổ vừa nội dung: form đăng ký có thêm ô nhập nên cửa sổ phải cao thêm.'''
        top = self.winfo_toplevel()
        try:
            top.update_idletasks()
            width = max(top.winfo_width(), MIN_WIDTH)
            height = max(self.winfo_reqheight() + 12, MIN_HEIGHT)
            top.geometry(f'{width}x{height}')
        except tk.TclError:              # cửa sổ đã đóng trong lúc chờ
            pass

    # ============================================================ gửi yêu cầu
    def _get_auth(self) -> FirebaseAuth | None:
        if self._auth is None:
            try:
                self._auth = FirebaseAuth()
            except AuthError as exc:
                messagebox.showerror('Lỗi', str(exc))
                return None
        return self._auth

    def _alive(self) -> bool:
        '''Widget còn sống không; winfo_exists() cũng ném TclError khi lệnh Tcl đã bị xoá.'''
        try:
            return bool(self.winfo_exists())
        except tk.TclError:
            return False

    def _submit(self) -> None:
        if not self._alive():            # cửa sổ đã đóng (đăng nhập xong / gõ Enter lần hai)
            return
        email, pw = self.email.get().strip(), self.password.get().strip()
        if not email or not pw:
            messagebox.showwarning('Thiếu thông tin', 'Hãy nhập đầy đủ email và mật khẩu.')
            return
        if self.register_mode and pw != self.confirm.get().strip():
            messagebox.showwarning('Lỗi', 'Mật khẩu nhập lại không khớp.')
            return
        auth = self._get_auth()
        if auth is None:
            return
        self._set_busy(True)
        self._set_cursor('watch')
        try:
            self.update_idletasks()
        except tk.TclError:          # cửa sổ đã bị đóng trong lúc chờ
            return
        try:
            if self.register_mode:
                auth.register(email, pw)
                messagebox.showinfo('Thành công', 'Đăng ký thành công. Hãy đăng nhập.')
                self._set_busy(False)
                self._toggle()
            else:
                auth.sign_in(email, pw)
                self.on_success()
        except AuthError as exc:
            messagebox.showerror('Lỗi', f'Không thể thực hiện: {exc}')
        finally:
            self._set_cursor('')
            self._set_busy(False)

    def _set_busy(self, busy: bool) -> None:
        '''Khóa nút và đổi chữ trong lúc chờ máy chủ để người dùng không bấm hai lần.'''
        if not self._alive():
            return
        try:
            self.submit.config(state='disabled' if busy else 'normal',
                               text='Đang xử lý…' if busy else ('Đăng ký' if self.register_mode else 'Đăng nhập'))
            self.switch.config(state='disabled' if busy else 'normal')
        except tk.TclError:
            pass

    def _set_cursor(self, value: str) -> None:
        '''Đổi con trỏ chuột; cửa sổ có thể đã đóng trong lúc chờ mạng (TclError: invalid command name).'''
        if self._alive():
            try:
                self.config(cursor=value)
            except tk.TclError:
                pass