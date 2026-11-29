"""Hàm dùng chung giữa Android và iOS (trước đây bị lặp ở nhiều file)."""
from __future__ import annotations

import os
import threading
from concurrent.futures import ThreadPoolExecutor, as_completed
from pathlib import Path

from zalo_analyzer.core.db.sqlite_reader import SQLiteReadError, SQLiteSource
from zalo_analyzer.core.models import Message
from zalo_analyzer.core.parsers.binnet import binnet_views
from zalo_analyzer.core.recovery.labels import describe
from zalo_analyzer.core.recovery.recover import recover_deleted
from zalo_analyzer.core.reporter import Reporter

CHATCONTENT_COLUMNS = ["SenderId", "TimeStamp", "MsgContent", "LocalPath", "BinNet"]
CHATCONTENT_LABELS = {"SenderId": "Người gửi", "TimeStamp": "Thời gian", "MsgContent": "Nội dung",
                      "LocalPath": "Đường dẫn", "BinNet": "BinNet"}


def to_int(value) -> int | None:
    try:
        if value is None or isinstance(value, bool):
            return None
        if isinstance(value, bytes):
            value = value.decode("utf-8", "ignore")
        return int(str(value).strip())
    except (ValueError, TypeError):
        return None


def to_text(value) -> str:
    if value is None:
        return ""
    if isinstance(value, bytes):
        return value.decode("utf-8", "replace")
    return str(value)


PHONE_COLUMN_HINTS = ('phone', 'mobile', 'msisdn', 'dienthoai', 'dien_thoai', 'sdt', 'phonenumber')
# Tên cột có thể chứa số điện thoại: mỗi bản Zalo đặt tên khác nhau nên dò theo từ khóa thay vì cố định.
PHONE_UID_COLUMNS = ('uid', 'userid', 'zaloid', 'id')


def normalize_phone(value) -> str:
    '''Số điện thoại đã cắt khoảng trắng; bỏ giá trị rỗng/không phải số (schema một số bản ghi 'null').'''
    text = to_text(value).strip()
    return '' if text.lower() in ('', 'null', 'none', '-', '0') else text


def phone_column(db: SQLiteSource, table: str) -> tuple[str, str] | None:
    '''(cột uid, cột số điện thoại) của bảng; None nếu bảng không có cột số điện thoại.'''
    try:
        cols = db.columns(table)
    except (SQLiteReadError, ValueError):
        return None
    lower = {c.lower(): c for c in cols}
    phone = next((c for low, c in lower.items() if any(hint in low for hint in PHONE_COLUMN_HINTS)), None)
    uid = next((lower[c] for c in PHONE_UID_COLUMNS if c in lower), None)
    return (uid, phone) if uid and phone else None


def read_phones(db: SQLiteSource, table: str, reporter: Reporter, label: str) -> list[tuple]:
    '''[(uid, số điện thoại)] đọc từ bảng nếu bảng có cột số điện thoại (bản Zalo khác nhau đặt tên khác).'''
    found = phone_column(db, table)
    if found is None:
        return []
    uid_col, phone_col = found
    sql = (f'SELECT "{uid_col}", "{phone_col}" FROM "{table}" '
           f'WHERE "{phone_col}" IS NOT NULL AND trim(CAST("{phone_col}" AS TEXT)) <> \'\'')
    return [(uid, normalize_phone(phone)) for uid, phone in safe_query(db, sql, reporter, label)]


def ts_to_ms(value) -> int | None:
    """Timestamp mili-giây (Zalo). Giá trị hỏng hoặc ngoài khoảng hợp lý (trước năm 3000) -> None."""
    try:
        ms = int(float(value))
    except (TypeError, ValueError, OverflowError):
        return None
    return ms if 0 < ms < 32_503_680_000_000 else None


def conversation_id_from_filename(path: Path) -> int | None:
    """'group_123.db' -> 123 ; '456.db' -> 456."""
    stem = path.stem
    if stem.startswith("group_"):
        stem = stem[len("group_"):]
    return to_int(stem)


def resolve_receiver(sender: int | None, conversation: int | None, owner: int | None) -> int | None:
    """Đối tác gửi đến chủ máy -> người nhận là chủ máy; ngược lại là hội thoại/nhóm."""
    if sender is not None and sender == conversation:
        return owner
    return conversation


def relative_source(path: Path, root: Path) -> str:
    try:
        return path.relative_to(root).as_posix()
    except ValueError:
        return str(path)


def safe_query(db: SQLiteSource, sql: str, reporter: Reporter, label: str, params=()) -> list[tuple]:
    """Chạy truy vấn; nếu lỗi/thiếu bảng thì ghi log và trả về danh sách rỗng."""
    try:
        return db.query(sql, params)
    except SQLiteReadError as exc:
        reporter.log(f"Bỏ qua {label}: {exc}")
        return []


