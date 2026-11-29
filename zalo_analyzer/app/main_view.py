"""Giao diện chính. Chỉ chứa widget; mọi xử lý nghiệp vụ nằm ở controller/core."""
from __future__ import annotations

import numbers
import os
import tkinter as tk
import webbrowser
from pathlib import Path
from tkinter import filedialog as fd
from tkinter import messagebox as ms
from tkinter import scrolledtext, ttk

from zalo_analyzer.app.controller import AppController
from zalo_analyzer.app.settings import load_settings, save_settings
from zalo_analyzer.app.theme import bar_colors, current_engine, load_themes, theme_report, use_theme
from zalo_analyzer.app.widgets import (Card, ConversationSidebar, PercentBar, ProcessPanel, ResultTable,
                                     RowDetailDialog)
from zalo_analyzer.config.constants import APP_AUTHOR, APP_NAME, APP_VERSION, REPORT_TEMPLATE
from zalo_analyzer.core.platforms.common import available_ram_mb
from zalo_analyzer.core.procmon import hhmmss
from zalo_analyzer.core.services.calls import format_duration
from zalo_analyzer.core.services.summary import SUMMARY_COLUMNS
from zalo_analyzer.core.store.case_store import Query
from zalo_analyzer.core.thumbnails import pillow_available
from zalo_analyzer.core.timeutil import TZ_CHOICES, format_ms, parse_day_ms, parse_tz

try:  # tùy chọn: pip install tkinter-tooltip
    from tktooltip import ToolTip
except ImportError:  # pragma: no cover
    ToolTip = None

ARCHIVE_TYPES = [("Ảnh nén", "*.zip *.tar *.gz *.tgz"), ("Tất cả", "*.*")]
OVERVIEW_CHUNK = 400        # số hội thoại chèn mỗi lượt: hàng chục nghìn dòng cũng không chặn giao diện
LOW_RAM_MB = 1200           # dưới mức này thì hỏi lại trước khi phân tích ảnh lớn
CONTACT_COLUMNS = ("Tên", "Zalo ID", "Điện thoại", "Tin nhắn", "Đã gửi", "Tin cuối", "Nguồn")
CONTACT_LIMIT = 5000        # hiển thị tối đa ngần này liên hệ; gõ ô tìm kiếm để lọc tiếp
CONTACT_SEARCH_DELAY = 250 # ms: gõ liên tục thì chỉ truy vấn một lần
CALL_COLUMNS = ("Thời gian", "Hướng", "Liên hệ", "Zalo ID", "Loại", "Thời lượng", "Kết quả", "Nguồn")
CALL_LIMIT = 5000           # hiển thị tối đa ngần này cuộc gọi; gõ ô tìm kiếm để lọc tiếp
CALL_SEARCH_DELAY = 250     # ms
PROFILE_COLUMNS = ("Thời gian", "Loại", "Chiều", "Nội dung", "Chi tiết", "Nguồn")
PROFILE_KINDS = {"Tất cả": "all", "Tin nhắn": "message", "Cuộc gọi": "call", "Tệp đính kèm": "attachment"}
PROFILE_LIMIT = 5000         # số sự kiện mới nhất nạp cho một hồ sơ; xuất hồ sơ vẫn lấy đủ
PROFILE_CHUNK = 300          # chèn dần để hồ sơ lớn không chặn giao diện
EXPORT_SCOPE_LABELS = {"messages": "Tin nhắn", "contacts": "Danh bạ", "profile": "Hồ sơ liên hệ",
                       "calls": "Lịch sử cuộc gọi", "conversations": "Tổng quan", "logs": "Nhật ký"}


