"""Giao diện (theme): nạp theme Forest (.tcl) một cách bền bỉ, nếu không được thì dùng theme TÍCH HỢP.

Vì sao bản trước "không gọi được .tcl"
--------------------------------------
Theme Forest tự tìm thư mục ảnh (forest-dark/, forest-light/) theo `[file dirname [info script]]`, tức là
chỉ nằm CẠNH file .tcl. Nếu .tcl và thư mục ảnh ở hai nơi khác nhau, hoặc chạy từ thư mục khác, hoặc đã đóng gói .exe,
việc nạp thất bại và lỗi bị nuốt im lặng. Bản này:
  * tìm .tcl và thư mục ảnh ở nhiều vị trí (tham số/biến môi trường/themes/gốc project/thư mục chạy/PyInstaller),
  * tự vá đường dẫn ảnh khi .tcl và ảnh nằm ở hai nơi,
  * ghi lại LÝ DO cụ thể (hiện ở tab Nhật ký và Trợ giúp > Chẩn đoán giao diện),
  * luôn có theme tích hợp (clam + bảng màu riêng, không cần ảnh) làm dự phòng.

Module không import tkinter ở mức module nên phần dò đường dẫn kiểm thử được độc lập.
"""
from __future__ import annotations

import os
import re
import sys
from dataclasses import dataclass, field
from pathlib import Path

from zalo_analyzer.config.constants import PROJECT_ROOT

FONT = "Segoe UI"
THEME_NAMES = ("forest-light", "forest-dark")
_INFO_SCRIPT = re.compile(r"\[file dirname \[info script\]\]")
_REPORT: list[str] = []
_ENGINE = "chưa khởi tạo"


# ===================================================================== bảng màu
def palette(dark: bool) -> dict:
    """Màu dùng chung cho bảng dữ liệu (độc lập với engine theme)."""
    if dark:
        return {"row_a": "#2f2f2f", "row_b": "#383838", "fg": "#eeeeee", "muted": "#9aa0a6",
                "rec_bg": "#4b2b2b", "rec_fg": "#ffd9d9", "attr_bg": "#4a4326", "attr_fg": "#f1e6b0",
                "out_bg": "#2a3850", "out_fg": "#e3eeff"}
    return {"row_a": "#ffffff", "row_b": "#eef2f7", "fg": "#1f2328", "muted": "#6b7280",
            "rec_bg": "#fde8e8", "rec_fg": "#7a1f1f", "attr_bg": "#fff6d6", "attr_fg": "#6b5200",
            "out_bg": "#e6f0fd", "out_fg": "#12315e"}


_BUILTIN = {
    True: dict(bg="#2b2d31", surface="#1f2023", fg="#e6e6e6", muted="#9aa0a6", border="#4a4d55", accent="#3b82f6",
               accent_hover="#2f6fd8", accent_press="#2559b3", btn="#3a3d44", btn_hover="#484c55", btn_press="#2f3238",
               heading="#35383f", scroll="#555963", scroll_hover="#6b7080"),
    False: dict(bg="#f3f4f6", surface="#ffffff", fg="#1f2328", muted="#6b7280", border="#c3c9d3", accent="#2563eb",
                accent_hover="#1d4fd0", accent_press="#1a43b3", btn="#e3e6eb", btn_hover="#d5d9e0", btn_press="#c8ccd4",
                heading="#e6eaf1", scroll="#b6bcc8", scroll_hover="#9aa2b1"),
}


def bar_colors(dark: bool) -> dict:
    """Màu thanh tiến độ tự vẽ (PercentBar) - độc lập với engine theme."""
    c = _BUILTIN[dark]
    return {"trough": c["surface"], "fill": c["accent"], "fg": c["fg"], "border": c["border"], "on_fill": "#ffffff",
            "bg": c["bg"]}


