"""Đọc bảng tin nhắn, đổi sang Message và nối phần phục hồi (dùng chung Android/iOS/Desktop)."""
from __future__ import annotations

from pathlib import Path

from zalo_analyzer.core.db.sqlite_reader import SQLiteReadError, SQLiteSource
from zalo_analyzer.core.models import Message
from zalo_analyzer.core.parsers.binnet import binnet_views
from zalo_analyzer.core.platforms.values import (
    conversation_id_from_filename,
    relative_source,
    resolve_receiver,
    to_int,
    to_text,
    ts_to_ms,
)
from zalo_analyzer.core.recovery.coverage import RecoveryCoverage
from zalo_analyzer.core.recovery.labels import describe
from zalo_analyzer.core.recovery.recover import recover_deleted
from zalo_analyzer.core.recovery.schema import (
    recover_dropped_chatcontent,
)
from zalo_analyzer.core.reporter import Reporter

CHATCONTENT_COLUMNS = ["SenderId", "TimeStamp", "MsgContent", "LocalPath", "BinNet"]
CHATCONTENT_LABELS = {"SenderId": "Người gửi", "TimeStamp": "Thời gian", "MsgContent": "Nội dung",
                      "LocalPath": "Đường dẫn", "BinNet": "BinNet"}

class TableData:
    """Nội dung hiện tại của một bảng (TẤT CẢ các cột) + cách chọn ra các cột cần để dựng Message."""

    def __init__(self, info: list[tuple], live_rows: list[tuple], wanted: list[str], name: str = "",
                 root_page: int | None = None, other_roots: dict[str, int] | None = None):
        self.info = info
        self.name = name
        self.root_page = root_page                  # trang gốc b-tree (None với bảng đã bị DROP)
        self.other_roots = other_roots or {}        # trang gốc các bảng khác: khung WAL của chúng không phải của bảng này
        self.columns = [r[1] for r in info]
        self.live_rows = live_rows                       # (rowid, *tất cả cột)
        low = [c.lower() for c in self.columns]
        self.wanted_idx = [low.index(w.lower()) if w.lower() in low else None for w in wanted]

    def pick(self, full: tuple) -> tuple:
        """Từ toàn bộ cột -> giá trị các cột `wanted` (cột không tồn tại -> None)."""
        return tuple(full[i] if i is not None and i < len(full) else None for i in self.wanted_idx)


def load_table(db: SQLiteSource, table: str, wanted: list[str]) -> TableData:
    info, rows = db.select_all(table)
    roots = {name.lower(): root for name, root in db.root_pages().items()}
    want = table.lower()
    others = {name: root for name, root in roots.items() if name != want}
    # DB chỉ có một bảng: không có trang của bảng khác để lẫn, khỏi đi cây b-tree (đỡ đọc thêm cả file).
    return TableData(info, rows, wanted, root_page=roots.get(want) if others else None,
                     other_roots=others)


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
    out: list = []
    for start in range(0, len(rows), _CONVERT_BATCH):
        chunk = rows[start:start + _CONVERT_BATCH]
        # dòng thô đã đổi xong: ghi None vào chỗ cũ để nhả bộ nhớ ngay
        rows[start:start + len(chunk)] = [None] * len(chunk)   # type: ignore[list-item]
        out.extend(make(pick(r[1:])) for r in chunk)
    return out