class MainView(ttk.Frame):
    def __init__(self, master: tk.Tk):
        super().__init__(master)
        self.master = master
        self.style = ttk.Style(master)
        self.settings = load_settings()
        self.last_export_dir: str | None = self.settings.get("last_export_dir") or None
        self._analyze_widgets: list[ttk.Widget] = []
        self._last_meta: dict | None = None
        self._overview_rows: list = []       # danh sách hội thoại chèn dần (xem _render_overview_step)
        self._overview_pos, self._overview_tz = 0, 7.0
        self._overview_after: str | None = None
        self._contact_after: str | None = None      # hẹn giờ lọc danh bạ (gõ liên tục không truy vấn liên tục)
        self._call_after: str | None = None         # hẹn giờ lọc lịch sử cuộc gọi
        self._tab_kinds: dict[str, str] = {}         # tab nào xuất dữ liệu gì
        self._export_kind = "messages"
        self.profile_uid: str | None = None
        self._profile_after: str | None = None
        self._profile_rows: list[dict] = []
        self._profile_pos = 0
        self._profile_by_iid: dict[str, dict] = {}
        # Style 'Switch' chỉ có trong theme Forest; thiếu theme thì dùng Checkbutton thường
        self._switch = {"style": "Switch"} if "forest-dark" in self.style.theme_names() else {}

        self.columnconfigure(0, weight=1)
        self.rowconfigure(2, weight=1)
        self._build_menu()
        self._build_header()
        self._build_source()
        self._build_tabs()
        self._build_actions()
        self._build_status()

        self.controller = AppController(self)
        self._apply_settings()
        self._bind_keys()
        master.protocol("WM_DELETE_WINDOW", self._on_close)
        self.after(100, self._poll)
        self.append_logs([f"Giao diện: {current_engine()}", *theme_report().splitlines()[1:]])
        if not pillow_available():
            self.append_logs(["Ảnh thu nhỏ: cần cài thư viện Pillow (pip install Pillow) để xem trước ảnh trong bảng"])

    # ================================================================ dựng giao diện
    def _build_menu(self) -> None:
        bar = tk.Menu(self.master)
        file_menu = tk.Menu(bar, tearoff=False)
        file_menu.add_command(label="Mở file ảnh...", accelerator="Ctrl+O", command=self._pick_archive)
        file_menu.add_command(label="Mở thư mục ảnh đã giải nén...", command=self._pick_folder)
        file_menu.add_command(label="Mở kết quả đã lưu (.sqlite)...", command=self._pick_case)
        file_menu.add_separator()
        file_menu.add_command(label="Xuất dữ liệu tab đang xem...", accelerator="Ctrl+E", command=self._on_export)
        file_menu.add_command(label="Tạo báo cáo...", command=self._on_report)
        file_menu.add_separator()
        file_menu.add_command(label="Thoát", command=self._on_close)
        bar.add_cascade(label="Tệp", menu=file_menu)

        view_menu = tk.Menu(bar, tearoff=False)
        self.dark_var = tk.BooleanVar(value=True)
        view_menu.add_checkbutton(label="Giao diện tối", variable=self.dark_var, command=self._on_theme)
        view_menu.add_command(label="Tìm trong kết quả", accelerator="Ctrl+F", command=self._focus_search)
        view_menu.add_separator()
        self.row_height_var = tk.IntVar(value=ResultTable.DEFAULT_ROW_HEIGHT)
        rows_menu = tk.Menu(view_menu, tearoff=False)
        for height in ResultTable.ROW_HEIGHTS:
            rows_menu.add_radiobutton(label=f"{height} điểm", variable=self.row_height_var, value=height,
                                      command=lambda h=height: self.set_row_height(h))
        view_menu.add_cascade(label="Chiều cao dòng bảng", menu=rows_menu)
        bar.add_cascade(label="Xem", menu=view_menu)

        help_menu = tk.Menu(bar, tearoff=False)
        help_menu.add_command(label="Chẩn đoán giao diện (theme)...", command=self._theme_diagnostics)
        help_menu.add_command(label="Chọn thư mục theme (.tcl)...", command=self._pick_theme_dir)
        help_menu.add_separator()
        help_menu.add_command(label="Giới thiệu", command=self._about)
        bar.add_cascade(label="Trợ giúp", menu=help_menu)
        self.master.config(menu=bar)

    def _build_header(self) -> None:
        header = ttk.Frame(self, padding=(12, 10, 12, 4))
        header.grid(row=0, column=0, sticky="ew")
        header.columnconfigure(0, weight=1)
        ttk.Label(header, text=APP_NAME, style="Title.TLabel").grid(row=0, column=0, sticky="w")
        ttk.Label(header, text="Phân tích dữ liệu ứng dụng Zalo từ ảnh thiết bị di động",
                  style="Muted.TLabel").grid(row=1, column=0, sticky="w")
        right = ttk.Frame(header)
        right.grid(row=0, column=1, rowspan=2, sticky="e")
        ttk.Label(right, text="Múi giờ hiển thị:").pack(side="left", padx=(0, 6))
        self.tz_var = tk.StringVar(value="UTC+7")
        tz = ttk.Combobox(right, textvariable=self.tz_var, values=TZ_CHOICES, width=9, state="readonly")
        tz.pack(side="left", padx=(0, 16))
        tz.bind("<<ComboboxSelected>>", self._on_tz_change)
        ttk.Checkbutton(right, text="Giao diện tối", variable=self.dark_var, command=self._on_theme,
                        **self._switch).pack(side="left")

    def _build_source(self) -> None:
        wrap = ttk.Frame(self)
        wrap.grid(row=1, column=0, sticky="ew", padx=12, pady=(6, 2))
        wrap.columnconfigure(1, weight=1)
        self.source_toggle = ttk.Button(wrap, text="▾ Nguồn dữ liệu", command=self._toggle_source)
        self.source_toggle.grid(row=0, column=0, sticky="w")
        self.source_summary = tk.StringVar(value="")
        ttk.Label(wrap, textvariable=self.source_summary, style="Muted.TLabel").grid(row=0, column=1, sticky="w", padx=10)

        card = Card(wrap, "Nguồn dữ liệu")
        card.grid(row=1, column=0, columnspan=2, sticky="ew", pady=(8, 0))
        self.source_box = card
        box = card.body
        self._source_collapsed = False
        box.columnconfigure(1, weight=1)
        self.source_var, self.workdir_var = tk.StringVar(), tk.StringVar()

        ttk.Label(box, text="Ảnh / thư mục:").grid(row=0, column=0, sticky="e", padx=(0, 10))
        ttk.Entry(box, textvariable=self.source_var).grid(row=0, column=1, sticky="ew", pady=4)
        b1 = ttk.Button(box, text="Chọn file ảnh...", command=self._pick_archive)
        b1.grid(row=0, column=2, padx=(12, 0), pady=4, sticky="ew")
        b2 = ttk.Button(box, text="Chọn thư mục...", command=self._pick_folder)
        b2.grid(row=0, column=3, padx=(12, 0), pady=4, sticky="ew")

        ttk.Label(box, text="Thư mục làm việc:").grid(row=1, column=0, sticky="e", padx=(0, 10))
        ttk.Entry(box, textvariable=self.workdir_var).grid(row=1, column=1, sticky="ew", pady=4)
        b3 = ttk.Button(box, text="Chọn...", command=self._pick_workdir)
        b3.grid(row=1, column=2, padx=(12, 0), pady=4, sticky="ew")

        self.full_var = tk.BooleanVar(value=False)
        ttk.Checkbutton(box, text="Giải nén toàn bộ ảnh (chậm, tốn dung lượng)",
                        variable=self.full_var).grid(row=2, column=1, sticky="w", pady=(6, 0))
        self.recover_var = tk.BooleanVar(value=True)
        # Hai ô chọn dài và dòng ghi chú nằm DƯỚI nút "Phân tích" (nút chiếm hàng 1-3 ở cột 3). Trước đây chúng
        # dùng columnspan=3 tính từ cột 1 nên chồng lên đúng ô của nút, làm cột bị phình và các nút lệch nhau.
        ttk.Checkbutton(box, text="Phục hồi tin nhắn đã xóa/đã sửa (phân tích file WAL và vùng trống của DB)",
                        variable=self.recover_var).grid(row=4, column=1, columnspan=3, sticky="w", pady=(8, 0))
        ttk.Label(box, text="File .zip/.tar/.tar.gz: chỉ trích xuất các file cần thiết. "
                            "Thư mục đã giải nén: phân tích trực tiếp.",
                  style="Muted.TLabel").grid(row=5, column=1, columnspan=3, sticky="w")

        self.btn_analyze = ttk.Button(box, text="Phân tích", style="Accent.TButton", command=self._on_analyze)
        self.btn_analyze.grid(row=1, column=3, rowspan=3, padx=(12, 0), pady=4, sticky="nsew")
        self._analyze_widgets += [b1, b2, b3, self.btn_analyze]

    def _toggle_source(self) -> None:
        self._set_source_collapsed(not self._source_collapsed)

    def _set_source_collapsed(self, collapsed: bool, summary: str = "") -> None:
        """Thu gọn khung nguồn sau khi phân tích xong để bảng dữ liệu có nhiều chỗ hơn."""
        self._source_collapsed = collapsed
        if collapsed:
            self.source_box.grid_remove()
            self.source_toggle.config(text="▸ Nguồn dữ liệu")
            self.source_summary.set(summary or self.source_summary.get())
        else:
            self.source_box.grid()
            self.source_toggle.config(text="▾ Nguồn dữ liệu")
            self.source_summary.set("")

    def _build_tabs(self) -> None:
        self.notebook = ttk.Notebook(self)
        self.notebook.grid(row=2, column=0, sticky="nsew", padx=12, pady=6)

        # -- Tin nhắn
        msg_tab = ttk.Frame(self.notebook, padding=8)
        msg_tab.columnconfigure(0, weight=1)
        msg_tab.rowconfigure(0, weight=1)
        split = ttk.PanedWindow(msg_tab, orient="horizontal")
        split.grid(row=0, column=0, sticky="nsew")
        self.sidebar = ConversationSidebar(split, on_select=self._on_sidebar_select)
        split.add(self.sidebar, weight=1)
        self.table = ResultTable(split, on_detail=self._show_detail, on_query_change=self._sync_sidebar,
                                 on_request_thumbs=lambda items: self.controller.request_thumbs(items))
        split.add(self.table, weight=5)
        self.split = split
        self.welcome = ttk.Frame(msg_tab)           # cùng ô lưới với `split`; chỉ HIỆN khi chưa có dữ liệu (không đè lên gì)
        self.welcome.grid(row=0, column=0, sticky="nsew")
        split.grid_remove()
        inner = ttk.Frame(self.welcome)
        inner.place(relx=0.5, rely=0.42, anchor="center")
        ttk.Label(inner, text="Chào mừng đến với Zalo Analyzer", style="Title.TLabel").grid(row=0, column=0, columnspan=3)
        ttk.Label(inner, justify="center", style="Muted.TLabel",
                  text="Chọn file ảnh (.zip / .tar / .tar.gz) hoặc thư mục đã giải nén để bắt đầu phân tích."
                  ).grid(row=1, column=0, columnspan=3, pady=(6, 22))
        for i, (text, cmd, style) in enumerate([("Mở file ảnh…", self._pick_archive, "Accent.TButton"),
                                                ("Chọn thư mục…", self._pick_folder, "TButton"),
                                                ("Mở kết quả đã lưu…", self._pick_case, "TButton")]):
            ttk.Button(inner, text=text, style=style, command=cmd).grid(row=2, column=i, padx=8, ipadx=6)
        self.welcome_status = tk.StringVar(value="")
        ttk.Label(inner, textvariable=self.welcome_status, style="Muted.TLabel").grid(row=3, column=0, columnspan=3, pady=(20, 0))
        self._add_tab(msg_tab, "  Tin nhắn  ", "messages")

        # -- Danh bạ: liên hệ đã ghi xuống case DB khi phân tích (không cần đọc lại ảnh)
        contacts_tab = ttk.Frame(self.notebook, padding=8)
        contacts_tab.columnconfigure(0, weight=1)
        contacts_tab.rowconfigure(1, weight=1)
        bar = ttk.Frame(contacts_tab)
        bar.grid(row=0, column=0, sticky="ew", pady=(0, 6))
        ttk.Label(bar, text="Tìm liên hệ:", style="Muted.TLabel").pack(side="left")
        self.contact_var = tk.StringVar(value="")
        entry = ttk.Entry(bar, textvariable=self.contact_var, width=32)
        entry.pack(side="left", padx=(6, 8))
        entry.bind("<Return>", lambda _e: self._load_contacts())
        self.contact_var.trace_add("write", self._on_contact_search)
        ttk.Button(bar, text="Xóa lọc", width=8, command=lambda: self.contact_var.set("")).pack(side="left")
        self.contact_count_var = tk.StringVar(value="")
        ttk.Label(bar, textvariable=self.contact_count_var, style="Muted.TLabel").pack(side="right")
        tree_wrap = ttk.Frame(contacts_tab)
        tree_wrap.grid(row=1, column=0, sticky="nsew")
        tree_wrap.columnconfigure(0, weight=1)
        tree_wrap.rowconfigure(0, weight=1)
        self.contact_tree = ttk.Treeview(tree_wrap, columns=CONTACT_COLUMNS, show="headings", selectmode="browse")
        for col, width, anchor in zip(CONTACT_COLUMNS, (260, 120, 140, 90, 90, 160, 100),
                                      ("w", "e", "w", "e", "e", "w", "w")):
            self.contact_tree.heading(col, text=col)
            self.contact_tree.column(col, width=width, anchor=anchor, stretch=col == "Tên")
        csb = ttk.Scrollbar(tree_wrap, orient="vertical", command=self.contact_tree.yview)
        self.contact_tree.configure(yscrollcommand=csb.set)
        self.contact_tree.grid(row=0, column=0, sticky="nsew")
        csb.grid(row=0, column=1, sticky="ns")
        self.contact_tree.bind("<Double-1>", self._on_contact_pick)
        self._add_tab(contacts_tab, "  Danh bạ  ", "contacts")
        self._build_profile_tab()

        # -- Lịch sử cuộc gọi: đọc bảng calls (hoặc quét BinNet của case DB cũ)
        calls_tab = ttk.Frame(self.notebook, padding=8)
        calls_tab.columnconfigure(0, weight=1)
        calls_tab.rowconfigure(1, weight=1)
        call_bar = ttk.Frame(calls_tab)
        call_bar.grid(row=0, column=0, sticky="ew", pady=(0, 6))
        ttk.Label(call_bar, text="Tìm cuộc gọi:", style="Muted.TLabel").pack(side="left")
        self.call_var = tk.StringVar(value="")
        call_entry = ttk.Entry(call_bar, textvariable=self.call_var, width=32)
        call_entry.pack(side="left", padx=(6, 8))
        call_entry.bind("<Return>", lambda _e: self._load_calls())
        self.call_var.trace_add("write", self._on_call_search)
        ttk.Button(call_bar, text="Xóa lọc", width=8, command=lambda: self.call_var.set("")).pack(side="left")
        self.call_count_var = tk.StringVar(value="")
        ttk.Label(call_bar, textvariable=self.call_count_var, style="Muted.TLabel").pack(side="right")
        call_wrap = ttk.Frame(calls_tab)
        call_wrap.grid(row=1, column=0, sticky="nsew")
        call_wrap.columnconfigure(0, weight=1)
        call_wrap.rowconfigure(0, weight=1)
        self.call_tree = ttk.Treeview(call_wrap, columns=CALL_COLUMNS, show="headings", selectmode="browse")
        for col, width, anchor in zip(CALL_COLUMNS, (165, 90, 240, 120, 105, 95, 105, 180),
                                      ("w", "w", "w", "e", "w", "e", "w", "w")):
            self.call_tree.heading(col, text=col)
            self.call_tree.column(col, width=width, anchor=anchor, stretch=col == "Liên hệ")
        call_sb = ttk.Scrollbar(call_wrap, orient="vertical", command=self.call_tree.yview)
        self.call_tree.configure(yscrollcommand=call_sb.set)
        self.call_tree.grid(row=0, column=0, sticky="nsew")
        call_sb.grid(row=0, column=1, sticky="ns")
        self.call_tree.bind("<Double-1>", self._on_call_pick)
        self._add_tab(calls_tab, "  Lịch sử cuộc gọi  ", "calls")

        # -- Tổng quan
        ov = ttk.Frame(self.notebook, padding=10)
        ov.columnconfigure(1, weight=1)
        ov.rowconfigure(1, weight=1)
        cards = ttk.Frame(ov)
        cards.grid(row=0, column=0, columnspan=2, sticky="ew", pady=(0, 10))
        self.kpi_vars: dict[str, tk.StringVar] = {}
        for i, caption in enumerate(["Tin nhắn", "Hội thoại", "Liên hệ", "Tin phục hồi", "Có đính kèm"]):
            cards.columnconfigure(i, weight=1, uniform="kpi")
            card = Card(cards, caption, padding=(14, 8))
            card.grid(row=0, column=i, sticky="ew", padx=(0 if i == 0 else 10, 0))
            self.kpi_vars[caption] = tk.StringVar(value="—")
            ttk.Label(card.body, textvariable=self.kpi_vars[caption], style="Kpi.TLabel").pack(anchor="w")
        info_card = Card(ov, "Thông tin phân tích")
        info_card.grid(row=1, column=0, sticky="ns", padx=(0, 10))
        info = info_card.body
        self.info_vars: dict[str, tk.StringVar] = {}
        for r, key in enumerate(["Nền tảng", "ID chủ tài khoản", "Tên chủ tài khoản", "Số hội thoại",
                                 "Số tin nhắn", "Tin nhắn phục hồi", "Số liên hệ", "Từ", "Đến",
                                 "Thời gian phân tích"]):
            ttk.Label(info, text=f"{key}:").grid(row=r, column=0, sticky="w", pady=3)
            self.info_vars[key] = tk.StringVar(value="—")
            ttk.Label(info, textvariable=self.info_vars[key], style="Value.TLabel", wraplength=260).grid(
                row=r, column=1, sticky="w", padx=(10, 0))
        ttk.Label(info, text="SHA-256 file ảnh:").grid(row=len(self.info_vars), column=0, sticky="nw", pady=3)
        self.sha_var = tk.StringVar(value="—")
        sha = ttk.Entry(info, textvariable=self.sha_var, state="readonly", width=34)
        sha.grid(row=len(self.info_vars), column=1, sticky="w", padx=(10, 0))

        conv_card = Card(ov, "Hội thoại (nhấp đúp để lọc trong tab Tin nhắn)")
        conv_card.grid(row=1, column=1, sticky="nsew")
        conv = conv_card.body
        conv.columnconfigure(0, weight=1)
        conv.rowconfigure(0, weight=1)
        self.conv_tree = ttk.Treeview(conv, columns=SUMMARY_COLUMNS, show="headings", selectmode="browse")
        for col, w in zip(SUMMARY_COLUMNS, (120, 240, 100, 150, 150)):
            self.conv_tree.heading(col, text=col)
            self.conv_tree.column(col, width=w, anchor="e" if col == "Số tin nhắn" else "w")
        sb = ttk.Scrollbar(conv, orient="vertical", command=self.conv_tree.yview)
        self.conv_tree.configure(yscrollcommand=sb.set)
        self.conv_tree.grid(row=0, column=0, sticky="nsew")
        sb.grid(row=0, column=1, sticky="ns")
        self.conv_tree.bind("<Double-1>", self._on_conversation_pick)
        self._add_tab(ov, "  Tổng quan  ", "conversations")

        # -- Nhật ký
        log = ttk.Frame(self.notebook, padding=8)
        log.columnconfigure(0, weight=1)
        log.rowconfigure(0, weight=1)
        self.log_box = scrolledtext.ScrolledText(log, state="disabled", wrap="word")
        self.log_box.grid(row=0, column=0, sticky="nsew")
        self._add_tab(log, "  Nhật ký  ", "logs")

    def _build_profile_tab(self) -> None:
        """Hồ sơ 360°: thông tin liên hệ, các con số tổng hợp và dòng thời gian tin nhắn/cuộc gọi."""
        tab = ttk.Frame(self.notebook, padding=8)
        self.profile_tab = tab
        tab.columnconfigure(0, weight=1)
        tab.rowconfigure(3, weight=1)

        head = ttk.Frame(tab)
        head.grid(row=0, column=0, sticky="ew", pady=(0, 6))
        head.columnconfigure(0, weight=1)
        self.profile_title_var = tk.StringVar(value="Hồ sơ liên hệ")
        ttk.Label(head, textvariable=self.profile_title_var, style="Title.TLabel").grid(row=0, column=0, sticky="w")
        self.profile_sub_var = tk.StringVar(value="Chọn một liên hệ ở tab Danh bạ rồi nhấp đúp để xem hồ sơ.")
        ttk.Label(head, textvariable=self.profile_sub_var, style="Muted.TLabel").grid(row=1, column=0, sticky="w")
        actions = ttk.Frame(head)
        actions.grid(row=0, column=1, rowspan=2, sticky="e")
        self.btn_profile_msg = ttk.Button(actions, text="Mở trong Tin nhắn", command=self._profile_open_messages,
                                          state="disabled")
        self.btn_profile_msg.pack(side="left", padx=(0, 8))
        self.btn_profile_export = ttk.Button(actions, text="Xuất hồ sơ", command=self._on_export,
                                             state="disabled")
        self.btn_profile_export.pack(side="left")

        cards = ttk.Frame(tab)
        cards.grid(row=1, column=0, sticky="ew", pady=(0, 6))
        self.profile_stat_vars: dict[str, tk.StringVar] = {}
        for i, caption in enumerate(("Tin nhắn", "Gửi", "Nhận", "Cuộc gọi", "Gọi nhỡ", "Tệp đính kèm")):
            cards.columnconfigure(i, weight=1, uniform="profile")
            card = Card(cards, caption, padding=(10, 6))
            card.grid(row=0, column=i, sticky="ew", padx=(0 if i == 0 else 8, 0))
            var = tk.StringVar(value="—")
            self.profile_stat_vars[caption] = var
            ttk.Label(card.body, textvariable=var, style="Kpi.TLabel").pack(anchor="w")

        filters = ttk.Frame(tab)
        filters.grid(row=2, column=0, sticky="ew", pady=(0, 6))
        ttk.Label(filters, text="Loại:", style="Muted.TLabel").pack(side="left")
        self.profile_kind_var = tk.StringVar(value="Tất cả")
        kind = ttk.Combobox(filters, textvariable=self.profile_kind_var, values=tuple(PROFILE_KINDS),
                            width=13, state="readonly")
        kind.pack(side="left", padx=(4, 12))
        kind.bind("<<ComboboxSelected>>", lambda _e: self._load_profile())
        ttk.Label(filters, text="Từ ngày:", style="Muted.TLabel").pack(side="left")
        self.profile_from_var = tk.StringVar(value="")
        from_entry = ttk.Entry(filters, textvariable=self.profile_from_var, width=11)
        from_entry.pack(side="left", padx=(4, 10))
        ttk.Label(filters, text="Đến ngày:", style="Muted.TLabel").pack(side="left")
        self.profile_to_var = tk.StringVar(value="")
        to_entry = ttk.Entry(filters, textvariable=self.profile_to_var, width=11)
        to_entry.pack(side="left", padx=(4, 4))
        ttk.Label(filters, text="(YYYY-MM-DD)", style="Muted.TLabel").pack(side="left", padx=(0, 10))
        ttk.Button(filters, text="Lọc", width=7, command=self._load_profile).pack(side="left", padx=(0, 6))
        ttk.Button(filters, text="Xóa lọc", width=8, command=self._clear_profile_filter).pack(side="left")
        self.profile_count_var = tk.StringVar(value="")
        ttk.Label(filters, textvariable=self.profile_count_var, style="Muted.TLabel").pack(side="right")
        for entry in (from_entry, to_entry):
            entry.bind("<Return>", lambda _e: self._load_profile())

        tree_wrap = ttk.Frame(tab)
        tree_wrap.grid(row=3, column=0, sticky="nsew")
        tree_wrap.columnconfigure(0, weight=1)
        tree_wrap.rowconfigure(0, weight=1)
        self.profile_tree = ttk.Treeview(tree_wrap, columns=PROFILE_COLUMNS, show="headings", selectmode="browse")
        for col, width, anchor in zip(PROFILE_COLUMNS, (145, 100, 75, 310, 230, 180),
                                      ("w", "w", "w", "w", "w", "w")):
            self.profile_tree.heading(col, text=col)
            self.profile_tree.column(col, width=width, anchor=anchor, stretch=col == "Nội dung")
        psb = ttk.Scrollbar(tree_wrap, orient="vertical", command=self.profile_tree.yview)
        self.profile_tree.configure(yscrollcommand=psb.set)
        self.profile_tree.grid(row=0, column=0, sticky="nsew")
        psb.grid(row=0, column=1, sticky="ns")
        self.profile_tree.bind("<Double-1>", self._on_profile_event_pick)
        self.profile_empty_var = tk.StringVar(value="Hồ sơ sẽ hiện ở đây sau khi bạn chọn một liên hệ.")
        self.profile_empty = ttk.Label(tree_wrap, textvariable=self.profile_empty_var, style="Muted.TLabel")
        self.profile_empty.place(relx=0.5, rely=0.35, anchor="center")
        self._add_tab(tab, "  Hồ sơ liên hệ  ", "profile")
        self.notebook.tab(tab, state="disabled")       # chỉ mở sau khi chọn liên hệ

    def _add_tab(self, widget, text: str, kind: str) -> None:
        """Thêm tab và nhớ tab này xuất loại dữ liệu nào (xem _on_tab_changed)."""
        self.notebook.add(widget, text=text)
        self._tab_kinds[str(widget)] = kind

    def _build_actions(self) -> None:
        card = Card(self, "Xuất dữ liệu tab đang xem", padding=(14, 8))
        card.grid(row=3, column=0, sticky="ew", padx=12, pady=8)
        box = card.body
        self.fmt_var = tk.StringVar(value="xlsx")
        for i, (text, value) in enumerate([("Excel (.xlsx)", "xlsx"), ("HTML", "html"), ("CSV", "csv")]):
            ttk.Radiobutton(box, text=text, variable=self.fmt_var, value=value).grid(row=0, column=i, padx=(0, 16))
        self.attach_var = tk.BooleanVar(value=True)
        self.delete_var = tk.BooleanVar(value=False)
        self.attach_check = ttk.Checkbutton(box, text="Kèm tệp đính kèm", variable=self.attach_var)
        self.attach_check.grid(row=0, column=3, padx=(12, 16))
        ttk.Checkbutton(box, text="Xóa thư mục làm việc sau khi xuất",
                        variable=self.delete_var).grid(row=0, column=4, padx=(0, 16))
        box.columnconfigure(5, weight=1)
        self.btn_export = ttk.Button(box, text="Xuất tab này", style="Accent.TButton", command=self._on_export)
        self.btn_export.grid(row=0, column=6, padx=(0, 12), ipadx=10)
        self.btn_open = ttk.Button(box, text="Mở thư mục xuất", command=self._on_open)
        self.btn_open.grid(row=0, column=7, padx=(0, 12))
        self.btn_report = ttk.Button(box, text="Tạo báo cáo", command=self._on_report)
        self.btn_report.grid(row=0, column=8)
        self.export_scope_var = tk.StringVar(value="")
        ttk.Label(box, textvariable=self.export_scope_var, style="Muted.TLabel").grid(
            row=1, column=0, columnspan=9, sticky="w", pady=(6, 0))
        if ToolTip:
            ToolTip(self.btn_report, "Tạo báo cáo .docx từ template Report.docx")
        self.notebook.bind("<<NotebookTabChanged>>", self._on_tab_changed)
        self._on_tab_changed()

    def _build_status(self) -> None:
        bar = ttk.Frame(self, padding=(12, 2, 12, 8))
        bar.grid(row=4, column=0, sticky="ew")
        bar.columnconfigure(0, weight=1)
        # Bảng theo dõi tiến trình nằm ngay trên dòng trạng thái; tự ẩn khi không có tác vụ nào chạy.
        self.proc_panel = ProcessPanel(bar)
        self.proc_panel.grid(row=0, column=0, columnspan=4, sticky="ew", pady=(0, 6))
        self.proc_panel.grid_remove()
        self.status_var = tk.StringVar(value="Sẵn sàng")
        self._task_labels: list[str] = []
        self._stage_text = ""
        ttk.Label(bar, textvariable=self.status_var).grid(row=1, column=0, sticky="w")
        self.stat_var = tk.StringVar(value="")
        ttk.Label(bar, textvariable=self.stat_var, style="Muted.TLabel").grid(row=1, column=1, sticky="e", padx=(0, 16))
        self.progress = PercentBar(bar, width=280, height=22)
        self.progress.grid(row=1, column=2, sticky="e", padx=(0, 12))
        self.btn_cancel = ttk.Button(bar, text="Hủy tác vụ", command=self._on_cancel, state="disabled")
        self.btn_cancel.grid(row=1, column=3, sticky="e", padx=(4, 0))

    # ================================================================ cài đặt, phím tắt
    def _apply_settings(self) -> None:
        s = self.settings
        self.dark_var.set(bool(s["dark"]))
        use_theme(self.master, self.style, self.dark_var.get())
        self.table.set_dark(self.dark_var.get())
        self.progress.set_colors(bar_colors(self.dark_var.get()))
        self.tz_var.set(s["tz"] if s["tz"] in TZ_CHOICES else "UTC+7")
        self.controller.tz_hours = parse_tz(self.tz_var.get())
        self.fmt_var.set(s["format"])
        self.attach_var.set(bool(s["with_attachments"]))
        self.full_var.set(bool(s["full_extract"]))
        self.recover_var.set(bool(s["recover"]))
        self.table.thumbs_var.set(bool(s["show_thumbs"]))
        self.set_row_height(int(s.get("row_height", ResultTable.DEFAULT_ROW_HEIGHT)))
        self.workdir_var.set(s["last_workdir"])

    def _bind_keys(self) -> None:
        self.master.bind("<Control-o>", lambda _e: self._pick_archive())
        self.master.bind("<Control-e>", lambda _e: self._on_export())
        self.master.bind("<Control-f>", lambda _e: self._focus_search())
        self.table.tree.bind("<Control-MouseWheel>", self._on_row_wheel)   # Ctrl + lăn chuột: chỉnh nhanh

    def _on_close(self) -> None:
        if self.controller.runner.running() and not ms.askyesno(
                "Đang có tác vụ chạy", "Còn tác vụ đang chạy. Thoát sẽ hủy các tác vụ này. Tiếp tục thoát?",
                icon="warning"):
            return
        s = self.settings
        s.update(dark=self.dark_var.get(), tz=self.tz_var.get(), format=self.fmt_var.get(),
                 with_attachments=self.attach_var.get(), full_extract=self.full_var.get(),
                 recover=self.recover_var.get(), show_thumbs=self.table.thumbs_var.get(),
                 row_height=self.table.row_height,
                 last_workdir=self.workdir_var.get(),
                 last_export_dir=self.last_export_dir or "")
        save_settings(s)
        self.controller.shutdown()
        self.table.close()
        self.master.destroy()

    # ================================================================ sự kiện
    def _poll(self) -> None:
        try:
            self.controller.pump()     # log/tiến độ gom lại + sự kiện hoàn tất, có giới hạn thời gian
            self.table.poll()          # kết quả truy vấn bảng
            self.progress.tick()       # thanh trượt khi tác vụ chưa báo tiến độ
        except Exception as exc:       # noqa: BLE001 - lỗi lẻ không được dừng vòng làm mới giao diện
            self.append_logs([f"LỖI giao diện: {type(exc).__name__}: {exc}"])
        finally:
            self.after(100, self._poll)

    def _pick_archive(self) -> None:
        path = fd.askopenfilename(title="Chọn file ảnh", filetypes=ARCHIVE_TYPES,
                                  initialdir=self.settings.get("last_source_dir") or None)
        if path:
            self.source_var.set(path)
            self.settings["last_source_dir"] = str(Path(path).parent)
            if not self.workdir_var.get():
                self.workdir_var.set(str(Path(path).parent))

    def _pick_folder(self) -> None:
        path = fd.askdirectory(title="Chọn thư mục ảnh đã giải nén",
                               initialdir=self.settings.get("last_source_dir") or None)
        if path:
            self.source_var.set(path)

    def _pick_case(self) -> None:
        path = fd.askopenfilename(title="Mở kết quả đã lưu", filetypes=[("Kết quả Zalo Analyzer", "*.sqlite"),
                                                                       ("Tất cả", "*.*")])
        if path:
            self.controller.open_case(path)

    def _on_cancel(self) -> None:
        if ms.askyesno("Hủy tác vụ", "Hủy tất cả tác vụ đang chạy?", icon="warning"):
            self.controller.cancel_all()

    def _pick_workdir(self) -> None:
        path = fd.askdirectory(title="Chọn thư mục làm việc")
        if path:
            self.workdir_var.set(path)

    def _on_analyze(self) -> None:
        source = self.source_var.get().strip()
        if source and not self._enough_ram():
            return
        self.controller.analyze(source, self.workdir_var.get().strip(),
                                self.full_var.get(), self.recover_var.get())

    @staticmethod
    def _enough_ram() -> bool:
        """Cảnh báo khi RAM trống quá ít: phân tích ảnh Zalo lớn có thể làm treo cả máy."""
        free = available_ram_mb()
        if free is None or free >= LOW_RAM_MB:
            return True
        return ms.askyesno("Ít bộ nhớ trống",
                           f"Máy chỉ còn khoảng {free} MB RAM trống (nên có từ {LOW_RAM_MB} MB trở lên).\n"
                           "Phân tích ảnh Zalo lớn có thể làm máy treo hoặc bị Windows đóng ứng dụng.\n\n"
                           "Hãy đóng bớt trình duyệt, VS Code... rồi thử lại.\n\nVẫn tiếp tục?",
                           icon="warning")

    def _on_tz_change(self, _event=None) -> None:
        try:
            self.controller.change_timezone(parse_tz(self.tz_var.get()))
        except ValueError as exc:
            self.show_error(str(exc))

    def _on_theme(self) -> None:
        use_theme(self.master, self.style, self.dark_var.get())
        self.table.set_dark(self.dark_var.get())
        self.progress.set_colors(bar_colors(self.dark_var.get()))

    def _theme_diagnostics(self) -> None:
        ms.showinfo("Chẩn đoán giao diện (theme)", theme_report())

    def _pick_theme_dir(self) -> None:
        path = fd.askdirectory(title="Chọn thư mục chứa forest-dark.tcl / forest-light.tcl và các thư mục ảnh")
        if not path:
            return
        self.settings["theme_dir"] = path
        load_themes(self.master, [path])
        self._switch = {"style": "Switch"} if "forest-dark" in self.style.theme_names() else {}
        self._on_theme()
        ms.showinfo("Theme", theme_report() + "\n\nKhởi động lại ứng dụng để áp dụng cho mọi thành phần.")

    def _focus_search(self) -> None:
        self.notebook.select(0)
        self.table.focus_search()

    def _on_tab_changed(self, _event=None) -> None:
        """Đổi tab: đổi luôn phạm vi xuất và bật/tắt ô đính kèm (chỉ tab Tin nhắn mới có tệp)."""
        kind = self._tab_kinds.get(self.notebook.select(), "messages")
        self._export_kind = kind
        self.export_scope_var.set(f"Phạm vi xuất: dữ liệu tab {EXPORT_SCOPE_LABELS.get(kind, kind)}")
        self.attach_check.state(["!disabled"] if kind == "messages" else ["disabled"])

    def _on_export(self) -> None:
        kind = self._export_kind
        if kind == "profile" and not self.profile_uid:
            self.show_warning("Hãy chọn một liên hệ ở tab Danh bạ trước khi xuất hồ sơ.")
            return
        dest = fd.askdirectory(title="Chọn thư mục xuất", initialdir=self.last_export_dir or None)
        if not dest:
            return
        log_text = self.log_box.get("1.0", "end-1c") if kind == "logs" else ""
        self.controller.export(self.fmt_var.get(), dest, self.attach_var.get(), self.delete_var.get(),
                               dataset=kind, log_text=log_text,
                               profile_uid=self.profile_uid if kind == "profile" else "")

    def _on_open(self) -> None:
        if self.last_export_dir and os.path.isdir(self.last_export_dir):
            webbrowser.open(os.path.realpath(self.last_export_dir))
        else:
            self.show_warning("Chưa có thư mục xuất.")

    def _on_report(self) -> None:
        template = REPORT_TEMPLATE if REPORT_TEMPLATE.is_file() else fd.askopenfilename(
            title="Chọn template báo cáo", filetypes=[("Word", "*.docx")])
        if not template:
            return
        out = fd.asksaveasfilename(defaultextension=".docx", filetypes=[("Word", "*.docx")], title="Lưu báo cáo")
        if out:
            self.controller.create_report(out, str(template))

    def _on_conversation_pick(self, _event=None) -> None:
        item = self.conv_tree.focus()
        if not item:
            return
        conv_id = str(self.conv_tree.item(item, "values")[0])
        self.notebook.select(0)
        self.table.apply_filter(conv_id, "conversation_id", exact=True)

    def _about(self) -> None:
        ms.showinfo("Giới thiệu", f"{APP_NAME} {APP_VERSION}\nThiết kế bởi {APP_AUTHOR}\n\n"
                                  "Phân tích và xuất tin nhắn Zalo từ ảnh thiết bị di động.")

    # ================================================================ API cho controller (UI thread)
    def append_logs(self, lines: list[str]) -> None:
        """Chèn nhiều dòng log bằng MỘT lần cập nhật widget (chèn từng dòng sẽ làm giao diện giật)."""
        self.log_box.config(state="normal")
        self.log_box.insert(tk.END, "".join(f"- {m}\n" for m in lines))
        self.log_box.see(tk.END)
        self.log_box.config(state="disabled")

    def set_progress(self, pct: float) -> None:
        self.progress.set(pct)

    def set_row_height(self, height: int) -> None:
        """Chiều cao dòng của bảng tin nhắn: áp ngay và nhớ cho lần mở sau."""
        value = self.table.set_row_height(height)
        self.row_height_var.set(value)          # giữ menu khớp khi chỉnh bằng Ctrl + lăn chuột
        self.settings["row_height"] = value

    def _on_row_wheel(self, event) -> str:
        self.set_row_height(self.table.row_height + (2 if event.delta > 0 else -2))
        return "break"

    def set_process_rows(self, rows: list[dict]) -> None:
        """Cập nhật bảng theo dõi tiến trình nền (controller gọi mỗi giây)."""
        self.proc_panel.update_rows(rows)

    def set_tasks(self, labels: list[str], kinds: set[str]) -> None:
        """Cập nhật trạng thái theo các tác vụ đang chạy. Giao diện KHÔNG bị khóa: chỉ nút của đúng loại tác vụ
        đang chạy bị vô hiệu để tránh chạy trùng."""
        for w in self._analyze_widgets:
            w.config(state="disabled" if "analyze" in kinds else "normal")
        self.btn_export.config(state="disabled" if "export" in kinds else "normal")
        self.btn_report.config(state="disabled" if "report" in kinds else "normal")
        self.btn_cancel.config(state="normal" if labels else "disabled")
        self.welcome_status.set("Đang phân tích, vui lòng đợi…" if "analyze" in kinds else "")
        self._task_labels = list(labels)
        if not labels:
            self._stage_text = ""
            self.progress.stop()
        else:
            self.progress.start()
        self._render_status()

    def set_stage(self, text: str) -> None:
        """Bước đang chạy do tiến trình nền báo về ('Đọc dữ liệu Zalo…'): hiện ngay sau tên tác vụ.

        Nhờ vậy khi thanh tiến độ đã 100 % mà việc lập chỉ mục vẫn tiếp tục, người dùng vẫn thấy máy đang
        làm gì thay vì một giao diện đứng im.
        """
        self._stage_text = text or ""
        self._render_status()

    def _render_status(self) -> None:
        if not self._task_labels:
            self.status_var.set("Sẵn sàng")
            return
        text = ("Đang chạy: " + "; ".join(self._task_labels) if len(self._task_labels) < 3
                else f"Đang chạy {len(self._task_labels)} tác vụ")
        if self._stage_text and len(self._task_labels) == 1:
            text += f"  •  {self._stage_text}"
        self.status_var.set(text)

    def refresh_thumbs(self) -> None:
        self.table.refresh_thumbs()

    def set_sha256(self, value: str) -> None:
        self.sha_var.set(value or "—")

    def show_result(self, meta: dict, case_path: str) -> None:
        self._last_meta = meta
        self.welcome.grid_remove()
        self.split.grid()
        self.table.load(case_path, self.controller.tz_hours)
        self.sidebar.load(meta.get("summary", []), meta.get("message_count", 0))
        self.contact_var.set("")            # mở vụ việc mới: bỏ từ khóa lọc danh bạ của vụ trước
        self._load_contacts()
        self.call_var.set("")
        self._load_calls()
        self._reset_profile()
        v = self.info_vars
        v["Nền tảng"].set(meta.get("platform", "—"))
        v["ID chủ tài khoản"].set(", ".join(str(a["id"]) for a in meta.get("accounts", [])) or "—")
        v["Tên chủ tài khoản"].set(", ".join(a["name"] for a in meta.get("accounts", []) if a.get("name")) or "—")
        v["Số hội thoại"].set(f"{meta.get('conversation_count', 0):,}")
        v["Số tin nhắn"].set(f"{meta.get('message_count', 0):,}")
        total = meta.get("recovered_total", 0)
        v["Tin nhắn phục hồi"].set(
            f"{total:,}: xóa {meta.get('recovered_deleted', 0):,}; sửa/thu hồi {meta.get('recovered_edited', 0):,}; "
            f"đã gửi {meta.get('recovered_sent', 0):,}; đã xem {meta.get('recovered_seen', 0):,}; "
            f"đổi thuộc tính {meta.get('recovered_attr', 0):,}"
            if total else ("0" if self.recover_var.get() else "(chưa bật phục hồi)"))
        v["Số liên hệ"].set(f"{meta.get('contacts_total', meta.get('contacts_count', 0)):,}")
        self.set_sha256(meta.get("sha256", ""))
        seconds, self.controller.last_analyze_seconds = self.controller.last_analyze_seconds, None
        v["Thời gian phân tích"].set(hhmmss(seconds) if seconds is not None else "—")
        att_total, att_found = meta.get("attachment_total", 0), meta.get("attachment_found", 0)
        self.kpi_vars["Tin nhắn"].set(f"{meta.get('message_count', 0):,}")
        self.kpi_vars["Hội thoại"].set(f"{meta.get('conversation_count', 0):,}")
        self.kpi_vars["Liên hệ"].set(f"{meta.get('contacts_total', meta.get('contacts_count', 0)):,}")
        self.kpi_vars["Tin phục hồi"].set(f"{total:,}")
        self.kpi_vars["Có đính kèm"].set(f"{att_total:,}" + (f"  ({att_found:,} có trong ảnh)" if att_total else ""))
        self._set_source_collapsed(True, f"{Path(self.source_var.get() or case_path).name}  •  {meta.get('platform', '')}"
                                         f"  •  {meta.get('message_count', 0):,} tin nhắn")
        self._update_stat()
        self._render_overview_times()
        self.append_logs([f"Đã mở kết quả: {meta.get('message_count', 0):,} tin nhắn"])
        self.notebook.select(0)

    def _render_overview_times(self) -> None:
        meta, tz = self._last_meta, self.controller.tz_hours
        if not meta:
            return
        self.info_vars["Từ"].set(format_ms(meta.get("first_ts"), tz) or "—")
        self.info_vars["Đến"].set(format_ms(meta.get("last_ts"), tz) or "—")
        if self._overview_after:
            self.after_cancel(self._overview_after)
            self._overview_after = None
        self.conv_tree.delete(*self.conv_tree.get_children())
        self._overview_rows, self._overview_pos, self._overview_tz = list(meta.get("summary", [])), 0, tz
        self._render_overview_step()

    def _render_overview_step(self) -> None:
        """Chèn dần danh sách hội thoại để không chặn giao diện khi case có rất nhiều hội thoại."""
        self._overview_after = None
        rows, tz = self._overview_rows, self._overview_tz
        end = min(self._overview_pos + OVERVIEW_CHUNK, len(rows))
        for row in rows[self._overview_pos:end]:
            cid, name, count, first, last = (tuple(row) + ("", "", 0, None, None))[:5]
            self.conv_tree.insert("", "end", values=[cid, name, f"{count:,}",
                                                      format_ms(first, tz), format_ms(last, tz)])
        self._overview_pos = end
        if end < len(rows):
            self._overview_after = self.after(1, self._render_overview_step)

    def apply_timezone(self, hours: float) -> None:
        """Tức thì: chỉ định dạng lại trang đang xem và bảng tổng quan."""
        self.table.set_tz(hours)
        self._render_overview_times()
        if getattr(self, "contact_tree", None) is not None and self._last_meta:
            self._load_contacts()            # định dạng lại "Tin cuối" theo múi giờ mới
        if getattr(self, "call_tree", None) is not None and self._last_meta:
            self._load_calls()               # định dạng lại thời gian cuộc gọi
        if self.profile_uid and self._last_meta:
            self._load_profile()             # định dạng lại mốc thời gian và dòng thời gian hồ sơ
        self._update_stat()

    def _update_stat(self) -> None:
        n = (self._last_meta or {}).get("message_count")
        self.stat_var.set(f"{n:,} tin nhắn  •  {self.tz_var.get()}" if n is not None else self.tz_var.get())

    # ---- thanh hội thoại <-> bảng
    def _on_sidebar_select(self, conv_id: str | None) -> None:
        if conv_id is None:
            self.table.clear_filter()
        else:
            self.table.apply_filter(conv_id, "conversation_id", exact=True)

    def _sync_sidebar(self, q: Query) -> None:
        conv = q.text if (q.column == "conversation_id" and q.exact) else None
        self.sidebar.select(conv)

    # ---- danh bạ (đã ghi sẵn trong case DB khi phân tích)
    def _on_contact_search(self, *_args) -> None:
        """Gõ tới đâu lọc tới đó, nhưng gộp các lần gõ liên tiếp thành một truy vấn."""
        if self._contact_after is not None:
            self.after_cancel(self._contact_after)
        self._contact_after = self.after(CONTACT_SEARCH_DELAY, self._load_contacts)

    def _load_contacts(self) -> None:
        if self._contact_after is not None:      # huỷ lần hẹn đang chờ (nếu có) để không nạp hai lần
            self.after_cancel(self._contact_after)
            self._contact_after = None
        tree = self.contact_tree
        tree.delete(*tree.get_children())
        store = getattr(self.table, "store", None)
        if store is None:
            self.contact_count_var.set("Chưa có dữ liệu")
            return
        rows = store.contacts(self.controller.tz_hours, self.contact_var.get(), CONTACT_LIMIT)
        for uid, name, phone, msgs, sent, last, source in rows:
            tree.insert("", "end", values=[name or "(chưa có tên)", uid, phone or "—", msgs, sent,
                                           last or "—", source])
        total = store.contact_count()
        if len(rows) < total:
            self.contact_count_var.set(f"{len(rows):,}/{total:,} liên hệ (gõ ô tìm để lọc)")
        else:
            self.contact_count_var.set(f"{len(rows):,} liên hệ")

    def _on_contact_pick(self, _event=None) -> None:
        """Nhấp đúp một liên hệ: mở hồ sơ 360° (thay vì chỉ lọc tab Tin nhắn)."""
        sel = self.contact_tree.selection()
        if not sel:
            return
        values = self.contact_tree.item(sel[0], "values")
        if len(values) < 2:
            return
        self._show_contact_profile(str(values[1]))

    def _show_contact_profile(self, uid: str) -> None:
        store = getattr(self.table, "store", None)
        if store is None:
            return
        if str(uid) != self.profile_uid:
            self.profile_kind_var.set("Tất cả")
            self.profile_from_var.set("")
            self.profile_to_var.set("")
        self.profile_uid = str(uid)
        self.notebook.tab(self.profile_tab, state="normal")
        self.btn_profile_msg.config(state="normal")
        self.btn_profile_export.config(state="normal")
        self.notebook.select(self.profile_tab)
        self._load_profile()

    def _render_profile_header(self, profile: dict) -> None:
        name = profile.get("name") or "(chưa có tên)"
        self.profile_title_var.set(name)
        parts = [f"Zalo ID: {profile.get('uid', '')}"]
        if profile.get("phone"):
            parts.append(profile["phone"])
        if profile.get("source"):
            parts.append(f"Nguồn: {profile['source']}")
        if profile.get("first"):
            parts.append(f"{profile['first']} → {profile.get('last', '—')}")
        if profile.get("duration"):
            parts.append(f"Tổng gọi: {format_duration(profile['duration'])}")
        self.profile_sub_var.set("  •  ".join(parts))
        for key, value in (("Tin nhắn", profile.get("messages", 0)), ("Gửi", profile.get("sent", 0)),
                           ("Nhận", profile.get("received", 0)), ("Cuộc gọi", profile.get("calls", 0)),
                           ("Gọi nhỡ", profile.get("calls_missed", 0)),
                           ("Tệp đính kèm", profile.get("attachments", 0))):
            self.profile_stat_vars[key].set(f"{int(value or 0):,}")

    def _profile_bounds(self) -> tuple[int | None, int | None] | None:
        try:
            start = parse_day_ms(self.profile_from_var.get(), self.controller.tz_hours)
            end = parse_day_ms(self.profile_to_var.get(), self.controller.tz_hours, end=True)
        except ValueError as exc:
            self.show_warning(str(exc))
            return None
        if start is not None and end is not None and start > end:
            self.show_warning("Ngày bắt đầu phải trước hoặc bằng ngày kết thúc.")
            return None
        return start, end

    def _load_profile(self) -> None:
        if self._profile_after is not None:
            self.after_cancel(self._profile_after)
            self._profile_after = None
        tree = self.profile_tree
        tree.delete(*tree.get_children())
        self._profile_rows, self._profile_pos = [], 0
        self._profile_by_iid.clear()
        store = getattr(self.table, "store", None)
        if store is None or not self.profile_uid:
            self.profile_count_var.set("")
            self.profile_empty_var.set("Chọn một liên hệ ở tab Danh bạ rồi nhấp đúp để xem hồ sơ.")
            self.profile_empty.place(relx=0.5, rely=0.35, anchor="center")
            return
        profile = store.contact_profile(self.profile_uid, self.controller.tz_hours)
        if profile is None:
            self.show_warning("Không tìm thấy liên hệ này trong case DB.")
            self._reset_profile()
            return
        self._render_profile_header(profile)
        bounds = self._profile_bounds()
        if bounds is None:
            self.profile_count_var.set("")
            self.profile_empty_var.set("Ngày lọc không hợp lệ. Nhập theo dạng YYYY-MM-DD.")
            self.profile_empty.place(relx=0.5, rely=0.35, anchor="center")
            return
        start, end = bounds
        kind = PROFILE_KINDS.get(self.profile_kind_var.get(), "all")
        try:
            rows = store.contact_timeline(self.profile_uid, self.controller.tz_hours, kind, start, end,
                                          PROFILE_LIMIT + 1)
        except Exception as exc:                       # case DB lỗi/đang bị khóa
            self.show_error(f"Không đọc được hồ sơ: {exc}")
            return
        truncated = len(rows) > PROFILE_LIMIT
        if truncated:
            rows = rows[:PROFILE_LIMIT]
        if not rows:
            self.profile_count_var.set("0 sự kiện")
            self.profile_empty_var.set("Không có sự kiện nào khớp bộ lọc." if (start is not None or end is not None)
                                       else "Liên hệ này chưa có tin nhắn hoặc cuộc gọi.")
            self.profile_empty.place(relx=0.5, rely=0.35, anchor="center")
            return
        self.profile_empty.place_forget()
        self.profile_count_var.set(f"{len(rows):,} sự kiện" + (" mới nhất" if truncated else ""))
        self._profile_rows = rows
        self._render_profile_step()

    def _render_profile_step(self) -> None:
        """Chèn dần dòng thời gian để hồ sơ lớn không làm treo giao diện."""
        self._profile_after = None
        end = min(self._profile_pos + PROFILE_CHUNK, len(self._profile_rows))
        for event in self._profile_rows[self._profile_pos:end]:
            iid = f"{event['kind'][0]}-{event.get('id', '')}"
            self.profile_tree.insert("", "end", iid=iid, values=(
                event.get("time") or "—", event.get("kind_label") or "—",
                event.get("direction") or "—", event.get("title") or "—",
                event.get("detail") or "—", event.get("source") or "—"))
            self._profile_by_iid[iid] = event
        self._profile_pos = end
        if end < len(self._profile_rows):
            self._profile_after = self.after(1, self._render_profile_step)

    def _on_profile_event_pick(self, _event=None) -> None:
        sel = self.profile_tree.selection()
        event = self._profile_by_iid.get(sel[0]) if sel else None
        if not event:
            return
        row_id = event.get("id")
        if event.get("kind") == "message":
            store = getattr(self.table, "store", None)
            row = store.row(int(row_id), self.controller.tz_hours) if store is not None and row_id is not None else None
            if row:
                has_file = store.attachment_ref(int(row_id)) is not None
                RowDetailDialog(self.master, row,
                                (lambda: self.controller.open_attachment(int(row_id))) if has_file else None)
            return
        RowDetailDialog(self.master, {
            "Thời gian": event.get("time") or "—", "Loại": event.get("title") or "—",
            "Chiều": event.get("direction") or "—", "Chi tiết": event.get("detail") or "—",
            "Nguồn": event.get("source") or "—", "Zalo ID": self.profile_uid or "—"})

    def _profile_open_messages(self) -> None:
        if not self.profile_uid:
            return
        self.table.apply_filter(self.profile_uid, "conversation_id", exact=True)
        self.notebook.select(0)

    def _clear_profile_filter(self) -> None:
        self.profile_kind_var.set("Tất cả")
        self.profile_from_var.set("")
        self.profile_to_var.set("")
        self._load_profile()

    def _reset_profile(self) -> None:
        if self._profile_after is not None:
            self.after_cancel(self._profile_after)
            self._profile_after = None
        self.profile_uid = None
        self._profile_rows, self._profile_pos = [], 0
        self._profile_by_iid.clear()
        self.profile_tree.delete(*self.profile_tree.get_children())
        self.profile_title_var.set("Hồ sơ liên hệ")
        self.profile_sub_var.set("Chọn một liên hệ ở tab Danh bạ rồi nhấp đúp để xem hồ sơ.")
        self.profile_kind_var.set("Tất cả")
        self.profile_from_var.set("")
        self.profile_to_var.set("")
        self.profile_count_var.set("")
        self.profile_empty_var.set("Hồ sơ sẽ hiện ở đây sau khi bạn chọn một liên hệ.")
        self.profile_empty.place(relx=0.5, rely=0.35, anchor="center")
        for var in self.profile_stat_vars.values():
            var.set("—")
        self.btn_profile_msg.config(state="disabled")
        self.btn_profile_export.config(state="disabled")
        self.notebook.tab(self.profile_tab, state="disabled")

    # ---- lịch sử cuộc gọi (bảng calls hoặc BinNet của case DB cũ)
    def _on_call_search(self, *_args) -> None:
        if self._call_after is not None:
            self.after_cancel(self._call_after)
        self._call_after = self.after(CALL_SEARCH_DELAY, self._load_calls)

    def _load_calls(self) -> None:
        if self._call_after is not None:
            self.after_cancel(self._call_after)
            self._call_after = None
        tree = self.call_tree
        tree.delete(*tree.get_children())
        store = getattr(self.table, "store", None)
        if store is None:
            self.call_count_var.set("Chưa có dữ liệu")
            return
        rows = store.calls(self.controller.tz_hours, self.call_var.get(), CALL_LIMIT)
        for row in rows:
            tree.insert("", "end", iid=row[0], values=row[1:])
        total = store.call_count()
        if total == 0:
            self.call_count_var.set("Chưa có cuộc gọi")
        elif len(rows) < total:
            self.call_count_var.set(f"{len(rows):,}/{total:,} cuộc gọi (gõ ô tìm để lọc)")
        else:
            self.call_count_var.set(f"{len(rows):,} cuộc gọi")

    def _on_call_pick(self, _event=None) -> None:
        """Nhấp đúp một cuộc gọi: mở tab Tin nhắn, lọc đúng hội thoại của cuộc gọi đó."""
        sel = self.call_tree.selection()
        if not sel:
            return
        values = self.call_tree.item(sel[0], "values")
        if len(values) < 4 or not values[3]:
            return
        self.table.apply_filter(str(values[3]), "conversation_id", exact=True)
        self.notebook.select(0)
    # ---- chi tiết dòng và mở tệp đính kèm
    def _show_detail(self, row: dict, row_id: int) -> None:
        has_file = self.table.store is not None and self.table.store.attachment_ref(row_id) is not None
        RowDetailDialog(self.master, row, (lambda: self.controller.open_attachment(row_id)) if has_file else None)

    def show_warning(self, message: str) -> None:
        ms.showwarning("Cảnh báo", message)

    def show_error(self, message: str) -> None:
        ms.showerror("Lỗi", message)

    def show_info(self, message: str) -> None:
        ms.showinfo("Thông báo", message)

    def confirm(self, message: str) -> bool:
        return ms.askyesno("Xác nhận", message, icon="warning")