# ===================================================================== dò đường dẫn
def theme_search_dirs(extra=()) -> list[Path]:
    cands: list[Path | None] = [Path(p) for p in extra if p]
    if os.environ.get("ZALO_ANALYZER_THEME_DIR"):
        cands.append(Path(os.environ["ZALO_ANALYZER_THEME_DIR"]))
    cands += [PROJECT_ROOT / "themes", PROJECT_ROOT, Path.cwd()]
    if sys.argv and sys.argv[0]:
        cands.append(Path(sys.argv[0]).resolve().parent)
    if getattr(sys, "_MEIPASS", None):                      # PyInstaller (--onefile) giải nén dữ liệu vào đây
        cands += [Path(sys._MEIPASS) / "themes", Path(sys._MEIPASS)]
    seen, out = set(), []
    for c in cands:
        if c is not None and c.is_dir() and c.resolve() not in seen:
            seen.add(c.resolve())
            out.append(c)
    return out


@dataclass
class ThemeFiles:
    name: str
    script: Path | None = None
    image_dir: Path | None = None
    notes: list[str] = field(default_factory=list)

    @property
    def usable(self) -> bool:
        return self.script is not None and self.image_dir is not None


def find_theme(name: str, dirs: list[Path]) -> ThemeFiles:
    files = ThemeFiles(name)
    for d in dirs:
        if (d / f"{name}.tcl").is_file():
            files.script = d / f"{name}.tcl"
            break
    if files.script is None:
        files.notes.append(f"Không tìm thấy {name}.tcl")
        return files
    for d in [files.script.parent, *dirs]:                  # ưu tiên thư mục ảnh nằm cạnh file .tcl
        cand = d / name
        if cand.is_dir() and any(cand.glob("*.png")):
            files.image_dir = cand
            break
    if files.image_dir is None:
        files.notes.append(f"Có {files.script} nhưng thiếu thư mục ảnh '{name}/' (chứa các file .png) "
                           "ở mọi vị trí tìm kiếm")
    return files


def patched_script(files: ThemeFiles) -> str:
    """Nội dung .tcl với đường dẫn ảnh tuyệt đối (dùng khi .tcl và thư mục ảnh ở hai nơi khác nhau)."""
    assert files.script is not None and files.image_dir is not None
    base = files.image_dir.parent.as_posix()
    if "{" in base or "}" in base:
        raise ValueError("đường dẫn chứa ký tự { hoặc }")
    return _INFO_SCRIPT.sub("{" + base + "}", files.script.read_text(encoding="utf-8"))


# ===================================================================== nạp theme
def load_themes(root, extra_dirs=()) -> list[str]:
    """Nạp Forest nếu có thể. Trả về các dòng báo cáo (cũng lưu để hiển thị trong chẩn đoán)."""
    global _REPORT
    dirs = theme_search_dirs(extra_dirs)
    report = ["Thư mục tìm theme: " + ("; ".join(str(d) for d in dirs) or "(không có)")]
    loaded = set(root.tk.call("ttk::style", "theme", "names"))
    for name in THEME_NAMES:
        if name in loaded:
            report.append(f"{name}: đã nạp trước đó")
            continue
        files = find_theme(name, dirs)
        report += [f"{name}: {n}" for n in files.notes]
        if not files.usable:
            continue
        try:
            if files.image_dir.parent == files.script.parent:
                root.tk.call("source", files.script.as_posix())
            else:
                root.tk.eval(patched_script(files))
        except Exception as exc:  # TclError và lỗi đọc file: ghi lại lý do thay vì nuốt im lặng
            report.append(f"{name}: LỖI nạp {files.script} - {exc}")
        else:
            report.append(f"{name}: đã nạp từ {files.script} (ảnh: {files.image_dir})")
    _REPORT = report
    return report


def theme_report() -> str:
    lines = [f"Engine hiện tại: {_ENGINE}", *_REPORT]
    return "\n".join(lines)


def current_engine() -> str:
    return _ENGINE