def recovered_messages(path: Path, table: TableData, ts_column: str | None, reporter: Reporter, make,
                       content_col: str, labels: dict[str, str],
                       coverage: RecoveryCoverage | None = None) -> list[Message]:
    """Phục hồi tin nhắn đã xóa/sửa của một bảng và đổi sang Message bằng hàm `make(vals, status, origin, note)`."""
    try:
        rows, stats = recover_deleted(path, table.info, ts_column, table.live_rows, reporter,
                                      root_page=table.root_page, other_roots=table.other_roots)
        if coverage is not None:
            coverage.add(stats, path.name)
    except Exception as exc:  # lỗi phục hồi không được làm hỏng phần phân tích chính
        reporter.log(f"Không phục hồi được dữ liệu từ {path.name}: {exc}")
        if coverage is not None:
            coverage.skipped_source(path.name, f"lỗi phục hồi: {exc}")
        return []
    out = []
    for r in rows:
        status, note = describe(r.kind, r.rowid, table.columns, r.values, r.live, r.changed, content_col, labels)
        note = f"{note} (độ tin cậy: {getattr(r, 'confidence', 1.0):.2f})"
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
                        recover: bool = False,
                        coverage: RecoveryCoverage | None = None) -> list[Message] | None:
    """Đọc bảng ChatContent của một DB hội thoại (Android và iOS dùng cùng schema).

    Trả về None nếu file không phải DB hội thoại (để không tính vào số hội thoại).
    recover=True: thêm các tin nhắn đã xóa/đã sửa phục hồi từ WAL và vùng trống.
    """
    conv_id = conversation_id_from_filename(path)
    src = relative_source(path, root)
    if coverage is not None:
        coverage.scanned(str(path))

    def make(vals, status: str = "", origin: str = "", note: str = "") -> Message:
        sender, ts, content, local_path, binnet = vals
        sid = to_int(sender)
        summary, detail = binnet_views(binnet)
        return Message(
            sender_id=sid, conversation_id=conv_id, receiver_id=resolve_receiver(sid, conv_id, owner_id),
            timestamp_ms=ts_to_ms(ts), content=to_text(content), local_path=to_text(local_path),
            binnet=summary, binnet_detail=detail,
            binnet_raw=(bytes(binnet) if isinstance(binnet, (bytes, bytearray, memoryview)) and binnet else None),
            source_file=src, account_id=owner_id, status=status, origin=origin, note=note,
        )

    has_chat = False
    try:
        with SQLiteSource(path) as db:
            has_chat = db.has_table("ChatContent")
            if not has_chat:
                if not recover:
                    reporter.log(f"Bỏ qua {path.name}: không có bảng ChatContent")
                    if coverage is not None:
                        coverage.skipped_source(src, "không có bảng ChatContent")
                    return None
            elif recover:
                # Phục hồi cần đối chiếu với toàn bộ dòng hiện hành: giữ bảng (chỉ khi người dùng bật phục hồi).
                # Chưa đổi dòng thô ở đây: convert_rows giải phóng bảng, phải phục hồi xong mới được đổi.
                table = load_table(db, "ChatContent", CHATCONTENT_COLUMNS)
                out = []
            else:
                # Mặc định: đọc theo từng lô, bảng thô không bao giờ nằm trọn trong RAM.
                out, table = read_table_messages(db, "ChatContent", CHATCONTENT_COLUMNS, make)
    except SQLiteReadError as exc:
        reporter.log(f"Lỗi đọc {path.name}: {exc}")
        if coverage is not None:
            coverage.skipped_source(src, f"lỗi đọc: {exc}")
        return None

    if not has_chat:
        # Bảng đã bị DROP: dựng lại schema từ sqlite_master cũ, rồi phục hồi các dòng còn dấu.
        rows, stats, info = recover_dropped_chatcontent(path, reporter)
        if info is None:
            reporter.log(f"Bỏ qua {path.name}: không có bảng ChatContent và không tìm thấy định nghĩa cũ")
            if coverage is not None:
                coverage.skipped_source(src, "không có bảng ChatContent hoặc định nghĩa cũ")
            return None
        if coverage is not None:
            coverage.add(stats, src)
        table = TableData(info, [], CHATCONTENT_COLUMNS, "ChatContent (đã bị xóa)")
        out = []
        for r in rows:
            status, note = describe(r.kind, r.rowid, table.columns, r.values, r.live, r.changed,
                                    "MsgContent", CHATCONTENT_LABELS)
            note = (note + " " if note else "") + (
                "Bảng ChatContent đã bị xóa khỏi schema hiện hành; dòng này phục hồi từ định nghĩa bảng cũ.")
            out.append(make(table.pick(r.values), status, r.origin, note))
        reporter.log(f"Phục hồi bảng ChatContent đã bị xóa trong {path.name}: {len(out):,} bản ghi")
        return out

    if recover:
        recovered = recovered_messages(path, table, "TimeStamp", reporter, make, "MsgContent",
                                       CHATCONTENT_LABELS, coverage=coverage)
        out.extend(convert_rows(table.live_rows, table.pick, make))
        out.extend(recovered)
    return out
