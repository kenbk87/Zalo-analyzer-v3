"""Widget tái sử dụng: bảng kết quả bất đồng bộ (phân trang bằng SQL) và hộp thoại chi tiết."""
from __future__ import annotations

from pathlib import Path
import tkinter as tk
from tkinter import ttk
from typing import Callable

from zalo_analyzer.app.query_worker import QueryWorker
from zalo_analyzer.app.theme import FONT, palette
from zalo_analyzer.config.constants import BINNET_DETAIL_LABEL, COLUMN_LABELS
from zalo_analyzer.core.procmon import hhmmss
from zalo_analyzer.core.recovery.labels import ALL_RECOVERED, STATE_STATUSES, STATUSES
from zalo_analyzer.core.store.case_store import CaseStore, Query
from zalo_analyzer.core.thumbnails import THUMB_SIZE, pillow_available, source_identity, thumb_key, thumb_path

MAX_THUMB_IMAGES = 200     # giới hạn ảnh thu nhỏ nạp đồng thời (giữ RAM của giao diện ở mức thấp)

ALL_COLUMNS = "(Tất cả cột)"
ALL_MESSAGES = "(Mọi tin nhắn)"
PAGE_SIZES = (200, 500, 1000, 2000)
MAX_CELL_CHARS = 1000
CONTENT_WIDTH, CONTENT_MIN_WIDTH = 640, 320   # cột Nội dung luôn rộng và tự giãn theo cửa sổ
_FIXED_WIDTHS = {
    "time": 160, "status": 150, "sender_name": 150, "receiver_name": 150, "conversation_name": 150,
    "sender_id": 110, "conversation_id": 110, "local_path": 240, "binnet": 260, "metadata": 200,
    "origin": 320, "source": 260, "note": 330, "direction": 70, "attachment": 230,
}
_DEBOUNCE_MS = 350


class Card(ttk.Frame):
    """Thẻ bo tròn có tiêu đề (thay cho LabelFrame vuông góc). Đặt widget con vào `card.body`."""

    def __init__(self, master, title: str = "", padding=(14, 10), **kw):
        super().__init__(master, style="Card.TFrame", padding=padding, **kw)
        self.columnconfigure(0, weight=1)
        row = 0
        if title:
            ttk.Label(self, text=title, style="Section.TLabel").grid(row=0, column=0, sticky="w", pady=(0, 8))
            row = 1
        self.rowconfigure(row, weight=1)
        self.body = ttk.Frame(self)
        self.body.grid(row=row, column=0, sticky="nsew")


class ProcessPanel(ttk.Frame):
    """Bảng nhỏ theo dõi tiến trình nền: thời gian đã chạy, % CPU và RAM của từng tiến trình.

    Controller gọi update_rows() mỗi giây; bảng tự ẩn khi không còn tác vụ nào nên không chiếm chỗ.
    """

    MAX_ROWS = 4

    def __init__(self, master):
        super().__init__(master)
        self.columnconfigure(0, weight=1)
        # 'CPU máy': 100 % là toàn bộ CPU của máy (giống Task Manager), không phải một nhân.
        for col, (text, width) in enumerate([("Tiến trình nền", 0), ("Thời gian", 9), ("CPU máy", 8), ("RAM", 9)]):
            ttk.Label(self, text=text, style="Muted.TLabel", font=(FONT, 9), width=width or None,
                      anchor="w" if col == 0 else "e").grid(
                row=0, column=col, sticky="w" if col == 0 else "e", padx=(0 if col == 0 else 12, 0))
        self._rows: list[dict] = []

    def _add_row(self) -> None:
        row = len(self._rows) + 1
        cells = [tk.StringVar() for _ in range(4)]
        widgets = [ttk.Label(self, textvariable=cells[0], anchor="w")]
        widgets[0].grid(row=row, column=0, sticky="w")
        for col, width in ((1, 9), (2, 8), (3, 9)):
            widgets.append(ttk.Label(self, textvariable=cells[col], style="Muted.TLabel", width=width,
                                     anchor="e"))
            widgets[-1].grid(row=row, column=col, sticky="e", padx=(12, 0))
        self._rows.append({"vars": cells, "widgets": widgets})

    def update_rows(self, rows: list[dict]) -> None:
        """rows: [{label, pid, seconds, cpu_pct, ram_mb}]; cpu_pct/ram_mb = None khi chưa đọc được."""
        rows = rows[: self.MAX_ROWS]
        while len(self._rows) < len(rows):
            self._add_row()
        for i, row in enumerate(rows):
            cpu, ram = row.get("cpu_pct"), row.get("ram_mb")
            cells = self._rows[i]["vars"]
            cells[0].set(f"{row['label']}  (pid {row['pid']})" if row.get("pid") else row["label"])
            cells[1].set(hhmmss(row.get("seconds", 0.0)))
            cells[2].set("—" if cpu is None else f"{cpu:.0f} %")
            cells[3].set("—" if ram is None else f"{ram:,.0f} MB")
            for widget in self._rows[i]["widgets"]:
                widget.grid()
        for i in range(len(rows), len(self._rows)):
            for widget in self._rows[i]["widgets"]:
                widget.grid_remove()
        if rows:
            self.grid()                     # hiện lại đúng ô lưới đã đặt trước đó
        else:
            self.grid_remove()


