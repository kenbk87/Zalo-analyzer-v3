"""Dò và phục hồi danh bạ/số điện thoại từ CSDL Zalo (dùng chung Android/iOS)."""
from __future__ import annotations

import json
import re
from pathlib import Path

from zalo_analyzer.core.db.sqlite_reader import SQLiteReadError, SQLiteSource
from zalo_analyzer.core.platforms.values import safe_query, to_int, to_text
from zalo_analyzer.core.recovery.coverage import RecoveryCoverage
from zalo_analyzer.core.recovery.recover import recover_deleted
from zalo_analyzer.core.recovery.schema import discover_dropped_tables, table_info_from_sql
from zalo_analyzer.core.reporter import Reporter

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

