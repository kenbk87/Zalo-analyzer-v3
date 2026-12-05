"""Hàm dùng chung giữa Android và iOS (trước đây bị lặp ở nhiều file)."""
from __future__ import annotations

import json
import os
import re
import threading
from concurrent.futures import ThreadPoolExecutor, as_completed
from pathlib import Path

from zalo_analyzer.core.db.sqlite_reader import SQLiteReadError, SQLiteSource
from zalo_analyzer.core.models import Message
from zalo_analyzer.core.parsers.binnet import binnet_views
from zalo_analyzer.core.recovery.coverage import RecoveryCoverage
from zalo_analyzer.core.recovery.labels import describe
from zalo_analyzer.core.recovery.recover import recover_deleted
from zalo_analyzer.core.recovery.schema import discover_dropped_tables, recover_dropped_chatcontent, table_info_from_sql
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


PHONE_COLUMN_HINTS = ('phone', 'mobile', 'msisdn', 'dienthoai', 'dien_thoai', 'sdt', 'tel', 'cellphone',
                      'contactnumber', 'phone_no', 'phone_num')
# Tên cột có thể chứa số điện thoại: mỗi bản Zalo đặt tên khác nhau nên dò theo từ khóa thay vì cố định.
PHONE_UID_COLUMNS = ('uid', 'userid', 'user_id', 'zaloid', 'zalo_id', 'zalo_uid', 'id')
# Bảng có thể là danh bạ: chỉ các bảng này mới dò số điện thoại nằm trong cột có tên lạ
# (tránh nhặt số thoại trong nội dung tin nhắn).
PHONE_TABLE_HINTS = ('contact', 'friend', 'buddy', 'profile', 'user', 'phone', 'people', 'address', 'member')
PHONE_NAME_HINTS = ('displayname', 'display_name', 'dpn', 'nickname', 'fullname', 'full_name', 'zaloname',
                    'name', 'alias')
_NOT_PHONE_COLUMNS = ('time', 'date', 'stamp', 'birth', 'created', 'updated', 'last', 'id', 'read', 'seen')
_PHONE_SHAPE = re.compile(r'^\+?[\d\s.\-()]{8,22}$')


def normalize_phone(value) -> str:
    '''Số điện thoại đã cắt khoảng trắng; bỏ giá trị rỗng/không phải số (schema một số bản ghi 'null').'''
    text = to_text(value).strip()
    return '' if text.lower() in ('', 'null', 'none', '-', '0') else text


def looks_like_phone(value) -> bool:
    '''Chuỗi trông như số điện thoại: 9-15 chữ số, có thể kèm +, khoảng trắng, dấu chấm, gạch nối.

    Dùng cho cột không có tên gợi ý. Yêu cầu bắt đầu bằng 0, + hoặc 84 nên loại được mốc thời gian
    (13 chữ số bắt đầu bằng 1) và id Zalo.
    '''
    text = to_text(value).strip()
    if not text or len(text) > 24 or not _PHONE_SHAPE.match(text):
        return False
    digits = ''.join(ch for ch in text if ch.isdigit())
    if not 9 <= len(digits) <= 15:
        return False
    if text.startswith('+'):
        return True
    return digits.startswith('0') or (digits.startswith('84') and len(digits) >= 11)


def _phones_in_json(value) -> list[str]:
    '''Số điện thoại nằm trong một cột JSON (metadata/hồ sơ): khóa kiểu phone/number/mobile.

    Chỉ nhận giá trị đúng dạng số điện thoại nên không nhặt nhầm id/timestamp trong JSON.
    '''
    text = to_text(value).strip()
    if len(text) < 8 or len(text) > 50_000 or text[0] not in '{[':
        return []
    try:
        data = json.loads(text)
    except (ValueError, TypeError):
        return []
    keys = (*PHONE_COLUMN_HINTS, 'number', 'phonenumber', 'phone_number', 'value')
    out: list[str] = []

    def walk(node, depth: int = 0) -> None:
        if depth > 8:            # JSON lồng quá sâu: bỏ qua để không tràn ngăn xếp
            return
        if isinstance(node, dict):
            for key, item in node.items():
                low = str(key).lower()
                if any(hint in low for hint in keys):
                    phone = normalize_phone(item)
                    if looks_like_phone(phone):
                        out.append(phone)
                walk(item, depth + 1)
        elif isinstance(node, (list, tuple)):
            for item in node:
                walk(item, depth + 1)

    try:
        walk(data)
    except RecursionError:
        return []
    return out


