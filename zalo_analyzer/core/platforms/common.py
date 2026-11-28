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

    def __init__(self, info: list[tuple], live_rows: list[tuple], wanted: list[str]):
        self.info = info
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


def read_chatcontent_db(path: Path, owner_id: int | None, root: Path, reporter: Reporter,
                        recover: bool = False) -> list[Message] | None:
    """Đọc bảng ChatContent của một DB hội thoại (Android và iOS dùng cùng schema).

    Trả về None nếu file không phải DB hội thoại (để không tính vào số hội thoại).
    recover=True: thêm các tin nhắn đã xóa/đã sửa phục hồi từ WAL và vùng trống.
    """
    conv_id = conversation_id_from_filename(path)
    try:
        with SQLiteSource(path) as db:
            if not db.has_table("ChatContent"):
                reporter.log(f"Bỏ qua {path.name}: không có bảng ChatContent")
                return None
            table = load_table(db, "ChatContent", CHATCONTENT_COLUMNS)
    except SQLiteReadError as exc:
        reporter.log(f"Lỗi đọc {path.name}: {exc}")
        return None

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

    # Phục hồi TRƯỚC khi đổi dòng thô: bộ phục hồi cần toàn bộ live_rows để đối chiếu với dữ liệu còn sống.
    recovered = (recovered_messages(path, table, "TimeStamp", reporter, make, "MsgContent", CHATCONTENT_LABELS)
                 if recover else [])
    out = convert_rows(table.live_rows, table.pick, make)
    out.extend(recovered)
    return out


MAX_WORKERS = 3          # 8 luồng × (bảng thô + Message) đẩy đỉnh bộ nhớ lên vài GB với dữ liệu lớn


def read_conversation_dbs(jobs: list[tuple[int | None, Path]], root: Path,
                          reporter: Reporter, recover: bool = False) -> tuple[list[Message], int]:
    """Đọc song song nhiều DB hội thoại (I/O là chính nên thread phát huy hiệu quả).

    Kết quả giữ nguyên thứ tự `jobs` để đầu ra ổn định giữa các lần chạy.
    """
    if not jobs:
        return [], 0
    results: list[list[Message] | None] = [None] * len(jobs)
    lock, done = threading.Lock(), 0
    workers = max(1, min(MAX_WORKERS, os.cpu_count() or 2, len(jobs)))

    def work(i: int) -> int:
        owner, path = jobs[i]
        results[i] = read_chatcontent_db(path, owner, root, reporter, recover)
        return i

    with ThreadPoolExecutor(max_workers=workers) as ex:
        for fut in as_completed([ex.submit(work, i) for i in range(len(jobs))]):
            fut.result()
            with lock:
                done += 1
                reporter.progress(round(done / len(jobs) * 100, 2))

    messages: list[Message] = []
    convs = 0
    for r in results:
        if r is not None:
            messages.extend(r)
            convs += 1
    return messages, convs