# ===================================================================== áp dụng theme
def use_theme(root, style, dark: bool) -> str:
    """Áp dụng theme sáng/tối. Thứ tự ưu tiên: Forest (.tcl) -> BO TRÒN tích hợp -> phẳng (clam).
    Trả về 'forest' | 'rounded' | 'builtin'."""
    global _ENGINE
    name = "forest-dark" if dark else "forest-light"
    if name in style.theme_names():
        style.theme_use(name)
        _ENGINE = f"Forest ({name})"
        engine = "forest"
    else:
        engine = "builtin"
        try:
            from zalo_analyzer.app import rounded_theme   # import muộn: tránh vòng phụ thuộc
            notes = rounded_theme.apply(root, style, dark)
            _REPORT.extend(n for n in notes if n not in _REPORT)
            _configure_classic(root, dark)
            _ENGINE = f"Bo tròn tích hợp ({'tối' if dark else 'sáng'})"
            engine = "rounded"
        except Exception as exc:  # noqa: BLE001 - lỗi ở theme bo tròn: dùng giao diện phẳng thay vì dừng ứng dụng
            _REPORT.append(f"Theme bo tròn không áp dụng được: {exc}")
            _apply_builtin(root, style, dark)
            _ENGINE = f"Phẳng tích hợp ({'tối' if dark else 'sáng'})"
    p = palette(dark)
    # style.configure chỉ có hiệu lực cho theme hiện tại nên phải gọi lại sau mỗi lần đổi theme
    style.configure("Treeview", rowheight=24)
    style.configure("Thumbs.Treeview", rowheight=64)          # đủ chỗ cho ảnh thu nhỏ 56 px
    style.configure("Treeview.Heading", font=(FONT, 10, "bold"))
    style.configure("Title.TLabel", font=(FONT, 17, "bold"))
    style.configure("Muted.TLabel", foreground=p["muted"])
    style.configure("Value.TLabel", font=(FONT, 10, "bold"))
    style.configure("Kpi.TLabel", font=(FONT, 20, "bold"))
    style.configure("Section.TLabel", font=(FONT, 11, "bold"))
    return engine


def _apply_builtin(root, style, dark: bool) -> None:
    style.theme_use("clam")
    configure_colors(style, _BUILTIN[dark])
    style.configure("Card.TFrame", relief="solid", borderwidth=1)      # thẻ có viền khi không dùng ảnh bo tròn
    _configure_classic(root, dark)