def _uid_column(columns: list[str]) -> str | None:
    '''Cột định danh tài khoản: ưu tiên tên quen thuộc, sau đó tới *uid / *id (friendId, senderUid...).'''
    lower = {c.lower(): c for c in columns}
    for name in PHONE_UID_COLUMNS:
        if name in lower:
            return lower[name]
    for low, col in lower.items():
        if low.endswith('uid') or low.endswith('id'):
            return col
    return None


def _phone_columns(columns: list[str]) -> list[str]:
    return [c for c in columns if any(hint in c.lower() for hint in PHONE_COLUMN_HINTS)]


def phone_column(db: SQLiteSource, table: str) -> tuple[str, str] | None:
    '''(cột uid, cột số điện thoại) của bảng; None nếu bảng không có cột số điện thoại.'''
    try:
        cols = db.columns(table)
    except (SQLiteReadError, ValueError):
        return None
    uid, phones = _uid_column(cols), _phone_columns(cols)
    return (uid, phones[0]) if uid and phones else None


def read_phones(db: SQLiteSource, table: str, reporter: Reporter, label: str) -> list[tuple]:
    '''[(uid, số điện thoại)] đọc từ bảng nếu bảng có cột số điện thoại (bản Zalo khác nhau đặt tên khác).'''
    try:
        cols = db.columns(table)
    except (SQLiteReadError, ValueError):
        return []
    uid, phones = _uid_column(cols), _phone_columns(cols)
    if not uid or not phones:
        return []
    select = ', '.join(f'"{c}"' for c in (uid, *phones))
    sql = f'SELECT {select} FROM "{table}"'
    out: list[tuple] = []
    for row in safe_query(db, sql, reporter, label):
        out.extend((row[0], text) for text in map(normalize_phone, row[1:]) if text)
    return out


def _is_contact_table(name: str) -> bool:
    return any(hint in name.lower() for hint in PHONE_TABLE_HINTS)


def discover_phones(db: SQLiteSource, reporter: Reporter, preferred: tuple[str, ...] = ()) -> list[tuple]:
    '''[(uid, số điện thoại)] từ MỌI bảng của DB, không chỉ vài bảng cố định.

    Hai lớp: (1) cột có tên gợi ý (phone/mobile/sdt/...); (2) với bảng danh bạ, dò cả cột tên lạ nhưng
    giá trị trông như số điện thoại - một số bản Zalo đổi tên cột theo ngôn ngữ/phiên bản, hoặc để số
    trong tên hiển thị.
    '''
    try:
        tables = [t for t in db.tables() if not t.lower().startswith('sqlite_')]
    except (SQLiteReadError, ValueError) as exc:
        reporter.log(f'Không đọc được danh sách bảng: {exc}')
        return []
    order = {name.lower(): i for i, name in enumerate(preferred)}
    tables.sort(key=lambda t: (order.get(t.lower(), len(order)), t.lower()))
    out: list[tuple] = []
    for table in tables:
        try:
            cols = db.columns(table)
        except (SQLiteReadError, ValueError):
            continue
        uid = _uid_column(cols)
        if uid is None:
            continue
        named = _phone_columns(cols)
        contact_table = _is_contact_table(table)
        if named:
            select = ', '.join(f'"{c}"' for c in (uid, *named))
            for row in safe_query(db, f'SELECT {select} FROM "{table}"', reporter, f'điện thoại ({table})'):
                out.extend((row[0], text) for text in map(normalize_phone, row[1:]) if text)
                if contact_table:      # cột 'phone' có thể chứa JSON lồng số điện thoại
                    for value in row[1:]:
                        out.extend((row[0], phone) for phone in _phones_in_json(value))
        if not contact_table:
            continue
        select = ', '.join(f'"{c}"' for c in cols)
        for row in safe_query(db, f'SELECT {select} FROM "{table}"', reporter, f'số điện thoại ({table})'):
            uid_value = row[cols.index(uid)]
            uid_text = to_text(uid_value).strip()
            for col, value in zip(cols, row, strict=False):
                low = col.lower()
                if low == uid.lower() or any(hint in low for hint in _NOT_PHONE_COLUMNS):
                    continue
                text = normalize_phone(value)
                if text and text != uid_text:
                    if looks_like_phone(text):
                        out.append((uid_value, text))
                    else:
                        out.extend((uid_value, phone) for phone in _phones_in_json(value))
    return out