class TableData:
    """Nội dung hiện tại của một bảng (TẤT CẢ các cột) + cách chọn ra các cột cần để dựng Message."""

    def __init__(self, info: list[tuple], live_rows: list[tuple], wanted: list[str], name: str = ""):
        self.info = info
        self.name = name
        self.columns = [r[1] for r in info]
        self.live_rows = live_rows                       # (rowid, *tất cả cột)
        low = [c.lower() for c in self.columns]
        self.wanted_idx = [low.index(w.lower()) if w.lower() in low else None for w in wanted]

    def pick(self, full: tuple) -> tuple:
        """Từ toàn bộ cột -> giá trị các cột `wanted` (cột không tồn tại -> None)."""
        return tuple(full[i] if i is not None and i < len(full) else None for i in self.wanted_idx)


def load_table(db: SQLiteSource, table: str, wanted: list[str]) -> TableData:
    info, rows = db.select_all(table)
    return TableData(info, rows, wanted)


_CONVERT_BATCH = 2000


def iter_rows(db: SQLiteSource, table_name: str, batch: int = _CONVERT_BATCH):
    """Phát (rowid, *tất cả cột) theo từng lô: giống load_table nhưng không nạp cả bảng vào RAM."""
    info = db.table_info(table_name)
    cols = ", ".join('"' + str(r[1]).replace('"', '""') + '"' for r in info)
    ddl = db.query("SELECT sql FROM sqlite_master WHERE type = 'table' AND name = ?", (table_name,))
    has_rowid = not (ddl and ddl[0][0] and "without rowid" in str(ddl[0][0]).lower())
    sql = f"SELECT rowid, {cols} FROM {table_name}" if has_rowid else f"SELECT {cols} FROM {table_name}"
    for row in db.query_iter(sql, batch=batch):
        yield row if has_rowid else (None, *row)


def read_table_messages(db: SQLiteSource, table_name: str, wanted: list[str], make):
    """Đọc bảng theo lô, đổi sang Message ngay rồi bỏ dòng thô; trả (danh sách, TableData) để phục hồi."""
    table = TableData(db.table_info(table_name), [], wanted, table_name)
    out: list[Message] = []
    for row in iter_rows(db, table_name):
        out.append(make(table.pick(row[1:])))
    return out, table


def convert_rows(rows: list[tuple], pick, make) -> list:
    """Đổi các dòng thô (rowid, *cột) sang Message theo từng khối, bỏ tham chiếu dòng thô ngay khi đổi xong.

    Cách cũ `[make(pick(r[1:])) for r in rows]` giữ NGUYÊN bảng thô và toàn bộ Message trong RAM cùng lúc,
    nên đỉnh bộ nhớ gấp đôi; với DB hội thoại vài trăm nghìn dòng thì Windows đóng tiến trình (OOM)."""
    out = []
    for start in range(0, len(rows), _CONVERT_BATCH):
        chunk = rows[start:start + _CONVERT_BATCH]
        rows[start:start + len(chunk)] = [None] * len(chunk)   # dòng thô đã đổi: trả bộ nhớ ngay
        out.extend(make(pick(r[1:])) for r in chunk)
    return out


def recovered_messages(path: Path, table: TableData, ts_column: str, reporter: Reporter, make,
                       content_col: str, labels: dict[str, str]) -> list[Message]:
    """Phục hồi tin nhắn đã xóa/sửa của một bảng và đổi sang Message bằng hàm `make(vals, status, origin, note)`."""
    try:
        rows, _stats = recover_deleted(path, table.info, ts_column, table.live_rows, reporter)
    except Exception as exc:  # lỗi phục hồi không được làm hỏng phần phân tích chính
        reporter.log(f"Không phục hồi được dữ liệu từ {path.name}: {exc}")
        return []
    out = []
    for r in rows:
        status, note = describe(r.kind, r.rowid, table.columns, r.values, r.live, r.changed, content_col, labels)
        out.append(make(table.pick(r.values), status, r.origin, note))
    return out


def emit_messages(result, msgs: list[Message], sink) -> None:
    """Đưa tin nhắn của một DB ra ngoài ngay khi có sink (ghi case DB), ngược lại giữ trong ParseResult."""
    result.message_count += len(msgs)
    if sink is None:
        result.messages.extend(msgs)
    else:
        sink(msgs)