def _display(value: str) -> str:
    value = value.replace("\r", "").replace("\n", " ↵ ")
    return value if len(value) <= MAX_CELL_CHARS else value[:MAX_CELL_CHARS] + "…"


class ResultTable(ttk.Frame):
    """Bảng kết quả. Mọi truy vấn nặng chạy ở QueryWorker; luồng giao diện chỉ vẽ tối đa một trang."""

    # Chiều cao dòng (điểm) chọn được trong menu Xem; 18 là mức thấp nhất còn đọc rõ chữ Segoe UI 10.
    ROW_HEIGHTS = (18, 20, 22, 24, 28, 32)
    DEFAULT_ROW_HEIGHT = 22
    MIN_ROW_HEIGHT, MAX_ROW_HEIGHT = 16, 40

    def __init__(self, master, on_detail: Callable[[dict, int], None] | None = None,
                 on_query_change: Callable[[Query], None] | None = None,
                 on_request_thumbs: Callable[[list], None] | None = None, thumb_cache_dir: str | None = None):
        super().__init__(master)
        self.on_detail = on_detail
        self.on_query_change = on_query_change
        self.on_request_thumbs = on_request_thumbs
        self.thumb_cache_dir = thumb_cache_dir or str(Path.home() / ".zalo_analyzer" / "thumbs")
        self._identities: list[str] = []
        self._thumbs_ready = False                         # có nguồn đính kèm + có Pillow
        self._thumb_imgs: dict[int, tk.PhotoImage] = {}    # giữ tham chiếu, nếu không Tk sẽ xóa ảnh
        self._thumb_token = 0
        self._thumb_queue: list[tuple[int, Path]] = []
        self._requested: set[tuple[int, str]] = set()
        self._last_refs: dict[int, tuple[int, str]] = {}
        self.worker = QueryWorker()
        self.store: CaseStore | None = None        # kết nối của luồng UI: chỉ dùng cho truy vấn 1 dòng theo khóa chính
        self.tz = 7.0
        self.query = Query()
        self.page_index, self.page_size = 0, 500
        self._count, self._total = 0, 0
        self._count_key: tuple | None = None
        self._token = 0
        self._inflight: dict[int, tuple] = {}
        self._keys: list[str] = []                 # khóa các cột đang hiển thị
        self._col_ids: list[str] = []
        self._status_idx: int | None = None
        self._dir_idx: int | None = None
        self._after_id: str | None = None
        self._suspend = False
        self._dark = True
        self.row_height = self.DEFAULT_ROW_HEIGHT   # người dùng chỉnh được (menu Xem > Chiều cao dòng)
        self.columnconfigure(0, weight=1)
        self.rowconfigure(1, weight=1)

        # -- thanh tìm kiếm
        bar = ttk.Frame(self)
        bar.grid(row=0, column=0, sticky="ew", pady=(0, 6))
        ttk.Label(bar, text="Tìm kiếm:").pack(side="left")
        self.query_var = tk.StringVar()
        self.entry = ttk.Entry(bar, textvariable=self.query_var, width=36)
        self.entry.pack(side="left", padx=(8, 14))
        ttk.Label(bar, text="trong cột:").pack(side="left")
        self.column_var = tk.StringVar(value=ALL_COLUMNS)
        self.column_combo = ttk.Combobox(bar, textvariable=self.column_var, state="readonly", width=22,
                                         values=[ALL_COLUMNS])
        self.column_combo.pack(side="left", padx=(8, 14))
        ttk.Button(bar, text="Xóa lọc", command=self.clear_filter).pack(side="left", padx=(0, 6))
        # Mặc định TẮT: bật ảnh thu nhỏ là mỗi dòng cao 64 điểm, chỉ còn vài dòng trên màn hình, khó nắm tổng quan.
        # Ai cần xem ảnh thì tích ô này (chỉ hiện khi vụ việc có tệp đính kèm trong ảnh).
        self.thumbs_var = tk.BooleanVar(value=False)
        self.thumbs_check = ttk.Checkbutton(bar, text="Ảnh thu nhỏ", variable=self.thumbs_var,
                                            command=self._on_thumbs_toggle)   # chỉ hiện khi có tệp đính kèm trong ảnh
        self.status_var = tk.StringVar(value=ALL_MESSAGES)
        self.status_combo = ttk.Combobox(bar, textvariable=self.status_var, state="readonly", width=22,
                                         values=[ALL_MESSAGES, ALL_RECOVERED, *STATUSES])  # chỉ hiện khi có tin phục hồi
        self.status_combo.bind("<<ComboboxSelected>>", lambda _e: self._on_filter_changed())
        self.count_var = tk.StringVar(value="Chưa có dữ liệu")
        ttk.Label(bar, textvariable=self.count_var, style="Muted.TLabel").pack(side="right")

        # -- bảng + khung xem toàn văn
        paned = ttk.PanedWindow(self, orient="vertical")
        paned.grid(row=1, column=0, sticky="nsew")
        self.paned = paned
        wrap = ttk.Frame(paned)
        wrap.columnconfigure(0, weight=1)
        wrap.rowconfigure(0, weight=1)
        self.tree = ttk.Treeview(wrap, show="headings", selectmode="extended")
        vsb = ttk.Scrollbar(wrap, orient="vertical", command=self.tree.yview)
        hsb = ttk.Scrollbar(wrap, orient="horizontal", command=self.tree.xview)
        self.tree.configure(yscrollcommand=vsb.set, xscrollcommand=hsb.set)
        self.tree.grid(row=0, column=0, sticky="nsew")
        vsb.grid(row=0, column=1, sticky="ns")
        hsb.grid(row=1, column=0, sticky="ew")
        paned.add(wrap, weight=4)

        card = Card(paned, "Nội dung đầy đủ của dòng đang chọn", padding=(12, 8))
        pv = card.body
        pv.columnconfigure(0, weight=1)
        pv.rowconfigure(0, weight=1)
        self.preview = tk.Text(pv, height=7, wrap="word", relief="flat", state="disabled", padx=6, pady=4)
        psb = ttk.Scrollbar(pv, orient="vertical", command=self.preview.yview)
        self.preview.configure(yscrollcommand=psb.set)
        self.preview.grid(row=0, column=0, sticky="nsew")
        psb.grid(row=0, column=1, sticky="ns")
        paned.add(card, weight=1)

        # -- phân trang
        pager = ttk.Frame(self)
        pager.grid(row=2, column=0, sticky="ew", pady=(6, 0))
        ttk.Button(pager, text="<<", width=4, command=lambda: self._goto(0)).pack(side="left", padx=(0, 8))
        ttk.Button(pager, text="<", width=4, command=lambda: self._goto(self.page_index - 1)).pack(side="left", padx=(0, 8))
        ttk.Label(pager, text="Trang").pack(side="left", padx=(8, 4))
        self.page_var = tk.StringVar(value="1")
        page_entry = ttk.Entry(pager, textvariable=self.page_var, width=6, justify="center")
        page_entry.pack(side="left")
        self.pages_label = ttk.Label(pager, text="/ 1")
        self.pages_label.pack(side="left", padx=(6, 6))
        ttk.Button(pager, text=">", width=4, command=lambda: self._goto(self.page_index + 1)).pack(side="left", padx=(8, 8))
        ttk.Button(pager, text=">>", width=4, command=lambda: self._goto(10 ** 9)).pack(side="left")
        ttk.Label(pager, text="Số dòng/trang:").pack(side="left", padx=(24, 8))
        self.size_var = tk.StringVar(value=str(self.page_size))
        size_combo = ttk.Combobox(pager, textvariable=self.size_var, values=[str(s) for s in PAGE_SIZES],
                                  width=6, state="readonly")
        size_combo.pack(side="left")
        ttk.Label(pager, text="Nhấp đúp để xem chi tiết • Ctrl+C sao chép dòng đã chọn",
                  style="Muted.TLabel").pack(side="right")

        page_entry.bind("<Return>", lambda _e: self._goto(self._int(self.page_var.get(), 1) - 1))
        size_combo.bind("<<ComboboxSelected>>", self._on_size)
        self.query_var.trace_add("write", lambda *_: self._schedule_filter())
        self.column_combo.bind("<<ComboboxSelected>>", lambda _e: self._on_filter_changed())
        self.tree.bind("<<TreeviewSelect>>", self._on_select)
        self.tree.bind("<Double-1>", self._on_detail)
        self.tree.bind("<Return>", self._on_detail)
        self.tree.bind("<Control-c>", self._copy_selection)
        self.set_dark(True)

    # ============================================================ giao diện
    def set_dark(self, dark: bool) -> None:
        self._dark = dark
        p = palette(dark)
        self.tree.tag_configure("even", background=p["row_a"], foreground=p["fg"])
        self.tree.tag_configure("odd", background=p["row_b"], foreground=p["fg"])
        self.tree.tag_configure("recovered", background=p["rec_bg"], foreground=p["rec_fg"])
        self.tree.tag_configure("recovered_attr", background=p["attr_bg"], foreground=p["attr_fg"])
        self.tree.tag_configure("out", background=p["out_bg"], foreground=p["out_fg"])
        self.preview.configure(bg=p["row_a"], fg=p["fg"], insertbackground=p["fg"])
        self.preview.tag_configure("meta", foreground=p["muted"], font=(FONT, 9))
        self.preview.tag_configure("status", foreground="#e5534b", font=(FONT, 10, "bold"))
        self._apply_row_height()        # use_theme() vừa đặt rowheight về mặc định

    def set_row_height(self, height: int) -> int:
        """Đổi chiều cao dòng (điểm); trả về giá trị thực dùng sau khi kẹp trong khoảng cho phép."""
        self.row_height = max(self.MIN_ROW_HEIGHT, min(self.MAX_ROW_HEIGHT, int(height)))
        self._apply_row_height()
        return self.row_height

    def _apply_row_height(self) -> None:
        style = ttk.Style(self)
        style.configure("Treeview", rowheight=self.row_height)
        style.configure("Thumbs.Treeview", rowheight=max(self.row_height, THUMB_SIZE + 6))

    def focus_search(self) -> None:
        self.entry.focus_set()
        self.entry.select_range(0, "end")

    # ============================================================ nạp dữ liệu
    def load(self, case_path: str, tz_hours: float) -> None:
        if self.store is not None:
            self.store.close()
        self.store = CaseStore(case_path)
        self.worker.set_path(case_path)
        self.tz = tz_hours
        meta = self.store.meta()
        self._total = int(meta.get("message_count") or 0)
        self._keys = self.store.visible_keys()

        self._col_ids = [f"c{i}" for i in range(len(self._keys) + 1)]
        self.tree["columns"] = self._col_ids
        for i, cid in enumerate(self._col_ids):
            if i == 0:
                self.tree.column(cid, width=70, minwidth=50, anchor="e", stretch=False)
                continue
            key = self._keys[i - 1]
            if key == "content":
                self.tree.column(cid, width=CONTENT_WIDTH, minwidth=CONTENT_MIN_WIDTH, anchor="w", stretch=True)
            else:
                self.tree.column(cid, width=_FIXED_WIDTHS.get(key, 150), minwidth=50, anchor="w", stretch=False)
        self._identities = [source_identity(a) for a in meta.get("attachments", [])]
        self._thumbs_ready = bool(meta.get("attachment_found", 0)) and pillow_available()
        self._requested.clear()
        if self._thumbs_ready:
            self.thumbs_check.pack(side="left", padx=(0, 14))
        else:
            self.thumbs_check.pack_forget()
        self._configure_thumb_mode()
        self.after_idle(self._fit_split)
        self._status_idx = self._keys.index("status") + 1 if "status" in self._keys else None
        self._dir_idx = self._keys.index("direction") + 1 if "direction" in self._keys else None
        if self._status_idx is not None:
            self.status_combo.pack(side="left", padx=(0, 14))
        else:
            self.status_combo.pack_forget()

        self._suspend = True
        self.query_var.set("")
        self.column_var.set(ALL_COLUMNS)
        self.status_var.set(ALL_MESSAGES)
        self._suspend = False
        self.query = Query()
        self.page_index = 0
        self._count_key = None
        self._update_headings()
        self._request()

    def set_tz(self, hours: float) -> None:
        """Đổi múi giờ chỉ là định dạng lại trang hiện tại (thời gian lưu dạng mili-giây UTC)."""
        self.tz = hours
        if self.store is not None:
            self._update_headings()
            self._request()

    def _update_headings(self) -> None:
        if self.store is None:
            return
        labels = ["STT", *self.store.labels(self.tz)]
        self.column_combo.configure(values=[ALL_COLUMNS, *labels[1:]])
        sort = self.query.sort_key
        for i, (cid, label) in enumerate(zip(self._col_ids, labels)):
            key = "id" if i == 0 else self._keys[i - 1]
            arrow = (" ▲" if self.query.ascending else " ▼") if sort == key else ""
            self.tree.heading(cid, text=label + arrow, command=lambda k=key: self._sort(k))

    def _status_filter(self) -> str | None:
        value = self.status_var.get()
        if value == ALL_MESSAGES:
            return None
        return "*" if value == ALL_RECOVERED else value

    def _label_to_key(self, label: str) -> str | None:
        if label == ALL_COLUMNS or self.store is None:
            return None
        labels = self.store.labels(self.tz)
        return self._keys[labels.index(label)] if label in labels else None

    # ============================================================ truy vấn bất đồng bộ
    def _request(self) -> None:
        if self.store is None:
            return
        self._token += 1
        token, q, tz = self._token, self.query, self.tz
        size, page = self.page_size, self.page_index
        fkey = (*q.filter_key(), tz)
        need_count = fkey != self._count_key
        self._inflight[token] = (fkey, page)

        want_refs = self.thumbs_var.get() and self._thumbs_ready

        def job(store: CaseStore):
            count = store.count(q, tz) if need_count else None
            rows = store.page(q, page * size, size, tz)
            refs = store.attachment_refs([r[0] for r in rows]) if want_refs else {}
            return count, rows, refs

        self.count_var.set("Đang tải…")
        self.worker.submit(token, job)
        if self.on_query_change:
            self.on_query_change(q)

    def poll(self) -> None:
        """Nhận kết quả truy vấn; gọi định kỳ từ luồng UI. Kết quả của yêu cầu đã cũ bị bỏ qua."""
        for token, result, error in self.worker.poll():
            meta = self._inflight.pop(token, None)
            for old in [t for t in self._inflight if t < token]:
                del self._inflight[old]
            if meta is None or token != max([token, *self._inflight]):
                continue
            if error:
                self.count_var.set(f"Lỗi truy vấn: {error}")
                continue
            self._apply(meta, result)

    def _apply(self, meta: tuple, result: tuple) -> None:
        fkey, page = meta
        count, rows, refs = result
        if count is not None:
            self._count, self._count_key = count, fkey
        self.page_index = page
        self.tree.delete(*self.tree.get_children())
        for pos, (row_id, values) in enumerate(rows):
            status = values[self._status_idx] if self._status_idx is not None else ""
            outgoing = self._dir_idx is not None and values[self._dir_idx] == "Gửi"
            if status:
                tag = "recovered_attr" if status in STATE_STATUSES else "recovered"
            else:
                tag = "out" if outgoing else ("odd" if pos % 2 else "even")
            self.tree.insert("", "end", iid=str(row_id), values=[_display(v) for v in values], tags=(tag,))
        pages = self._pages()
        self.page_var.set(str(page + 1))
        self.pages_label.config(text=f"/ {pages:,}")
        if self._count == self._total:
            self.count_var.set(f"{self._total:,} tin nhắn")
        else:
            self.count_var.set(f"{self._count:,} / {self._total:,} tin nhắn (đã lọc)")
        self.tree.yview_moveto(0)
        self._set_preview(None)
        self._last_refs = refs
        self._load_thumbs(refs)

    # ============================================================ ảnh thu nhỏ
    def _configure_thumb_mode(self) -> None:
        """Bật/tắt cột ảnh (#0) và tăng chiều cao dòng để vừa ảnh."""
        if self.thumbs_var.get() and self._thumbs_ready:
            self.tree.configure(style="Thumbs.Treeview", show=("tree", "headings"))
            self.tree.column("#0", width=THUMB_SIZE + 18, minwidth=THUMB_SIZE + 18, stretch=False, anchor="center")
            self.tree.heading("#0", text="Ảnh")
        else:
            self.tree.configure(style="Treeview", show="headings")
        self.after_idle(self._fit_split)

    def _on_thumbs_toggle(self) -> None:
        self._configure_thumb_mode()
        self._request()

    def _fit_split(self, tries: int = 0) -> None:
        """Chia chỗ: khung xem toàn văn giữ ~1/4, phần còn lại cho bảng.

        ttk tự chia theo kích thước yêu cầu của từng khung nên khi bảng cần 10 dòng x 46 điểm thì khung xem
        toàn văn bị ép còn vài chục điểm, ngược lại bảng chỉ còn 2-3 dòng. Đặt lại vị trí thanh chia sau khi
        biết chiều cao thật; cửa sổ to ra thì ttk chia thêm theo tỉ lệ nên bảng vẫn rộng dần.
        """
        try:
            height = self.paned.winfo_height()
            if height < 140:                              # cửa sổ chưa hiện ra xong: hẹn thử lại vài lần
                if tries < 6:
                    self.after(120, lambda: self._fit_split(tries + 1))
                return
            keep = max(90, min(150, int(height * 0.28)))   # chừa cho khung toàn văn vừa đủ đọc
            self.paned.sashpos(0, height - keep)
        except tk.TclError:                               # bảng đã đóng trong lúc chờ
            pass

    def _load_thumbs(self, refs: dict[int, tuple[int, str]]) -> None:
        """Nạp ảnh đã có trong cache (từng đợt nhỏ để không làm khựng) và yêu cầu tạo các ảnh còn thiếu."""
        self._thumb_token += 1
        self._thumb_imgs = {}
        self._thumb_queue = []
        if not refs or not (self.thumbs_var.get() and self._thumbs_ready):
            return
        missing = []
        limit = MAX_THUMB_IMAGES       # mỗi trang chỉ giữ tối đa chừng này ảnh trong bộ nhớ
        for row_id, (idx, rel) in refs.items():
            if len(self._thumb_queue) + len(missing) >= limit:
                break
            path = thumb_path(self.thumb_cache_dir, thumb_key(self._identities[idx], rel))
            if path.is_file():
                self._thumb_queue.append((row_id, path))
            elif (idx, rel) not in self._requested:
                self._requested.add((idx, rel))      # mỗi tệp chỉ yêu cầu MỘT lần (tệp hỏng/thiếu không gây lặp vô hạn)
                missing.append([row_id, idx, rel])
        if missing and self.on_request_thumbs:
            self.on_request_thumbs(missing)
        self._step_thumbs(self._thumb_token)

    def _step_thumbs(self, token: int) -> None:
        if token != self._thumb_token:               # đã sang trang khác
            return
        for _ in range(20):
            if not self._thumb_queue:
                return
            row_id, path = self._thumb_queue.pop(0)
            try:
                img = tk.PhotoImage(file=str(path))
                self._thumb_imgs[row_id] = img
                self.tree.item(str(row_id), image=img)
            except tk.TclError:
                continue
        if self._thumb_queue:
            self.after(5, lambda: self._step_thumbs(token))

    def refresh_thumbs(self) -> None:
        """Gọi khi tiến trình nền tạo xong ảnh thu nhỏ."""
        self._load_thumbs(self._last_refs)

    def _pages(self) -> int:
        return max(1, -(-self._count // self.page_size))

    # ============================================================ lọc / sắp xếp / phân trang
    def _schedule_filter(self) -> None:
        if self._suspend:
            return
        if self._after_id:
            self.after_cancel(self._after_id)
        self._after_id = self.after(_DEBOUNCE_MS, self._on_filter_changed)

    def _on_filter_changed(self) -> None:
        self._after_id = None
        if self.store is None:
            return
        self.query = Query(self.query_var.get(), self._label_to_key(self.column_var.get()), False,
                           self._status_filter(), self.query.sort_key, self.query.ascending)
        self.page_index = 0
        self._request()

    def apply_filter(self, text: str, column_key: str, exact: bool = False) -> None:
        """Lọc theo mã (vd. từ tab Tổng quan)."""
        if self.store is None:
            return
        label = dict(zip(self._keys, self.store.labels(self.tz))).get(column_key, ALL_COLUMNS)
        self._suspend = True
        self.query_var.set(text)
        self.column_var.set(label)
        self._suspend = False
        query = Query(text, column_key, exact, self._status_filter(),
                      self.query.sort_key, self.query.ascending)
        if query.filter_key() == self.query.filter_key() and self.page_index == 0:
            return                    # lọc y hệt đang xem: khỏi truy vấn lại (tránh vòng sự kiện với thanh hội thoại)
        self.query = query
        self.page_index = 0
        self._request()

    def clear_filter(self) -> None:
        # Đã sạch lọc rồi thì không gửi truy vấn mới: thanh hội thoại đồng bộ lại (select) phát sinh sự kiện
        # chọn, sự kiện đó lại gọi clear_filter() - gửi truy vấn nữa sẽ thành vòng lặp vô hạn làm đơ giao diện.
        if self.query.filter_key() == ("", None, False, None) and self.page_index == 0:
            return
        self._suspend = True
        self.query_var.set("")
        self.column_var.set(ALL_COLUMNS)
        self.status_var.set(ALL_MESSAGES)
        self._suspend = False
        self._on_filter_changed()

    def _sort(self, key: str) -> None:
        if self.store is None:
            return
        asc = not (self.query.sort_key == key and self.query.ascending)
        self.query = Query(*self.query.filter_key()[:3], self.query.status, key, asc)
        self._update_headings()
        self.page_index = 0
        self._request()

    def _on_size(self, _event=None) -> None:
        self.page_size = self._int(self.size_var.get(), 500)
        self.page_index = 0
        self._request()

    @staticmethod
    def _int(text: str, default: int) -> int:
        try:
            return int(text)
        except ValueError:
            return default

    def _goto(self, index: int) -> None:
        if self.store is None:
            return
        self.page_index = max(0, min(index, self._pages() - 1))
        self._request()

    # ============================================================ thao tác trên dòng (truy vấn theo khóa chính: tức thì)
    def _on_select(self, _event=None) -> None:
        sel = self.tree.selection()
        if len(sel) == 1 and self.store is not None:
            self._set_preview(self.store.row(int(sel[0]), self.tz))

    def _set_preview(self, row: dict[str, str] | None) -> None:
        t = self.preview
        t.configure(state="normal")
        t.delete("1.0", "end")
        if row:
            L = COLUMN_LABELS
            tkey = next((k for k in row if k.startswith(L["time"])), None)
            t.insert("end", f"{row.get(tkey, '') if tkey else ''}    "
                            f"{row.get(L['sender_name'], '')} → {row.get(L['receiver_name'], '')}\n", "meta")
            if row.get(L["status"]):
                t.insert("end", row[L["status"]] + "\n", "status")
                for key in ("note", "origin"):
                    if row.get(L[key]):
                        t.insert("end", f"{L[key]}: {row[L[key]]}\n", "meta")
            t.insert("end", "\n" + row.get(L["content"], ""))
            for key in ("attachment", "local_path", "binnet", "metadata"):
                if row.get(L[key]):
                    t.insert("end", f"\n\n{L[key]}: {row[L[key]]}", "meta")
            if row.get(BINNET_DETAIL_LABEL):
                t.insert("end", f"\n{BINNET_DETAIL_LABEL}: {row[BINNET_DETAIL_LABEL]}", "meta")
        t.configure(state="disabled")

    def _on_detail(self, _event=None) -> None:
        item = self.tree.focus()
        if item and self.store is not None and self.on_detail:
            self.on_detail(self.store.row(int(item), self.tz), int(item))

    def _copy_selection(self, _event=None) -> str:
        if self.store is None:
            return "break"
        rows = self.store.rows([int(i) for i in self.tree.selection()], self.tz)
        if rows:
            lines = ["\t".join(rows[0].keys())] + ["\t".join(r.values()) for r in rows]
            self.clipboard_clear()
            self.clipboard_append("\n".join(lines))
        return "break"

    def close(self) -> None:
        self.worker.close()
        if self.store is not None:
            self.store.close()


class RowDetailDialog(tk.Toplevel):
    """Hiển thị đầy đủ một bản ghi (nội dung dài, BinNet, nguồn dữ liệu...)."""

    def __init__(self, master, row: dict[str, str], on_open_attachment: Callable[[], None] | None = None):
        super().__init__(master)
        self.title("Chi tiết bản ghi")
        self.geometry("680x520")
        self.transient(master)
        self.columnconfigure(0, weight=1)
        self.rowconfigure(0, weight=1)

        style = ttk.Style(self)
        bg = style.lookup("TFrame", "background") or None
        fg = style.lookup("TLabel", "foreground") or None
        box = ttk.Frame(self)
        box.grid(row=0, column=0, sticky="nsew", padx=8, pady=8)
        box.columnconfigure(0, weight=1)
        box.rowconfigure(0, weight=1)
        text = tk.Text(box, wrap="word", padx=10, pady=8, relief="flat", bg=bg, fg=fg, insertbackground=fg)
        sb = ttk.Scrollbar(box, orient="vertical", command=text.yview)
        text.configure(yscrollcommand=sb.set)
        text.grid(row=0, column=0, sticky="nsew")
        sb.grid(row=0, column=1, sticky="ns")
        text.tag_configure("key", font=(FONT, 10, "bold"))
        for key, value in row.items():
            text.insert("end", f"{key}\n", "key")
            text.insert("end", f"{value or '—'}\n\n")
        text.configure(state="disabled")
        self._plain = "\n".join(f"{k}: {v}" for k, v in row.items())

        buttons = ttk.Frame(self)
        buttons.grid(row=1, column=0, sticky="e", padx=8, pady=(0, 8))
        if on_open_attachment:
            ttk.Button(buttons, text="Mở file đính kèm", style="Accent.TButton",
                       command=on_open_attachment).pack(side="left", padx=(0, 10))
        ttk.Button(buttons, text="Sao chép", command=self._copy).pack(side="left", padx=(0, 10))
        ttk.Button(buttons, text="Đóng", command=self.destroy).pack(side="left")
        self.bind("<Escape>", lambda _e: self.destroy())
        text.focus_set()

    def _copy(self) -> None:
        self.clipboard_clear()
        self.clipboard_append(self._plain)


# ======================================================================================= thanh tiến độ có số %
def percent_label(pct: float, active: bool, known: bool) -> str:
    """Chữ hiển thị trên thanh tiến độ: '37%', 'Đang xử lý…' (chưa biết tiến độ) hoặc rỗng khi rảnh."""
    if not active:
        return ""
    return f"{int(round(max(0.0, min(100.0, pct))))}%" if known else "Đang xử lý…"


class PercentBar(tk.Canvas):
    """Thanh tiến độ tự vẽ, hiển thị SỐ % ngay trên thanh (ttk.Progressbar không có chữ và mỗi theme một khác).
    Khi tác vụ không báo tiến độ, hiện thanh chạy 'Đang xử lý…'."""

    def __init__(self, master, width: int = 280, height: int = 22):
        super().__init__(master, width=width, height=height, highlightthickness=0, bd=0)
        self._cfg_w, self._cfg_h = width, height
        self._pct, self._active, self._known, self._phase = 0.0, False, False, 0
        self._c = {"trough": "#1f2023", "fill": "#3b82f6", "fg": "#e6e6e6", "border": "#43464d", "on_fill": "#ffffff"}
        self.bind("<Configure>", lambda _e: self._draw())
        self._draw()

    def set_colors(self, colors: dict) -> None:
        self._c.update(colors)
        self._draw()

    def start(self) -> None:
        if not self._active:
            self._active, self._known, self._pct = True, False, 0.0
            self._draw()

    def stop(self) -> None:
        self._active, self._known, self._pct, self._phase = False, False, 0.0, 0
        self._draw()

    def set(self, pct: float) -> None:
        self._active, self._known = True, True
        self._pct = max(0.0, min(100.0, float(pct)))
        self._draw()

    def tick(self) -> None:
        """Gọi định kỳ: chỉ vẽ lại khi đang chạy mà chưa biết tiến độ (hiệu ứng thanh trượt)."""
        if self._active and not self._known:
            self._phase = (self._phase + 4) % 100
            self._draw()

    @staticmethod
    def _round_points(x1: float, y1: float, x2: float, y2: float, r: float) -> list[float]:
        r = max(0.0, min(r, (x2 - x1) / 2, (y2 - y1) / 2))
        return [x1 + r, y1, x2 - r, y1, x2, y1, x2, y1 + r, x2, y2 - r, x2, y2, x2 - r, y2, x1 + r, y2,
                x1, y2, x1, y2 - r, x1, y1 + r, x1, y1]

    def _pill(self, x1: float, y1: float, x2: float, y2: float, fill: str, outline: str = "") -> None:
        pts = self._round_points(x1, y1, x2, y2, (y2 - y1) / 2)
        self.create_polygon(pts, smooth=True, fill=fill, outline=outline)

    def _draw(self) -> None:
        w = self.winfo_width() if self.winfo_width() > 1 else self._cfg_w
        h = self.winfo_height() if self.winfo_height() > 1 else self._cfg_h
        c = self._c
        self.configure(background=c.get("bg", c["trough"]))
        self.delete("all")
        self._pill(1, 1, w - 2, h - 2, c["trough"], c["border"])           # rãnh hình viên thuốc
        text_color = c["fg"]
        if self._active and self._known:
            fw = int((w - 6) * self._pct / 100)
            if fw > 0:
                self._pill(3, 3, 3 + max(fw, h - 6), h - 4, c["fill"])
            if self._pct >= 50:
                text_color = c["on_fill"]
        elif self._active:
            bw = max(40, (w - 6) // 4)
            x = 3 + int((w - 6 - bw) * self._phase / 100)
            self._pill(x, 3, x + bw, h - 4, c["fill"])
            text_color = c["on_fill"]
        label = percent_label(self._pct, self._active, self._known)
        if label:
            self.create_text(w // 2, h // 2, text=label, fill=text_color, font=(FONT, 9, "bold"))


# ======================================================================================= thanh hội thoại
def filter_conversations(rows: list, text: str, limit: int = 2000) -> tuple[list, int]:
    """Lọc danh sách hội thoại theo tên hoặc ID (không phân biệt hoa/thường). -> (tối đa `limit` dòng, tổng số khớp)."""
    t = (text or "").strip().lower()
    hits = [r for r in rows if not t or t in str(r[0]).lower() or t in (r[1] or "").lower()]
    return hits[:limit], len(hits)


class ConversationSidebar(ttk.Frame):
    """Danh sách hội thoại bên trái bảng tin nhắn: bấm để lọc, có ô tìm nhanh."""
    ALL_IID = "__all__"

    def __init__(self, master, on_select: Callable[[str | None], None]):
        super().__init__(master)
        self.on_select = on_select
        self._rows: list = []
        self._total = 0
        self._programmatic = False
        self._expect: str | None = None      # iid mà chính chương trình vừa chọn (bỏ qua sự kiện kèm theo)
        self.columnconfigure(0, weight=1)
        self.rowconfigure(2, weight=1)
        ttk.Label(self, text="Hội thoại", style="Section.TLabel").grid(row=0, column=0, sticky="w", pady=(0, 4))
        self.search_var = tk.StringVar()
        ttk.Entry(self, textvariable=self.search_var).grid(row=1, column=0, sticky="ew", pady=(0, 6))
        self.tree = ttk.Treeview(self, columns=("name", "count"), show="headings", selectmode="browse")
        self.tree.heading("name", text="Tên / ID")
        self.tree.heading("count", text="Tin")
        self.tree.column("name", width=170, minwidth=100, anchor="w")
        self.tree.column("count", width=60, minwidth=40, anchor="e", stretch=False)
        sb = ttk.Scrollbar(self, orient="vertical", command=self.tree.yview)
        self.tree.configure(yscrollcommand=sb.set)
        self.tree.grid(row=2, column=0, sticky="nsew")
        sb.grid(row=2, column=1, sticky="ns")
        self.note_var = tk.StringVar()
        ttk.Label(self, textvariable=self.note_var, style="Muted.TLabel").grid(row=3, column=0, sticky="w", pady=(4, 0))
        self.search_var.trace_add("write", lambda *_: self.refresh())
        self.tree.bind("<<TreeviewSelect>>", self._on_tree_select)
        self.tree.bind("<Button-1>", self._on_click, add="+")   # chạy trước lớp ttk đổi lựa chọn

    def load(self, rows: list, total_messages: int) -> None:
        self._rows, self._total = rows, total_messages
        self.search_var.set("")
        self.refresh()
        self.select(None)

    def refresh(self) -> None:
        shown, matched = filter_conversations(self._rows, self.search_var.get())
        selected = self.tree.selection()
        self._programmatic = True
        self.tree.delete(*self.tree.get_children())
        self.tree.insert("", "end", iid=self.ALL_IID, values=("Tất cả hội thoại", f"{self._total:,}"))
        for conv_id, name, count, *_ in shown:
            self.tree.insert("", "end", iid=f"c{conv_id}", values=(name or f"ID {conv_id}", f"{count:,}"))
        if selected and self.tree.exists(selected[0]):
            self._expect = selected[0]
            self.tree.selection_set(selected[0])
        self._programmatic = False
        self.note_var.set(f"Hiện {len(shown):,}/{matched:,} hội thoại" if matched > len(shown) else f"{matched:,} hội thoại")

    def select(self, conv_id: str | None) -> None:
        """Chọn mục tương ứng mà không kích hoạt lọc (dùng để đồng bộ khi bộ lọc đổi từ nơi khác)."""
        iid = self.ALL_IID if conv_id is None else f"c{conv_id}"
        self._programmatic = True
        if self.tree.exists(iid):
            self._expect = iid
            if self.tree.selection() != (iid,):      # đặt lại lựa chọn cũ vẫn phát sinh sự kiện -> vòng lặp
                self.tree.selection_set(iid)
            self.tree.see(iid)
        elif self.tree.selection():
            self.tree.selection_remove(*self.tree.selection())
        self._programmatic = False

    def _on_click(self, _event=None) -> None:
        """Người dùng thật sự bấm chuột: sự kiện chọn kèm theo là của người dùng, không phải do select() ở trên."""
        self._expect = None

    def _on_tree_select(self, _event=None) -> None:
        sel = self.tree.selection()
        # Tk phát <<TreeviewSelect>> SAU khi lệnh selection_set trả về, nên cờ _programmatic đã tắt: so với lựa
        # chọn mà chính select()/refresh() vừa đặt để không coi đó là người dùng bấm (coi nhầm sẽ lặp vô hạn).
        if self._programmatic or (self._expect is not None and sel == (self._expect,)):
            return
        self._expect = None
        if sel:
            self.on_select(None if sel[0] == self.ALL_IID else sel[0][1:])