def _contact_layout(cols: list[str]) -> tuple[int, int | None, list[int]] | None:
    '''(chỉ số cột uid, cột tên, các cột điện thoại) nếu bảng có thể là danh bạ.'''
    uid = _uid_column(cols)
    if uid is None:
        return None
    lower = [c.lower() for c in cols]
    name_i = next((i for i, low in enumerate(lower) if any(h in low for h in PHONE_NAME_HINTS)), None)
    phone_i = [i for i, c in enumerate(cols) if any(h in c.lower() for h in PHONE_COLUMN_HINTS)]
    if name_i is None and not phone_i:
        return None
    return cols.index(uid), name_i, phone_i


def _collect_contacts(cols: list[str], rows: list, found: dict[int, tuple[str, str]]) -> None:
    '''Gom (uid, tên, số điện thoại) từ các dòng phục hồi; chỉ nhận khi có số hợp lý.'''
    layout = _contact_layout(cols)
    if layout is None:
        return
    uid_i, name_i, phone_i = layout
    for row in rows:
        values = row.values
        uid = to_int(values[uid_i]) if uid_i < len(values) else None
        if not uid:
            continue
        name = to_text(values[name_i]).strip() if name_i is not None and name_i < len(values) else ''
        phone = next((normalize_phone(values[i]) for i in phone_i
                      if i < len(values) and looks_like_phone(normalize_phone(values[i]))), '')
        if not phone:
            for i, value in enumerate(values):
                if i in (uid_i, name_i) or i >= len(cols):
                    continue
                text = normalize_phone(value)
                if text and looks_like_phone(text):
                    phone = text
                    break
        if phone and uid not in found:
            found[uid] = (name, phone)