def read_chatcontent_db(path: Path, owner_id: int | None, root: Path, reporter: Reporter,
                        recover: bool = False) -> list[Message] | None:
    """Đọc bảng ChatContent của một DB hội thoại (Android và iOS dùng cùng schema).

    Trả về None nếu file không phải DB hội thoại (để không tính vào số hội thoại).
    recover=True: thêm các tin nhắn đã xóa/đã sửa phục hồi từ WAL và vùng trống.
    """
    conv_id = conversation_id_from_filename(path)
    src = relative_source(path, root)

    def make(vals, status: str = "", origin: str = "", note: str = "") -> Message:
        sender, ts, content, local_path, binnet = vals
        sid = to_int(sender)
        summary, detail = binnet_views(binnet)
        return Message(
            sender_id=sid, conversation_id=conv_id, receiver_id=resolve_receiver(sid, conv_id, owner_id),
            timestamp_ms=ts_to_ms(ts), content=to_text(content), local_path=to_text(local_path),
            binnet=summary, binnet_detail=detail,
            binnet_raw=bytes(binnet) if isinstance(binnet, (bytes, bytearray)) and binnet else None,
            source_file=src, account_id=owner_id, status=status, origin=origin, note=note,
        )

    try:
        with SQLiteSource(path) as db:
            if not db.has_table("ChatContent"):
                reporter.log(f"Bỏ qua {path.name}: không có bảng ChatContent")
                return None
            if recover:
                # Phục hồi cần đối chiếu với toàn bộ dòng hiện hành: giữ bảng (chỉ khi người dùng bật phục hồi).
                # Chưa đổi dòng thô ở đây: convert_rows giải phóng bảng, phải phục hồi xong mới được đổi.
                table = load_table(db, "ChatContent", CHATCONTENT_COLUMNS)
                out = []
            else:
                # Mặc định: đọc theo từng lô, bảng thô không bao giờ nằm trọn trong RAM.
                out, table = read_table_messages(db, "ChatContent", CHATCONTENT_COLUMNS, make)
    except SQLiteReadError as exc:
        reporter.log(f"Lỗi đọc {path.name}: {exc}")
        return None

    if recover:
        recovered = recovered_messages(path, table, "TimeStamp", reporter, make, "MsgContent", CHATCONTENT_LABELS)
        out.extend(convert_rows(table.live_rows, table.pick, make))
        out.extend(recovered)
    return out


MAX_WORKERS = 2          # mỗi luồng giữ trọn một DB hội thoại + Message của nó: càng nhiều luồng đỉnh RAM càng cao
RAM_FOR_ONE_WORKER_MB = 2048   # trống dưới ngưỡng này thì chỉ đọc 1 DB tại một thời điểm


def available_ram_mb() -> int | None:
    """RAM còn trống (MB); None nếu không xác định được."""
    try:
        if os.name == "nt":
            import ctypes

            class _MemStatus(ctypes.Structure):
                _fields_ = [("dwLength", ctypes.c_ulong), ("dwMemoryLoad", ctypes.c_ulong),
                            ("ullTotalPhys", ctypes.c_ulonglong), ("ullAvailPhys", ctypes.c_ulonglong),
                            ("ullTotalPageFile", ctypes.c_ulonglong), ("ullAvailPageFile", ctypes.c_ulonglong),
                            ("ullTotalVirtual", ctypes.c_ulonglong), ("ullAvailVirtual", ctypes.c_ulonglong),
                            ("ullAvailExtendedVirtual", ctypes.c_ulonglong)]

            status = _MemStatus()
            status.dwLength = ctypes.sizeof(_MemStatus)
            if not ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(status)):
                return None
            return int(status.ullAvailPhys // (1024 * 1024))
        with open("/proc/meminfo", encoding="ascii", errors="ignore") as fd:
            for line in fd:
                if line.startswith("MemAvailable:"):
                    return int(line.split()[1]) // 1024
    except Exception:  # noqa: BLE001 - chỉ là tối ưu, không được làm hỏng phân tích
        return None
    return None


def worker_count(n_jobs: int) -> int:
    """Số luồng đọc DB: tự giảm khi máy ít RAM để không có nhiều DB lớn cùng chiếm bộ nhớ."""
    avail = available_ram_mb()
    limit = 1 if (avail is not None and avail < RAM_FOR_ONE_WORKER_MB) else MAX_WORKERS
    return max(1, min(limit, os.cpu_count() or 2, n_jobs))


def read_conversation_dbs(jobs: list[tuple[int | None, Path]], root: Path, reporter: Reporter,
                          recover: bool = False, sink=None) -> tuple[list[Message], int]:
    """Đọc song song nhiều DB hội thoại (I/O là chính nên thread phát huy hiệu quả).

    Kết quả giữ nguyên thứ tự `jobs` để đầu ra ổn định giữa các lần chạy.
    sink(messages): nếu có, mỗi hội thoại được đưa đi ngay (ghi xuống case DB) thay vì giữ trong RAM.
    """
    if not jobs:
        return [], 0
    results: list[list[Message] | None] = [None] * len(jobs)
    has_data = [False] * len(jobs)
    lock, done = threading.Lock(), 0
    workers = worker_count(len(jobs))

    def work(i: int) -> int:
        owner, path = jobs[i]
        msgs = read_chatcontent_db(path, owner, root, reporter, recover)
        if msgs is None:
            return i
        has_data[i] = True
        if sink is None:
            results[i] = msgs
        else:
            sink(msgs)          # ghi ngay, không giữ lại -> đỉnh RAM chỉ còn một hội thoại
        return i

    with ThreadPoolExecutor(max_workers=workers) as ex:
        for fut in as_completed([ex.submit(work, i) for i in range(len(jobs))]):
            fut.result()
            with lock:
                done += 1
                reporter.emit(round(done / len(jobs) * 100, 2))
                if done == 1 or done % 25 == 0 or done == len(jobs):
                    reporter.status(f"Đọc hội thoại: {done:,}/{len(jobs):,}")

    messages: list[Message] = []
    for r in results:
        if r is not None:
            messages.extend(r)
    return messages, sum(has_data)