def configure_colors(style, c: dict) -> None:
    """Màu cho mọi widget ttk của theme HIỆN TẠI (dùng cả cho theme phẳng và theme bo tròn)."""
    style.configure(".", background=c["bg"], foreground=c["fg"], fieldbackground=c["surface"],
                    bordercolor=c["border"], lightcolor=c["bg"], darkcolor=c["bg"], troughcolor=c["surface"],
                    focuscolor=c["accent"], selectbackground=c["accent"], selectforeground="#ffffff",
                    insertcolor=c["fg"], font=(FONT, 10))
    style.map(".", foreground=[("disabled", c["muted"])])
    style.configure("TButton", padding=(14, 6), background=c["btn"], foreground=c["fg"], bordercolor=c["border"],
                    relief="flat")
    style.map("TButton", background=[("disabled", c["bg"]), ("pressed", c["btn_hover"]), ("active", c["btn_hover"])])
    style.configure("Accent.TButton", background=c["accent"], foreground="#ffffff", bordercolor=c["accent"])
    style.map("Accent.TButton", background=[("disabled", c["btn"]), ("pressed", c["accent_hover"]),
                                            ("active", c["accent_hover"])],
              foreground=[("disabled", c["muted"])])
    style.configure("TEntry", fieldbackground=c["surface"], foreground=c["fg"], bordercolor=c["border"],
                    insertcolor=c["fg"], padding=4)
    style.map("TEntry", bordercolor=[("focus", c["accent"])])
    style.configure("TCombobox", fieldbackground=c["surface"], background=c["btn"], foreground=c["fg"],
                    arrowcolor=c["fg"], bordercolor=c["border"], padding=4)
    style.map("TCombobox", fieldbackground=[("readonly", c["surface"])],
              selectbackground=[("readonly", c["surface"])], selectforeground=[("readonly", c["fg"])],
              bordercolor=[("focus", c["accent"])])
    for widget in ("TCheckbutton", "TRadiobutton"):
        style.configure(widget, background=c["bg"], foreground=c["fg"], indicatorcolor=c["surface"])
        style.map(widget, indicatorcolor=[("selected", c["accent"]), ("pressed", c["accent"])],
                  background=[("active", c["bg"])])
    style.configure("TLabelframe", background=c["bg"], bordercolor=c["border"])
    style.configure("TLabelframe.Label", background=c["bg"], foreground=c["fg"], font=(FONT, 10, "bold"))
    style.configure("TNotebook", background=c["bg"], bordercolor=c["border"], tabmargins=(2, 6, 2, 0))
    style.configure("TNotebook.Tab", background=c["btn"], foreground=c["muted"], padding=(14, 7),
                    bordercolor=c["border"])
    style.map("TNotebook.Tab", background=[("selected", c["surface"])], foreground=[("selected", c["fg"])])
    style.configure("Treeview", background=c["surface"], fieldbackground=c["surface"], foreground=c["fg"],
                    bordercolor=c["border"])
    style.map("Treeview", background=[("selected", c["accent"])], foreground=[("selected", "#ffffff")])
    style.configure("Treeview.Heading", background=c["heading"], foreground=c["fg"], relief="flat",
                    bordercolor=c["border"], padding=(6, 4))
    style.map("Treeview.Heading", background=[("active", c["btn_hover"])])
    style.configure("TScrollbar", background=c["btn"], troughcolor=c["bg"], bordercolor=c["bg"],
                    arrowcolor=c["fg"], relief="flat")
    style.map("TScrollbar", background=[("active", c["btn_hover"])])
    style.configure("TProgressbar", background=c["accent"], troughcolor=c["surface"], bordercolor=c["border"])
    style.configure("TSeparator", background=c["border"])
    style.configure("TPanedwindow", background=c["border"])
    style.configure("Sash", sashthickness=6, gripcount=0, background=c["border"])


def _configure_classic(root, dark: bool) -> None:
    """Widget Tk cổ điển (Text, Menu, danh sách của Combobox) không theo style ttk."""
    c = _BUILTIN[dark]
    for pattern, value in (("*TCombobox*Listbox.background", c["surface"]), ("*TCombobox*Listbox.foreground", c["fg"]),
                           ("*TCombobox*Listbox.selectBackground", c["accent"]),
                           ("*TCombobox*Listbox.selectForeground", "#ffffff"),
                           ("*Text.background", c["surface"]), ("*Text.foreground", c["fg"]),
                           ("*Text.insertBackground", c["fg"]), ("*Text.selectBackground", c["accent"]),
                           ("*Menu.background", c["bg"]), ("*Menu.foreground", c["fg"]),
                           ("*Menu.activeBackground", c["accent"]), ("*Menu.activeForeground", "#ffffff")):
        root.option_add(pattern, value)
    root.configure(background=c["bg"])
    retint_classic_widgets(root, dark)


def retint_classic_widgets(root, dark: bool) -> None:
    """Đổi màu các widget Tk cổ điển ĐÃ tạo sẵn (option_add chỉ tác dụng với widget tạo sau)."""
    c = _BUILTIN[dark]

    def walk(w) -> None:
        cls = w.winfo_class()
        try:
            if cls in ("Text", "Listbox"):
                w.configure(background=c["surface"], foreground=c["fg"], selectbackground=c["accent"],
                            selectforeground="#ffffff")
                if cls == "Text":
                    w.configure(insertbackground=c["fg"])
            elif cls == "Menu":
                w.configure(background=c["bg"], foreground=c["fg"], activebackground=c["accent"],
                            activeforeground="#ffffff")
        except Exception:  # noqa: BLE001 - widget không hỗ trợ tùy chọn: bỏ qua
            pass
        for child in w.winfo_children():
            walk(child)

    walk(root)
    try:
        menu = root.cget("menu")
        if menu:
            walk(root.nametowidget(menu))
    except Exception:  # noqa: BLE001
        pass