def recover_contacts(path: Path, reporter: Reporter, max_rows: int = 200_000,
    coverage: RecoveryCoverage | None = None) -> list[tuple[int, str, str]]:
    '''[(uid, tên, số điện thoại)] của liên hệ đã bị xóa, phục hồi từ WAL / journal / vùng trống.

    Chỉ nhận bản ghi có uid hợp lệ và số điện thoại trông hợp lý, nên kết quả rác từ vùng chưa cấp phát
    (vốn không có schema) bị loại.
    '''
    if coverage is not None:
        coverage.scanned(str(path))
    try:
        if path.stat().st_size > 512 * 1024 * 1024:
            reporter.log(f'Bỏ qua phục hồi danh bạ {path.name}: file quá lớn')
            if coverage is not None:
                coverage.skipped_source(path.name, 'file danh bạ quá lớn')
            return []
        with SQLiteSource(path) as db:
            tables = [t for t in db.tables() if _is_contact_table(t)]
    except (OSError, SQLiteReadError, ValueError):
        return []
    found: dict[int, tuple[str, str]] = {}
    current = {t.lower() for t in tables}
    for table in tables:
        try:
            with SQLiteSource(path) as db:
                info, live = db.select_all(table)
                roots = {name.lower(): root for name, root in db.root_pages().items()}
            cols = [r[1] for r in info]
            layout = _contact_layout(cols)
            if layout is None or len(live) > max_rows:
                continue
            want = table.lower()
            others = {name: root for name, root in roots.items() if name != want}
            rows, stats = recover_deleted(
                path, info, None, live, reporter, key_column=cols[layout[0]],
                root_page=roots.get(want) if others else None, other_roots=others)
            if coverage is not None:
                coverage.add(stats, path.name)
        except Exception as exc:          # DB hỏng / bảng đổi schema giữa chừng: bỏ qua bảng này
            reporter.log(f'Không phục hồi được danh bạ {table}: {exc}')
            continue
        _collect_contacts(cols, rows, found)

    # Bảng danh bạ đã bị DROP: định nghĩa cũ còn trong sqlite_master/WAL/journal.
    dropped: list | None = None
    try:
        dropped = discover_dropped_tables(path)
    except Exception as exc:              # DB hỏng: không để mất phần đã phục hồi
        reporter.log(f'Không dò được bảng danh bạ đã xóa trong {path.name}: {exc}')
    for obj in dropped or []:
        if obj.name.lower() in current or not _is_contact_table(obj.name):
            continue
        dropped_info = table_info_from_sql(obj.sql)
        if not dropped_info:
            continue
        cols = [r[1] for r in dropped_info]
        layout = _contact_layout(cols)
        if layout is None:
            continue
        try:
            rows, stats = recover_deleted(path, dropped_info, None, [], reporter,
                                          key_column=cols[layout[0]])
        except Exception as exc:
            reporter.log(f'Không phục hồi được bảng danh bạ đã xóa {obj.name}: {exc}')
            continue
        for row in rows:
            row.origin = f"Bảng đã bị xóa '{obj.name}' ({obj.origin}); {row.origin}"
        stats.dropped_tables = 1
        if coverage is not None:
            coverage.add(stats, path.name)
        _collect_contacts(cols, rows, found)
        reporter.log(f"Phát hiện bảng danh bạ đã bị xóa '{obj.name}' trong {path.name}")
    if found:
        reporter.log(f'Phục hồi danh bạ {path.name}: {len(found):,} số điện thoại từ dữ liệu đã xóa')
    return [(uid, name, phone) for uid, (name, phone) in found.items()]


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


def recovered_messages(path: Path, table: TableData, ts_column: str, reporter: Reporter, make,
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
                          recover: bool = False, sink=None,
                          coverage: RecoveryCoverage | None = None
                         ) -> tuple[list[Message], int, int]:
    """Đọc song song nhiều DB hội thoại (I/O là chính nên thread phát huy hiệu quả).

    Trả về (tin nhắn, số hội thoại có dữ liệu, số tin đã đọc). Số tin tách riêng vì khi có
    sink danh sách tin nhắn không được giữ lại, mà người gọi vẫn cần biết có tin hay không.
    Kết quả giữ nguyên thứ tự `jobs` để đầu ra ổn định giữa các lần chạy.
    sink(messages): nếu có, mỗi hội thoại được đưa đi ngay (ghi xuống case DB) thay vì giữ trong RAM.
    """
    if not jobs:
        return [], 0, 0
    results: list[list[Message] | None] = [None] * len(jobs)
    has_data = [False] * len(jobs)
    counts = [0] * len(jobs)
    lock, done = threading.Lock(), 0
    workers = worker_count(len(jobs))

    def work(i: int) -> int:
        owner, path = jobs[i]
        msgs = read_chatcontent_db(path, owner, root, reporter, recover, coverage=coverage)
        if msgs is None:
            return i
        has_data[i] = True
        counts[i] = len(msgs)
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
    return messages, sum(has_data), sum(counts)
