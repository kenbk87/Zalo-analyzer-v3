"""Cơ sở dữ liệu kết quả (case DB) - SQLite.

Tiến trình phân tích ghi toàn bộ tin nhắn vào đây; giao diện chỉ đọc từng TRANG bằng SQL. Nhờ vậy:
  * giao diện không phải giữ/nhận hàng triệu đối tượng Python (không treo, ít RAM),
  * lọc / sắp xếp / phân trang do SQLite thực hiện (nhả GIL khi chạy),
  * đổi múi giờ chỉ là định dạng lại một trang (thời gian lưu dạng mili-giây UTC),
  * kết quả được lưu lại, có thể mở lại mà không cần phân tích lại.
Các cột *_l là bản chữ thường của cột văn bản để tìm kiếm không phân biệt hoa/thường (kể cả tiếng Việt).
"""
from __future__ import annotations

import contextlib
import hashlib
import io
import json
import mimetypes
import shutil
import sqlite3
import threading
import time
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path

import numpy as np
import pandas as pd

from zalo_analyzer.config.constants import APP_NAME, APP_VERSION, BINNET_DETAIL_LABEL, COLUMN_LABELS, OPTIONAL_COLUMNS
from zalo_analyzer.core.evidence.archive import ArchiveReader
from zalo_analyzer.core.evidence.manifest import CASE_SCHEMA_VERSION
from zalo_analyzer.core.models import AttachmentSource, ParseResult
from zalo_analyzer.core.parsers.binnet import dump_binnet
from zalo_analyzer.core.recovery.labels import LEGACY_STATUSES, STATUSES, matches, normalize
from zalo_analyzer.core.reporter import NULL_REPORTER, Reporter
from zalo_analyzer.core.services.attachments import direction_ids, resolve_attachment
from zalo_analyzer.core.services.calls import (
    call_type_label,
    format_duration,
    outcome_label,
    parse_call,
)
from zalo_analyzer.core.timeutil import format_ms, format_times, time_label


# --------------------------------------------------------------------------- #
# Tương thích phiên bản tệp hồ sơ (case DB)
# --------------------------------------------------------------------------- #
class CaseSchemaError(RuntimeError):
    """Hồ sơ do bản Zalo Analyzer mới hơn tạo ra: không đọc được an toàn."""

    def __init__(self, check: SchemaCheck):
        super().__init__(check.message)
        self.check = check


@dataclass(frozen=True)
class SchemaCheck:
    """So sánh ``store_schema`` trong tệp hồ sơ với phiên bản ứng dụng đang chạy."""

    found: int | None                      # phiên bản đọc được (None: tệp không ghi)
    expected: int = CASE_SCHEMA_VERSION
    state: str = "ok"                      # ok | older | missing | newer
    summary: str = ""                      # câu ngắn cho danh sách / panel chi tiết
    message: str = ""                      # câu đầy đủ cho hộp thoại và banner

    @property
    def blocking(self) -> bool:
        """True khi không nên đọc: tệp thuộc bản mới hơn nên bảng/cột có thể khác."""
        return self.state == "newer"

    @property
    def needs_upgrade(self) -> bool:
        """True khi tệp cũ hơn nhưng vẫn đọc được (chỉ có thể thiếu thông tin mới)."""
        return self.state in ("older", "missing")


def _read_store_schema(con: sqlite3.Connection) -> int | None:
    """Đọc ``store_schema`` từ bảng meta; None nếu tệp không ghi hoặc giá trị không phải số."""
    try:
        row = con.execute("SELECT value FROM meta WHERE key = 'store_schema'").fetchone()
    except sqlite3.Error:
        return None
    if not row:
        return None
    try:
        return int(json.loads(row[0]))
    except (TypeError, ValueError):
        return None


def _schema_check(found: int | None) -> SchemaCheck:
    expected = CASE_SCHEMA_VERSION
    if found == expected:
        return SchemaCheck(found=found)
    if found is None:
        return SchemaCheck(
            found=None, state="missing",
            summary=f"Không ghi phiên bản tệp (bản này dùng schema {expected})",
            message=("Tệp hồ sơ không ghi phiên bản lưu trữ. Vẫn đọc được, nhưng một số thông tin "
                     "mới có thể để trống. Ứng dụng giữ nguyên tệp, không tự sửa."))
    if found < expected:
        return SchemaCheck(
            found=found, state="older",
            summary=f"Tạo bởi bản cũ hơn (schema {found}/{expected})",
            message=(f"Hồ sơ được tạo bởi bản Zalo Analyzer cũ hơn (schema {found}; bản này dùng "
                     f"schema {expected}). Dữ liệu vẫn đọc được, nhưng một số thông tin mới có thể "
                     "để trống. Ứng dụng giữ nguyên tệp hồ sơ."))
    return SchemaCheck(
        found=found, state="newer",
        summary=f"Tạo bởi bản mới hơn (schema {found} > {expected})",
        message=(f"Hồ sơ được tạo bởi bản Zalo Analyzer mới hơn (schema {found}; bản này hiểu tới "
                 f"schema {expected}). Cập nhật ứng dụng rồi mở lại để tránh đọc sai dữ liệu."))


def check_case_schema(path: str | Path) -> SchemaCheck:
    """So sánh phiên bản tệp hồ sơ với ứng dụng mà không dựng CaseStore.

    Không kiểm tra tệp có phải case DB hay không (việc đó do CaseStore.meta() báo lỗi).
    """
    con = None
    try:
        con = sqlite3.connect(f"{Path(path).resolve().as_uri()}?mode=ro", uri=True)
        return _schema_check(_read_store_schema(con))
    finally:
        if con is not None:
            con.close()


KEYS = list(COLUMN_LABELS)                       # thứ tự hiển thị
TEXT_KEYS = [k for k in KEYS if k != "time"]
SHADOW = {"sender_name": "sender_name_l", "receiver_name": "receiver_name_l",
          "conversation_name": "conversation_name_l", "content": "content_l"}
SORTABLE = set(KEYS) | {"id"}
BATCH = 20_000
SUMMARY_LIMIT = 5000

_COLUMNS = ["id", "ts", "direction", "status", "note", "sender_name", "receiver_name", "content", "attachment",
            "attachment_ref", "attachment_path", "conversation_name", "sender_id", "conversation_id", "local_path",
            "binnet", "binnet_detail", "binnet_raw", "metadata", "origin", "source",
            "sender_name_l", "receiver_name_l", "conversation_name_l", "content_l"]
_DDL = """
CREATE TABLE messages (
  id INTEGER PRIMARY KEY, ts INTEGER, direction TEXT, status TEXT, note TEXT, sender_name TEXT, receiver_name TEXT,
  content TEXT, attachment TEXT, attachment_ref TEXT, attachment_path TEXT, conversation_name TEXT, sender_id TEXT,
  conversation_id TEXT, local_path TEXT, binnet TEXT, binnet_detail TEXT, binnet_raw BLOB, metadata TEXT, origin TEXT,
  source TEXT, sender_name_l TEXT, receiver_name_l TEXT, conversation_name_l TEXT, content_l TEXT);
CREATE TABLE meta (key TEXT PRIMARY KEY, value TEXT);
CREATE TABLE contacts (uid INTEGER PRIMARY KEY, name TEXT, phone TEXT, messages INTEGER, sent INTEGER,
                       last_ts INTEGER, source TEXT);
CREATE TABLE calls (msg_id INTEGER PRIMARY KEY, ts INTEGER, direction TEXT, peer_id TEXT, peer_name TEXT,
                    call_type TEXT, duration INTEGER, outcome TEXT, reason INTEGER, status TEXT, origin TEXT,
                    conversation_id TEXT, peer_name_l TEXT, call_type_l TEXT, outcome_l TEXT);
CREATE INDEX idx_contact_name ON contacts(name);
CREATE INDEX idx_calls_ts ON calls(ts);
CREATE TABLE sample_images (
  id INTEGER PRIMARY KEY AUTOINCREMENT, name TEXT NOT NULL, mime TEXT, size_bytes INTEGER,
  sha256 TEXT, added_at TEXT, data BLOB NOT NULL, thumb BLOB);
CREATE INDEX idx_sample_images_name ON sample_images(name);
CREATE TABLE web_storage (
  id INTEGER PRIMARY KEY, kind TEXT, origin TEXT, key TEXT, value TEXT, category TEXT,
  seq INTEGER, deleted INTEGER, source TEXT);
CREATE INDEX idx_web_storage_kind ON web_storage(kind);
CREATE INDEX idx_web_storage_key ON web_storage(key);
"""
_SAMPLE_DDL = """
CREATE TABLE IF NOT EXISTS sample_images (
  id INTEGER PRIMARY KEY AUTOINCREMENT, name TEXT NOT NULL, mime TEXT, size_bytes INTEGER,
  sha256 TEXT, added_at TEXT, data BLOB NOT NULL, thumb BLOB);
CREATE INDEX IF NOT EXISTS idx_sample_images_name ON sample_images(name);
"""
_WEB_DDL = """
CREATE TABLE IF NOT EXISTS web_storage (
  id INTEGER PRIMARY KEY, kind TEXT, origin TEXT, key TEXT, value TEXT, category TEXT,
  seq INTEGER, deleted INTEGER, source TEXT);
CREATE INDEX IF NOT EXISTS idx_web_storage_kind ON web_storage(kind);
"""
_WEB_INSERT = "INSERT INTO web_storage VALUES (?,?,?,?,?,?,?,?,?)"
_INSERT = f"INSERT INTO messages ({', '.join(_COLUMNS)}) VALUES ({', '.join('?' * len(_COLUMNS))})"
# Bảng tạm trên đĩa: nhận tin nhắn ngay khi phân tích, chưa cần tên hiển thị/đính kèm (chỉ biết sau khi xong).
_STAGE_DDL = """
CREATE TABLE _stage (
  seq INTEGER PRIMARY KEY, ts INTEGER, account_id INTEGER, status TEXT, note TEXT, sender_id INTEGER,
  receiver_id INTEGER, conversation_id INTEGER, content TEXT, local_path TEXT, binnet TEXT,
  binnet_detail TEXT, binnet_raw BLOB, metadata TEXT, origin TEXT, source TEXT);
"""
_STAGE_INSERT = "INSERT INTO _stage VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)"
_OPTIONAL_ATTR = {"status": "status", "note": "note", "local_path": "local_path", "binnet": "binnet",
                  "metadata": "metadata", "origin": "origin"}


@dataclass(frozen=True)
class Query:
    text: str = ""
    column: str | None = None        # khóa cột (vd. 'content'); None = mọi cột
    exact: bool = False
    status: str | None = None        # None = mọi tin; '*' = mọi tin phục hồi; hoặc đúng một trạng thái
    direction: str | None = None     # None = cả hai chiều; 'Gửi' = tin gửi đi; 'Nhận' = tin nhận
    sort_key: str | None = None      # None = thứ tự thời gian (cột id)
    ascending: bool = True

    def filter_key(self) -> tuple:
        return (self.text.strip(), self.column, self.exact, self.status, self.direction)


def _contact_rows(people: dict[int, list[int]], contacts: dict[int, str], phones: dict[int, str],
                  groups: set[int], owners: set[int]) -> list[tuple]:
    """Dòng bảng contacts: liên hệ có tin nhắn (và người chỉ có trong danh bạ), bỏ nhóm và tài khoản máy."""
    rows = []
    for uid, (msgs, sent, last) in people.items():
        if uid in owners:
            continue
        rows.append((uid, contacts.get(uid, ""), phones.get(uid, ""), msgs, sent, last or None,
                     "Danh bạ" if uid in contacts else "Tin nhắn"))
    for uid, nm in contacts.items():          # người có trong danh bạ nhưng chưa có tin nhắn nào
        if uid in groups or uid in owners or uid in people:
            continue
        rows.append((uid, nm, phones.get(uid, ""), 0, 0, None, "Danh bạ"))
    rows.sort(key=lambda r: (-r[3], -r[4], r[0]))
    return rows


# ===================================================================== ghi
class CaseWriter:
    """Ghi tin nhắn xuống case DB ngay trong lúc phân tích.

    Tin nhắn của mỗi hội thoại được đẩy vào bảng tạm `_stage` (nằm trên đĩa) rồi mới sắp xếp theo thời gian và
    ghi vào bảng `messages`. Nhờ vậy RAM không phải giữ toàn bộ tin nhắn của vụ việc; cách cũ (gom hết vào
    danh sách Message rồi mới ghi) làm máy hết RAM và Windows đóng tiến trình khi dữ liệu lớn.
    """

    def __init__(self, path: str | Path, reporter: Reporter = NULL_REPORTER):
        path = Path(path)
        path.parent.mkdir(parents=True, exist_ok=True)
        for suffix in ("", "-journal", "-wal", "-shm"):
            Path(str(path) + suffix).unlink(missing_ok=True)

        self.path, self.reporter = path, reporter
        self._lock = threading.Lock()
        self._seq = 0
        # Mật khẩu ảnh nén nguồn (nếu có): quyết định cách mở lại tệp đính kèm đã ghi trong meta.
        self.archive_password: str = ""
        self.con = sqlite3.connect(str(path), check_same_thread=False)
        self.con.execute("PRAGMA journal_mode=OFF")
        self.con.execute("PRAGMA synchronous=OFF")
        # File tạm để sắp xếp đặt ngay cạnh case DB: thư mục TEMP của Windows có thể bị chặn quyền,
        # khi đó SQLite báo "unable to open database file" giữa lúc ghi kết quả.
        temp_dir = str(path.parent.resolve()).replace("'", "''")
        with contextlib.suppress(sqlite3.Error):
            self.con.execute(f"PRAGMA temp_store_directory = '{temp_dir}'")
        self.con.execute("PRAGMA temp_store=FILE")      # sắp xếp bằng file tạm, không chiếm RAM
        self.con.executescript(_DDL)
        self.con.executescript(_STAGE_DDL)
        self.con.commit()

    def add(self, messages) -> None:
        """Nhận tin nhắn của một hội thoại (có thể gọi từ nhiều luồng đọc song song)."""
        with self._lock:
            for start in range(0, len(messages), BATCH):
                batch = []
                for m in messages[start:start + BATCH]:
                    self._seq += 1
                    batch.append((self._seq, m.timestamp_ms, m.account_id, m.status, m.note, m.sender_id,
                                  m.receiver_id, m.conversation_id, m.content, m.local_path, m.binnet,
                                  m.binnet_detail, m.binnet_raw, m.metadata, m.origin, m.source_file))
                self.con.executemany(_STAGE_INSERT, batch)
            self.con.commit()

    def finish(self, result: ParseResult, extra_meta: dict | None = None) -> dict:
        """Sắp xếp theo thời gian, ghi bảng `messages`, tạo chỉ mục rồi ghi metadata."""
        con, reporter = self.con, self.reporter
        contacts, phones = result.contacts, result.phones
        groups, owners = result.group_ids, {a.id for a in result.accounts}
        people: dict[int, list[int]] = {}    # uid -> [số tin trong hội thoại 1-1, số tin đã gửi, ts cuối]

        def name(i):
            return contacts.get(i, "") if i is not None else ""

        def sid(i):
            return "" if i is None else str(i)

        total = con.execute("SELECT COUNT(*) FROM _stage").fetchone()[0]
        flags = dict.fromkeys(OPTIONAL_COLUMNS, False)
        have_sources, files = bool(result.attachments), result.attachment_files
        att_total = att_found = 0
        first_ts = last_ts = None
        by_status: dict[str, int] = {}
        call_total = call_out = call_missed = 0
        conv: dict[tuple, list] = {}         # (conversation_id, tên) -> [số tin, ts đầu, ts cuối]
        stage_query = ("SELECT ts, account_id, status, note, sender_id, receiver_id, conversation_id, content,"
                       " local_path, binnet, binnet_detail, binnet_raw, metadata, origin, source"
                       " FROM _stage ORDER BY (ts IS NULL), ts, seq")
        try:
            cur = con.execute(stage_query)
        except sqlite3.OperationalError:
            # Không tạo được file tạm (thư mục tạm bị chặn/hết chỗ): sắp xếp trong RAM thay vì bỏ cả vụ việc.
            con.execute("PRAGMA temp_store=MEMORY")
            cur = con.execute(stage_query)
        written = 0
        last_note = [0.0]
        reporter.log(f"Đang sắp xếp {total:,} tin nhắn theo thời gian...")
        while True:
            chunk = cur.fetchmany(BATCH)
            if not chunk:
                break
            batch, call_batch = [], []
            for (ts, account_id, status, note, sender_id, receiver_id, conversation_id, content, local_path,
                 binnet, binnet_detail, binnet_raw, metadata, origin, source) in chunk:
                written += 1
                status, note = status or "", note or ""
                content, local_path = content or "", local_path or ""
                sn, rn, cn = name(sender_id), name(receiver_id), name(conversation_id)
                for key, value in (("status", status), ("note", note), ("local_path", local_path),
                                   ("binnet", binnet), ("metadata", metadata), ("origin", origin)):
                    if value and not flags[key]:
                        flags[key] = True
                direction = direction_ids(sender_id, account_id)
                call = parse_call(binnet_detail, binnet_raw)
                if call is not None:
                    outgoing = account_id is not None and sender_id == account_id
                    peer_id = conversation_id
                    if peer_id is None:
                        peer_id = receiver_id if outgoing else sender_id
                    call_total += 1
                    call_out += outgoing
                    call_missed += call.kind == "missed"
                    peer_name = cn or sn or rn
                    kind_label, result_label = call_type_label(call), outcome_label(call)
                    call_batch.append((written, ts, "out" if outgoing else "in", sid(peer_id), peer_name,
                                       kind_label, call.duration, result_label, call.reason, status, origin,
                                       sid(conversation_id), peer_name.lower(), kind_label.lower(), result_label.lower()))
                attachment, ref = resolve_attachment(local_path, files, have_sources, result.source_dir)
                att_path = None
                if ref is not None:
                    idx, rel = ref.split("\t", 1)
                    base = result.attachments[int(idx)].path
                    if base is not None:
                        att_path = base / rel
                if direction:
                    flags["direction"] = True
                if attachment:
                    flags["attachment"] = True
                    att_total += 1
                    att_found += ref is not None
                # Tổng hợp ngay trong lúc ghi: khỏi phải quét lại cả bảng bằng GROUP BY / MIN / MAX ở bước sau.
                if ts is not None:
                    first_ts = ts if first_ts is None else min(first_ts, ts)
                    last_ts = ts if last_ts is None else max(last_ts, ts)
                if status:
                    by_status[status] = by_status.get(status, 0) + 1
                row = conv.get((conversation_id, cn))
                if row is None:
                    conv[(conversation_id, cn)] = [1, ts, ts]
                else:
                    row[0] += 1
                    if ts is not None:
                        row[1] = ts if row[1] is None else min(row[1], ts)
                        row[2] = ts if row[2] is None else max(row[2], ts)
                # Thống kê danh bạ (nhóm không phải liên hệ nên bỏ qua; tên nhóm vẫn nằm trong `contacts`)
                if conversation_id is not None and conversation_id not in groups:
                    st = people.get(conversation_id)
                    if st is None:
                        people[conversation_id] = [1, 0, ts or 0]
                    else:
                        st[0] += 1
                        if ts is not None and ts > st[2]:
                            st[2] = ts
                if sender_id is not None and sender_id not in groups:
                    st = people.get(sender_id)
                    if st is None:
                        people[sender_id] = [0, 1, ts or 0]
                    else:
                        st[1] += 1
                        if ts is not None and ts > st[2]:
                            st[2] = ts
                batch.append((written, ts, direction, status, note, sn, rn, content, attachment, ref,
                              str(att_path) if att_path else None, cn,
                              sid(sender_id), sid(conversation_id), local_path, binnet, binnet_detail,
                              binnet_raw, metadata, origin, source,
                              sn.lower(), rn.lower(), cn.lower(), content.lower()))
            con.executemany(_INSERT, batch)
            if call_batch:
                con.executemany("INSERT OR REPLACE INTO calls VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)", call_batch)
            # 80 % cho phần ghi/sắp xếp, 20 % còn lại dành cho bước tạo chỉ mục (nặng nhưng có mốc rõ ràng)
            reporter.emit(round(min(written, total) / max(total, 1) * 80, 2))
            now = time.monotonic()
            if now - last_note[0] >= 0.5:
                last_note[0] = now
                reporter.status(f"Đang ghi {written:,}/{total:,} tin nhắn")
        cur.close()
        con.execute("DROP TABLE _stage")        # bảng tạm chỉ dùng để sắp xếp theo thời gian

        contact_rows = _contact_rows(people, contacts, phones, groups, owners)
        if contact_rows:
            con.executemany("INSERT OR REPLACE INTO contacts VALUES (?,?,?,?,?,?,?)", contact_rows)
        people.clear()
        reporter.emit(82)

        summary = [[cid, cname, row[0], row[1], row[2]]
                   for (cid, cname), row in sorted(conv.items(), key=lambda kv: -kv[1][0])[:SUMMARY_LIMIT]]
        first, last = first_ts, last_ts
        conv.clear()

        reporter.log("Đang tạo chỉ mục tra cứu (bước cuối, có thể mất vài phút với dữ liệu lớn)...")
        reporter.status(f"Đang tạo chỉ mục tra cứu cho {total:,} tin nhắn")
        con.execute("CREATE INDEX idx_conv ON messages(conversation_id)")
        reporter.emit(95)

        if result.web_storage:
            con.executemany(_WEB_INSERT, [
                (number, item.get("kind"), item.get("origin"), item.get("key"), item.get("value"),
                 item.get("category"), item.get("seq"), 1 if item.get("deleted") else 0, item.get("source"))
                for number, item in enumerate(result.web_storage, 1)])

        meta = {
            "schema": 1, "store_schema": CASE_SCHEMA_VERSION,
            "tool": f"{APP_NAME} {APP_VERSION}",
            "created_utc": datetime.now(UTC).isoformat(timespec="seconds"),
            "platform": result.platform, "source_dir": str(result.source_dir),
            "accounts": [{"id": a.id, "name": a.name} for a in result.accounts],
            "conversation_count": result.conversation_count, "contacts_count": len(result.contacts),
            "contacts_total": len(contact_rows),
            "call_total": call_total, "call_outgoing": call_out, "call_missed": call_missed,
            "message_count": total, "recovered_total": sum(by_status.values()),
            # Một khoá cho mỗi trạng thái trong từ vựng chung: thêm trạng thái mới chỉ cần khai báo ở labels.py
            **{f"recovered_{s.key}": by_status.get(s.label, 0) for s in STATUSES},
            "recovery": result.recovery,
            "web_storage_total": len(result.web_storage),
            "web_storage": result.web_storage_summary,
            "attachment_total": att_total, "attachment_found": att_found,
            "visible": [k for k in KEYS if k not in OPTIONAL_COLUMNS or flags[k]],
            "attachments": [{"label": a.label, "path": str(a.path) if a.path else None,
                             "archive": str(a.archive) if a.archive else None, "archive_prefix": a.archive_prefix}
                            for a in result.attachments],
            "summary": summary, "first_ts": first, "last_ts": last, "warnings": result.warnings,
            # Mật khẩu ảnh nén nguồn: có thì lúc xuất mới mở được tệp đính kèm nằm trong ảnh.
            "archive_password": self.archive_password,
        }
        meta.update(extra_meta or {})
        con.executemany("INSERT INTO meta VALUES (?,?)", [(k, json.dumps(v, ensure_ascii=False)) for k, v in meta.items()])
        con.commit()
        con.close()
        reporter.emit(100)              # chỉ báo 100% khi mọi bước (kể cả tạo chỉ mục) đã xong
        return meta


def write_case(path: str | Path, result: ParseResult, reporter: Reporter = NULL_REPORTER,
               extra_meta: dict | None = None, free_messages: bool = False) -> dict:
    """Ghi một ParseResult đã có sẵn toàn bộ tin nhắn ra case DB."""
    writer = CaseWriter(path, reporter)
    writer.add(result.messages)
    if free_messages:
        result.messages.clear()
    return writer.finish(result, extra_meta)


def update_meta(path: str | Path, values: dict) -> None:
    con = sqlite3.connect(path)
    con.executemany("INSERT OR REPLACE INTO meta VALUES (?,?)",
                    [(k, json.dumps(v, ensure_ascii=False)) for k, v in values.items()])
    con.commit()
    con.close()


def _upgrade_store_schema(con: sqlite3.Connection) -> SchemaCheck:
    """Bổ sung phần còn thiếu của tệp hồ sơ cũ rồi ghi lại phiên bản mới.

    Chỉ gọi khi tệp ĐÃ được mở để ghi (thêm ảnh mẫu, sửa thông tin hồ sơ): tệp
    bằng chứng chỉ đọc thì không bao giờ bị sửa. Mỗi lần CASE_SCHEMA_VERSION
    tăng, thêm bước bổ sung tương ứng vào đây.

    Trả về trạng thái SAU khi nâng cấp. Tệp của bản mới hơn giữ nguyên phiên
    bản của nó (không hạ cấp).
    """
    before = _read_store_schema(con)
    _ensure_sample_table(con)
    _ensure_web_storage(con)
    if before is not None and before < 4:
        _migrate_status_labels(con)
    if before is None or before < CASE_SCHEMA_VERSION:
        con.execute("INSERT OR REPLACE INTO meta VALUES ('store_schema', ?)",
                    (json.dumps(CASE_SCHEMA_VERSION),))
        con.commit()
    return _schema_check(_read_store_schema(con))


def _migrate_status_labels(con: sqlite3.Connection) -> None:
    """Schema 4: bỏ hai nhãn suy đoán "Đã gửi"/"Đã xem" (chỉ dựa vào tên cột), gộp về "Đổi thuộc tính"."""
    for old, new in LEGACY_STATUSES.items():
        con.execute("UPDATE messages SET status = ? WHERE status = ?", (new, old))
    counts = dict(con.execute("SELECT status, COUNT(*) FROM messages WHERE status != '' GROUP BY status"))
    meta = dict(con.execute("SELECT key, value FROM meta"))
    for status in STATUSES:
        meta[f"recovered_{status.key}"] = json.dumps(counts.get(status.label, 0))
    meta.pop("recovered_sent", None)
    meta.pop("recovered_seen", None)
    meta.pop("recovered_attr", None)
    meta["recovered_total"] = json.dumps(sum(counts.values()))
    con.executemany("INSERT OR REPLACE INTO meta VALUES (?,?)", list(meta.items()))
    con.commit()


def _ensure_web_storage(con: sqlite3.Connection) -> None:
    """Schema 5: bảng kho LevelDB (`web_storage`) cho hồ sơ cũ."""
    con.executescript(_WEB_DDL)


def _ensure_sample_table(con: sqlite3.Connection) -> None:
    """Tạo bảng ảnh mẫu và bổ sung cột thumb cho case DB cũ."""
    con.executescript(_SAMPLE_DDL)
    columns = {row[1].lower()
               for row in con.execute("PRAGMA table_info(sample_images)")}
    if "thumb" not in columns:
        con.execute("ALTER TABLE sample_images ADD COLUMN thumb BLOB")


def _make_thumb_png(data: bytes, size: int = 36) -> bytes:
    """Ảnh đại diện nhỏ, nhúng cùng case DB; lỗi ảnh thì trả về rỗng."""
    try:
        from PIL import Image, ImageOps
        with Image.open(io.BytesIO(data)) as src:
            src.draft("RGB", (size * 4, size * 4))
            img = ImageOps.exif_transpose(src).convert("RGBA")
            img.thumbnail((size, size))
            canvas = Image.new("RGBA", (size, size), (0, 0, 0, 0))
            canvas.paste(img, ((size - img.width) // 2, (size - img.height) // 2), img)
        out = io.BytesIO()
        canvas.save(out, "PNG")
        return out.getvalue()
    except Exception:  # noqa: BLE001 - ảnh hỏng vẫn cho lưu, chỉ thiếu ảnh đại diện
        return b""


def make_preview_png(data: bytes, max_width: int = 720,
                     max_height: int = 520) -> bytes:
    """PNG xem lớn cho panel chi tiết; giữ tỉ lệ, đủ nét ở kích thước hiển thị."""
    try:
        from PIL import Image, ImageOps
        with Image.open(io.BytesIO(data)) as src:
            src.draft("RGB", (max_width * 2, max_height * 2))
            img = ImageOps.exif_transpose(src).convert("RGBA")
            img.thumbnail((max_width, max_height))
        out = io.BytesIO()
        img.save(out, "PNG")
        return out.getvalue()
    except Exception:  # noqa: BLE001 - ảnh hỏng chỉ làm trống vùng xem lớn
        return b""


def add_sample_images(path: str | Path, files, added_at: str = "") -> list[dict]:
    """Sao chép ảnh mẫu vào case DB (BLOB) và trả về metadata của từng ảnh.

    Hồ sơ là một tệp duy nhất nên ảnh mẫu đi kèm khi sao chép/xuất gói và bị
    xóa cùng hồ sơ; không phụ thuộc đường dẫn ngoài. Lỗi đọc tệp được báo
    nguyên nhân để giao diện hiển thị, không làm hỏng case DB.
    """
    case_path = Path(path)
    if not case_path.is_file():
        raise FileNotFoundError("Không tìm thấy hồ sơ: " + str(case_path))
    stamp = added_at or datetime.now(UTC).isoformat(timespec="seconds")
    payload: list[tuple] = []
    for file in files:
        source = Path(file)
        if not source.is_file():
            raise FileNotFoundError("Không tìm thấy ảnh mẫu: " + str(source))
        data = source.read_bytes()
        if not data:
            raise ValueError("Ảnh mẫu rỗng: " + source.name)
        mime = mimetypes.guess_type(source.name)[0] or "application/octet-stream"
        payload.append((source.name, mime, len(data),
                        hashlib.sha256(data).hexdigest(), stamp, data,
                        _make_thumb_png(data)))
    if not payload:
        return []
    con = sqlite3.connect(str(case_path))
    try:
        _upgrade_store_schema(con)          # tệp cũ: bổ sung cột thiếu + ghi phiên bản mới
        entries = []
        for name, mime, size, digest, when, data, thumb in payload:
            cur = con.execute(
                "INSERT INTO sample_images (name, mime, size_bytes, sha256, added_at, data, thumb)"
                " VALUES (?, ?, ?, ?, ?, ?, ?)",
                (name, mime, size, digest, when, data, thumb))
            entries.append({"id": int(cur.lastrowid or 0), "name": name, "mime": mime,
                            "size_bytes": size, "sha256": digest, "added_at": when})
        con.commit()
        return entries
    finally:
        con.close()


def delete_sample_images(path: str | Path, image_ids) -> int:
    """Xóa các ảnh mẫu khỏi case DB; trả về số dòng đã xóa."""
    ids = [int(i) for i in image_ids]
    if not ids:
        return 0
    con = sqlite3.connect(str(Path(path)))
    try:
        _upgrade_store_schema(con)
        before = con.total_changes
        con.executemany("DELETE FROM sample_images WHERE id = ?", [(i,) for i in ids])
        con.commit()
        return con.total_changes - before
    finally:
        con.close()


def attachments_from_meta(meta: dict) -> list[AttachmentSource]:
    return [AttachmentSource(a["label"], Path(a["path"]) if a.get("path") else None,
                             Path(a["archive"]) if a.get("archive") else None, a.get("archive_prefix"))
            for a in meta.get("attachments", [])]


# ===================================================================== đọc
class CaseStore:
    """Kết nối chỉ-đọc. Mỗi luồng dùng một CaseStore riêng (sqlite3 không chia sẻ kết nối giữa các luồng)."""

    def __init__(self, path: str | Path):
        self.path = Path(path)
        self.con = sqlite3.connect(f"{self.path.resolve().as_uri()}?mode=ro", uri=True)
        self._meta: dict | None = None
        self._has_calls_table: bool | None = None
        # Tệp do bản mới hơn tạo ra có thể có bảng/cột khác: dừng ngay thay vì
        # trả về dữ liệu đọc sai hoặc lỗi SQL khó hiểu ở tầng giao diện.
        self.schema = _schema_check(_read_store_schema(self.con))
        if self.schema.blocking:
            self.con.close()
            raise CaseSchemaError(self.schema)

    def close(self) -> None:
        self.con.close()

    # -- metadata -------------------------------------------------------------------
    def meta(self) -> dict:
        if self._meta is None:
            try:
                rows = self.con.execute("SELECT key, value FROM meta").fetchall()
            except sqlite3.Error as exc:
                raise ValueError(f"Không phải file kết quả của {APP_NAME}: {exc}") from exc
            self._meta = {k: json.loads(v) for k, v in rows}
            if "sample_images" not in self._meta:
                images = self.sample_images()
                if images:
                    self._meta["sample_images"] = images
        return self._meta

    def sample_images(self) -> list[dict]:
        """Metadata ảnh mẫu (không nạp BLOB) để hiển thị và sao lưu."""
        try:
            rows = self.con.execute(
                "SELECT id, name, mime, size_bytes, sha256, added_at"
                " FROM sample_images ORDER BY id").fetchall()
        except sqlite3.Error:
            return []
        return [{"id": int(r[0]), "name": r[1] or "", "mime": r[2] or "",
                 "size_bytes": int(r[3] or 0), "sha256": r[4] or "",
                 "added_at": r[5] or ""} for r in rows]

    def sample_image_bytes(self, image_id: int) -> bytes | None:
        """Dữ liệu gốc của một ảnh mẫu, dùng khi cần xem/xuất ảnh."""
        try:
            row = self.con.execute(
                "SELECT data FROM sample_images WHERE id = ?",
                (int(image_id),)).fetchone()
        except sqlite3.Error:
            return None
        return bytes(row[0]) if row and row[0] is not None else None

    def sample_image_thumbnail(self, image_id: int) -> bytes | None:
        """PNG đại diện nhỏ của ảnh mẫu (tự tạo cho case DB cũ chưa có thumb)."""
        try:
            row = self.con.execute(
                "SELECT thumb, data FROM sample_images WHERE id = ?",
                (int(image_id),)).fetchone()
        except sqlite3.Error:
            try:
                row = self.con.execute(
                    "SELECT NULL, data FROM sample_images WHERE id = ?",
                    (int(image_id),)).fetchone()
            except sqlite3.Error:
                return None
        if not row:
            return None
        thumb, data = row
        if thumb:
            return bytes(thumb)
        if data:
            return _make_thumb_png(bytes(data)) or None
        return None

    def first_sample_image_bytes(self) -> bytes | None:
        """Dữ liệu gốc của ảnh mẫu đầu tiên; dùng để dựng ảnh xem lớn."""
        try:
            row = self.con.execute(
                "SELECT data FROM sample_images ORDER BY id LIMIT 1").fetchone()
        except sqlite3.Error:
            return None
        return bytes(row[0]) if row and row[0] is not None else None

    def first_sample_thumbnail(self) -> bytes | None:
        """Ảnh đại diện của mẫu đầu tiên; dùng cho cột Ảnh trong bảng hồ sơ."""
        try:
            row = self.con.execute(
                "SELECT thumb, data FROM sample_images ORDER BY id LIMIT 1").fetchone()
        except sqlite3.Error:
            try:
                row = self.con.execute(
                    "SELECT NULL, data FROM sample_images ORDER BY id LIMIT 1").fetchone()
            except sqlite3.Error:
                return None
        if not row:
            return None
        thumb, data = row
        if thumb:
            return bytes(thumb)
        if data:
            return _make_thumb_png(bytes(data)) or None
        return None

    def visible_keys(self) -> list[str]:
        vis = self.meta().get("visible", KEYS)
        return [k for k in KEYS if k in vis]

    def labels(self, tz_hours: float) -> list[str]:
        return [time_label(tz_hours) if k == "time" else COLUMN_LABELS[k] for k in self.visible_keys()]

    # -- truy vấn ---------------------------------------------------------------------
    def _where(self, q: Query, tz_hours: float) -> tuple[str, list]:
        clauses: list[str] = []
        params: list[object] = []
        text = q.text.strip()
        if text:
            if q.column is not None and q.column not in KEYS:
                raise ValueError(f"Cột không hợp lệ: {q.column}")
            if q.exact and q.column:
                clauses.append(f"{q.column} = ?")
                params.append(text)
            else:
                needle = text.lower()
                keys = [q.column] if q.column else ["time"] + [k for k in TEXT_KEYS if k in self.visible_keys()]
                parts = []
                for k in keys:
                    if k == "time":
                        expr = "strftime('%Y-%m-%d %H:%M:%S', ts / 1000 + ?, 'unixepoch')"
                        params.append(int(round(tz_hours * 3600)))
                    else:
                        expr = SHADOW.get(k) or f"lower({k})"
                    parts.append(f"instr({expr}, ?) > 0")
                    params.append(needle)
                clauses.append("(" + " OR ".join(parts) + ")")
        if q.status == "*":
            clauses.append("status != ''")
        elif q.status:
            # Nhãn cũ ("Đã gửi"/"Đã xem") vẫn phải khớp với lựa chọn "Đổi thuộc tính" của bộ lọc.
            options = matches(q.status)
            clauses.append("status IN (" + ", ".join("?" * len(options)) + ")")
            params.extend(options)
        if q.direction:
            clauses.append("direction = ?")
            params.append(q.direction)
        return (" WHERE " + " AND ".join(clauses)) if clauses else "", params

    @staticmethod
    def _order(q: Query) -> str:
        key = q.sort_key or "id"
        if key not in SORTABLE:
            raise ValueError(f"Không thể sắp xếp theo {key}")
        d = "ASC" if q.ascending else "DESC"
        if key == "id":
            return f" ORDER BY id {d}"
        if key == "time":
            return f" ORDER BY ts IS NULL, ts {d}, id"
        return f" ORDER BY {key} COLLATE NOCASE {d}, id"

    def count(self, q: Query, tz_hours: float) -> int:
        if not q.filter_key()[0] and not q.status and not q.direction:
            return int(self.meta()["message_count"])
        where, params = self._where(q, tz_hours)
        return self.con.execute(f"SELECT COUNT(*) FROM messages{where}", params).fetchone()[0]

    def _select_cols(self) -> list[str]:
        return ["id", "ts"] + [k for k in self.visible_keys() if k != "time"]

    def _display(self, rows: list[tuple], tz_hours: float) -> list[tuple[int, tuple[str, ...]]]:
        if not rows:
            return []
        times = format_times(np.array([np.nan if r[1] is None else r[1] for r in rows], dtype="float64"), tz_hours)
        keys = self.visible_keys()
        out = []
        for r, t in zip(rows, times, strict=False):
            vals = iter(r[2:])
            out.append((r[0], (str(r[0]), *[t if k == "time" else
                                          normalize(_s(next(vals))) if k == "status" else _s(next(vals))
                                          for k in keys])))
        return out

    # -- danh bạ ---------------------------------------------------------------------
    def _contact_columns(self) -> set[str]:
        try:
            return {r[1].lower() for r in self.con.execute("PRAGMA table_info(contacts)")}
        except sqlite3.Error:
            return set()

    def contacts(self, tz_hours: float = 0.0, text: str = "", limit: int | None = 20000,
                 raw: bool = False) -> list[tuple]:
        """[(uid, tên, điện thoại, số tin 1-1, số tin đã gửi, tin cuối, nguồn)] - nhiều tin trước.

        Case DB tạo bằng bản cũ (chưa có bảng contacts hoặc chưa có cột phone) vẫn đọc được: cột thiếu trả về "".
        `raw=True`: giữ số đếm dạng int (dùng khi xuất dữ liệu); mặc định định dạng "1,234" cho giao diện.
        """
        phone = "phone" if "phone" in self._contact_columns() else "NULL"
        sql = f"SELECT uid, name, {phone}, messages, sent, last_ts, source FROM contacts"
        params: list = []
        needle = text.strip().lower()
        if needle:
            sql += " WHERE lower(name) LIKE ? OR CAST(uid AS TEXT) LIKE ? OR lower(COALESCE(" + phone + ", '')) LIKE ?"
            params += [f"%{needle}%", f"%{needle}%", f"%{needle}%"]
        sql += " ORDER BY messages DESC, sent DESC, uid"
        if limit is not None:
            sql += " LIMIT ?"
            params.append(int(limit))
        try:
            rows = self.con.execute(sql, params).fetchall()
        except sqlite3.Error:
            return []
        if not rows:
            return []
        times = format_times(np.array([np.nan if r[5] is None else r[5] for r in rows], dtype="float64"), tz_hours)
        counts = (lambda n: int(n or 0)) if raw else (lambda n: f"{n or 0:,}")
        return [(str(r[0]), r[1] or "", r[2] or "", counts(r[3]), counts(r[4]), t, r[6] or "")
                for r, t in zip(rows, times, strict=False)]

    def contact_count(self) -> int:
        try:
            return int(self.con.execute("SELECT COUNT(*) FROM contacts").fetchone()[0])
        except sqlite3.Error:
            return 0

    def _call_rows_for(self, uid: str | int) -> list[tuple]:
        """[(msg_id, ts, direction, loại, thời lượng, kết quả, trạng thái, nguồn)] của MỘT liên hệ."""
        uid_s = str(uid)
        if self._has_calls():
            try:
                return self.con.execute(
                    "SELECT msg_id, ts, direction, call_type, duration, outcome, status, origin"
                    " FROM calls WHERE CAST(peer_id AS TEXT) = ? OR CAST(conversation_id AS TEXT) = ?"
                    " ORDER BY ts IS NULL, ts DESC, msg_id DESC", (uid_s, uid_s)).fetchall()
            except sqlite3.Error:
                return []
        try:
            rows = self.con.execute(
                "SELECT id, ts, sender_id, conversation_id, binnet_detail, status, origin FROM messages"
                " WHERE binnet_detail LIKE '%recommened.calltime%'"
                " OR binnet_detail LIKE '%recommened.misscall%'"
                " OR binnet_detail LIKE '%recommened.groupcall%'").fetchall()
        except sqlite3.Error:
            return []
        accounts = {str(a.get("id")) for a in self.meta().get("accounts", []) if isinstance(a, dict)}
        out = []
        for msg_id, ts, sender_id, conversation_id, detail, status, origin in rows:
            call = parse_call(detail)
            if call is None:
                continue
            peer_id = conversation_id if conversation_id is not None else sender_id
            if str(peer_id) != uid_s:
                continue
            outgoing = str(sender_id) in accounts
            out.append((msg_id, ts, "out" if outgoing else "in", call_type_label(call), call.duration,
                        outcome_label(call), status, origin))
        return out

    def contact_profile(self, uid: str | int, tz_hours: float = 0.0) -> dict | None:
        """Thông tin 360° của một liên hệ: định danh + đếm tin/cuộc gọi + mốc đầu/cuối.

        Tin nhắn và cuộc gọi là hai loại sự kiện tách biệt: bản ghi cuộc gọi (BinNet) không bị đếm hai lần.
        Case DB cũ chưa có bảng calls vẫn lấy được cuộc gọi từ BinNet của messages.
        """
        uid_s = str(uid)
        phone = "phone" if "phone" in self._contact_columns() else "NULL"
        try:
            row = self.con.execute(
                f"SELECT uid, name, {phone}, messages, sent, last_ts, source FROM contacts"
                " WHERE CAST(uid AS TEXT) = ?", (uid_s,)).fetchone()
        except sqlite3.Error:
            return None
        if row is None:
            return None
        call_filter = (" AND COALESCE(binnet_detail, '') NOT LIKE '%recommened.calltime%'"
                       " AND COALESCE(binnet_detail, '') NOT LIKE '%recommened.misscall%'"
                       " AND COALESCE(binnet_detail, '') NOT LIKE '%recommened.groupcall%'")
        try:
            stats = self.con.execute(
                "SELECT COUNT(*), COALESCE(SUM(CASE WHEN direction = 'Gửi' THEN 1 ELSE 0 END), 0),"
                " COALESCE(SUM(CASE WHEN COALESCE(attachment, '') != '' THEN 1 ELSE 0 END), 0),"
                " MIN(ts), MAX(ts) FROM messages"
                " WHERE CAST(conversation_id AS TEXT) = ?" + call_filter, (uid_s,)).fetchone()
        except sqlite3.Error:
            stats = (0, 0, 0, None, None)
        calls = self._call_rows_for(uid_s)
        call_ts = [r[1] for r in calls if r[1] is not None]
        stamps = [t for t in (stats[3], stats[4], min(call_ts) if call_ts else None,
                              max(call_ts) if call_ts else None) if t is not None]
        first_ts = min(stamps) if stamps else None
        last_ts = max(stamps) if stamps else None
        messages, sent = int(stats[0] or 0), int(stats[1] or 0)
        return {
            "uid": uid_s, "name": row[1] or "", "phone": row[2] or "", "source": row[6] or "",
            "messages": messages, "sent": sent, "received": max(0, messages - sent),
            "attachments": int(stats[2] or 0), "calls": len(calls),
            "calls_out": sum(1 for r in calls if r[2] == "out"),
            "calls_missed": sum(1 for r in calls if r[5] == "Nhỡ"),
            "duration": sum(int(r[4] or 0) for r in calls),
            "first_ts": first_ts, "last_ts": last_ts,
            "first": format_ms(first_ts, tz_hours), "last": format_ms(last_ts, tz_hours),
        }

    def contact_timeline(self, uid: str | int, tz_hours: float = 0.0, kind: str = "all",
                         from_ts: int | None = None, to_ts: int | None = None,
                         limit: int | None = 5000) -> list[dict]:
        """Dòng thời gian hợp nhất của một liên hệ, mới nhất trước.

        kind: all | message | attachment | call. Mỗi sự kiện có đủ trường hiển thị và `id` để mở chi tiết.
        """
        if kind not in ("all", "message", "attachment", "call"):
            raise ValueError(f"Loại sự kiện không hợp lệ: {kind}")
        uid_s = str(uid)
        events: list[dict] = []
        call_filter = (" AND COALESCE(binnet_detail, '') NOT LIKE '%recommened.calltime%'"
                       " AND COALESCE(binnet_detail, '') NOT LIKE '%recommened.misscall%'"
                       " AND COALESCE(binnet_detail, '') NOT LIKE '%recommened.groupcall%'")
        if kind in ("all", "message", "attachment"):
            sql = ("SELECT id, ts, direction, content, attachment, status, origin FROM messages"
                   " WHERE CAST(conversation_id AS TEXT) = ?" + call_filter)
            params: list = [uid_s]
            if kind == "attachment":
                sql += " AND COALESCE(attachment, '') != ''"
            if from_ts is not None:
                sql += " AND ts >= ?"
                params.append(int(from_ts))
            if to_ts is not None:
                sql += " AND ts <= ?"
                params.append(int(to_ts))
            sql += " ORDER BY ts IS NULL, ts DESC, id DESC"
            if limit is not None:
                sql += " LIMIT ?"
                params.append(int(limit))
            try:
                rows = self.con.execute(sql, params).fetchall()
            except sqlite3.Error:
                rows = []
            for msg_id, ts, direction, content, attachment, status, origin in rows:
                title = (content or "").strip()
                if not title:
                    title = "(tệp đính kèm)" if attachment else "(tin nhắn trống)"
                detail = []
                if attachment:
                    detail.append(f"Tệp: {attachment}")
                if status:
                    detail.append(f"Trạng thái: {normalize(status)}")
                label = ("Tệp đính kèm" if (kind == "attachment" or
                                           (attachment and not (content or "").strip())) else "Tin nhắn")
                events.append({
                    "ts": ts, "time": format_ms(ts, tz_hours), "kind": "message", "kind_label": label,
                    "direction": direction or "", "title": title, "detail": " • ".join(detail),
                    "source": origin or "", "id": msg_id, "attachment": attachment or "",
                })
        if kind in ("all", "call"):
            for msg_id, ts, direction, call_type, duration, outcome, status, origin in self._call_rows_for(uid_s):
                if (from_ts is not None or to_ts is not None) and ts is None:
                    continue
                if from_ts is not None and ts < from_ts:
                    continue
                if to_ts is not None and ts > to_ts:
                    continue
                call_detail = f"Thời lượng: {format_duration(duration)}"
                if status:
                    call_detail += f" • Trạng thái: {normalize(status)}"
                events.append({
                    "ts": ts, "time": format_ms(ts, tz_hours), "kind": "call", "kind_label": "Cuộc gọi",
                    "direction": "Gọi đi" if direction == "out" else "Gọi đến",
                    "title": f"{call_type or 'Không rõ'} • {outcome or 'Không rõ'}",
                    "detail": call_detail, "source": origin or "", "id": msg_id,
                })
        events.sort(key=lambda e: (e["ts"] is not None, e["ts"] or 0, e["id"] or 0), reverse=True)
        return events if limit is None else events[:limit]

    # -- lịch sử cuộc gọi -------------------------------------------------------------
    def _has_calls(self) -> bool:
        if self._has_calls_table is None:
            try:
                self._has_calls_table = self.con.execute(
                    "SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = 'calls'").fetchone() is not None
            except sqlite3.Error:
                self._has_calls_table = False
        return self._has_calls_table

    def call_count(self) -> int:
        """Số cuộc gọi. Case DB cũ chưa có bảng calls vẫn đếm được từ cột BinNet - tham số."""
        if self._has_calls():
            try:
                return int(self.con.execute("SELECT COUNT(*) FROM calls").fetchone()[0])
            except sqlite3.Error:
                return 0
        try:
            return int(self.con.execute(
                "SELECT COUNT(*) FROM messages WHERE binnet_detail LIKE '%recommened.calltime%'"
                " OR binnet_detail LIKE '%recommened.misscall%'"
                " OR binnet_detail LIKE '%recommened.groupcall%'").fetchone()[0])
        except sqlite3.Error:
            return 0

    def calls(self, tz_hours: float = 0.0, text: str = "", limit: int | None = 5000) -> list[tuple[str, ...]]:
        """[(msg_id, thời gian, hướng, tên, Zalo ID, loại, thời lượng, kết quả, nguồn)] - mới nhất trước.

        Case DB cũ (chưa có bảng calls) được đọc trực tiếp từ messages để không phải phân tích lại ảnh.
        """
        needle = text.strip().lower()
        if self._has_calls():
            sql = ("SELECT msg_id, ts, direction, peer_name, peer_id, call_type, duration, outcome, status, origin"
                   " FROM calls")
            params: list = []
            if needle:
                sql += (" WHERE COALESCE(peer_name_l, '') LIKE ? OR COALESCE(peer_id, '') LIKE ?"
                        " OR COALESCE(call_type_l, '') LIKE ? OR COALESCE(outcome_l, '') LIKE ?")
                params += [f"%{needle}%"] * 4
            sql += " ORDER BY ts IS NULL, ts DESC, msg_id DESC"
            if limit is not None:
                sql += " LIMIT ?"
                params.append(int(limit))
            try:
                rows = self.con.execute(sql, params).fetchall()
            except sqlite3.Error:
                return []
            raw = [(r[0], r[1], "Gọi đi" if r[2] == "out" else "Gọi đến", r[3] or "", r[4] or "",
                    r[5] or "", r[6], r[7] or "", r[9] or ("Phục hồi: " + r[8] if r[8] else "DB"))
                   for r in rows]
        else:
            raw = self._calls_from_messages(needle, limit)
        if not raw:
            return []
        times = format_times(np.array([np.nan if r[1] is None else r[1] for r in raw], dtype="float64"), tz_hours)
        return [(str(r[0]), t, r[2], r[3], r[4], r[5], format_duration(r[6]), r[7], r[8])
                for r, t in zip(raw, times, strict=False)]

    def _calls_from_messages(self, needle: str, limit: int | None) -> list[tuple]:
        """Dự phòng cho case DB tạo trước khi có bảng calls: đọc thẳng binnet_detail của messages."""
        try:
            rows = self.con.execute(
                "SELECT id, ts, sender_id, conversation_id, sender_name, conversation_name, binnet_detail, status, origin"
                " FROM messages WHERE binnet_detail LIKE '%recommened.calltime%'"
                " OR binnet_detail LIKE '%recommened.misscall%'"
                " OR binnet_detail LIKE '%recommened.groupcall%'"
                " ORDER BY ts IS NULL, ts DESC, id DESC").fetchall()
        except sqlite3.Error:
            return []
        accounts = {str(a.get("id")) for a in self.meta().get("accounts", []) if isinstance(a, dict)}
        out = []
        for msg_id, ts, sender_id, conversation_id, sender_name, conversation_name, detail, status, origin in rows:
            call = parse_call(detail)
            if call is None:
                continue
            outgoing = str(sender_id) in accounts
            peer_id = conversation_id if conversation_id is not None else sender_id
            row = (str(msg_id), ts, "Gọi đi" if outgoing else "Gọi đến", conversation_name or sender_name or "",
                   "" if peer_id is None else str(peer_id), call_type_label(call), call.duration, outcome_label(call),
                   origin or ("Phục hồi: " + normalize(status) if status else "DB"))
            if needle and not any(needle in str(value).lower() for value in row[2:9]):
                continue
            out.append(row)
        return out if limit is None else out[:limit]

    def page(self, q: Query, offset: int, limit: int, tz_hours: float) -> list[tuple[int, tuple[str, ...]]]:
        where, params = self._where(q, tz_hours)
        sql = f"SELECT {', '.join(self._select_cols())} FROM messages{where}{self._order(q)} LIMIT ? OFFSET ?"
        return self._display(self.con.execute(sql, [*params, limit, offset]).fetchall(), tz_hours)

    def rows(self, ids: list[int], tz_hours: float) -> list[dict[str, str]]:
        if not ids:
            return []
        marks = ",".join("?" * len(ids))
        sql = f"SELECT {', '.join(self._select_cols())} FROM messages WHERE id IN ({marks}) ORDER BY id"
        labels = ["STT", *self.labels(tz_hours)]
        return [dict(zip(labels, vals, strict=False)) for _id, vals in self._display(self.con.execute(sql, ids).fetchall(), tz_hours)]

    def row(self, row_id: int, tz_hours: float) -> dict[str, str]:
        """Một dòng đầy đủ, kèm các thông tin chỉ hiện ở hộp thoại chi tiết: tham số BinNet, vị trí file đính kèm
        trong ảnh, cấu trúc TLV + hex của BinNet gốc."""
        found = self.rows([row_id], tz_hours)
        if not found:
            return {}
        row = found[0]
        raw, detail, ref = self.con.execute(
            "SELECT binnet_raw, binnet_detail, attachment_ref FROM messages WHERE id = ?", (row_id,)).fetchone()
        if detail:
            row[BINNET_DETAIL_LABEL] = detail
        if ref:
            idx, rel = ref.split("\t", 1)
            label = self.meta()["attachments"][int(idx)]["label"]
            row["File đính kèm - vị trí trong ảnh"] = f"{label}/{rel}"
        if raw:
            row["BinNet gốc (cấu trúc và hex)"] = dump_binnet(raw)
        return row

    def attachment_ref(self, row_id: int) -> tuple[int, str] | None:
        """(chỉ số nguồn đính kèm, đường dẫn tương đối) nếu file có trong ảnh."""
        r = self.con.execute("SELECT attachment_ref FROM messages WHERE id = ?", (row_id,)).fetchone()
        if not r or not r[0]:
            return None
        idx, rel = r[0].split("\t", 1)
        return int(idx), rel

    def extract_attachment(self, row_id: int, dest_dir: str | Path) -> Path | None:
        """Trích đúng một tệp đính kèm ra `dest_dir` để xem bằng ứng dụng ngoài.

        Tệp được đặt tên theo id bản ghi nên không dùng tên gốc làm đường dẫn, tránh ghi đè
        hoặc thoát khỏi thư mục đích; trả None khi tin không có tệp hoặc tệp không có trong ảnh.
        """
        ref = self.attachment_ref(row_id)
        if ref is None:
            return None
        idx, rel = ref
        sources = attachments_from_meta(self.meta())
        if not (0 <= idx < len(sources)):
            return None
        src = sources[idx]
        suffix = Path(rel).suffix.lower()[:16]
        dest = Path(dest_dir) / f"{int(row_id)}_{idx}{suffix}"
        if dest.is_file() and dest.stat().st_size:
            return dest
        dest.parent.mkdir(parents=True, exist_ok=True)
        try:
            if src.path is not None:
                base = src.path.resolve()
                candidate = (src.path / rel).resolve()
                candidate.relative_to(base)          # chặn đường dẫn thoát khỏi thư mục nguồn
                if not candidate.is_file():
                    return None
                shutil.copyfile(candidate, dest)
            elif src.archive is not None:
                member = rel
                if src.archive_prefix:
                    member = src.archive_prefix.rstrip("/") + "/" + rel
                if not ArchiveReader(src.archive).extract_member(member, dest):
                    return None
            else:
                return None
        except (OSError, ValueError):
            return None
        return dest if dest.is_file() else None

    def _has_column(self, table: str, column: str) -> bool:
        """Cột có tồn tại trong bảng không (hồ sơ cũ thiếu cột mới, KHÔNG tự sửa tệp bằng chứng)."""
        key = (table.lower(), column.lower())
        cached = self.__dict__.setdefault("_columns_cache", {})
        if key not in cached:
            try:
                cached[key] = any(str(row[1]).lower() == column.lower()
                                  for row in self.con.execute(f'PRAGMA table_info("{table}")'))
            except sqlite3.Error:
                cached[key] = False
        return bool(cached[key])

    def attachment_ref_pairs(self) -> list[tuple[int, str]]:
        """Mọi cặp (chỉ số nguồn đính kèm, đường dẫn tương đối) mà tin nhắn trỏ tới (để sao chép đúng tệp)."""
        out: list[tuple[int, str]] = []
        for (ref,) in self.con.execute(
                "SELECT attachment_ref FROM messages WHERE COALESCE(attachment_ref, '') != ''"):
            idx, sep, rel = str(ref).partition("\t")
            if not sep or not rel:
                continue
            try:
                out.append((int(idx), rel))
            except ValueError:
                continue
        return out

    def attachment_refs(self, ids: list[int]) -> dict[int, tuple[int, str]]:
        """{id: (chỉ số nguồn, đường dẫn tương đối)} cho các tin có tệp đính kèm trong ảnh (dùng tạo ảnh thu nhỏ)."""
        if not ids:
            return {}
        marks = ",".join("?" * len(ids))
        out = {}
        for row_id, ref in self.con.execute(
                f"SELECT id, attachment_ref FROM messages WHERE id IN ({marks}) AND attachment_ref IS NOT NULL", ids):
            idx, rel = ref.split("\t", 1)
            out[row_id] = (int(idx), rel)
        return out

    def attachment_links(self) -> list[str | None]:
        """Theo thứ tự id: đường dẫn tương đối tới file trong thư mục xuất (Attachments/<nhãn>/<đường dẫn>).

        Khớp TỪNG DÒNG với `to_dataframe` / `rows_in_pages` (cùng thứ tự id) nhờ đọc kèm id: trước đây hai
        danh sách chỉ khớp khi mọi dòng đều có tệp đính kèm.
        """
        labels = [a["label"] for a in self.meta().get("attachments", [])]
        links: dict[int, str] = {}
        for row_id, ref in self.con.execute("SELECT id, attachment_ref FROM messages WHERE attachment_ref IS NOT NULL"):
            idx, rel = ref.split("\t", 1)
            links[row_id] = f"Attachments/{labels[int(idx)]}/{rel}"
        return [links.get(row_id) for (row_id,) in self.con.execute("SELECT id FROM messages ORDER BY id")]

    def attachment_files(self) -> list[str]:
        """Đường dẫn THẬT của tệp đính kèm mà từng tin nhắn đã đối chiếu được (bỏ qua dòng không có).

        Dùng khi xuất: sao chép đúng tệp của từng tin thay vì cả thư mục media - với Zalo PC (tên tệp là mã
        băm) và với ảnh điện thoại có nhiều thư mục media trùng tên tệp, đây là cách duy nhất chắc chắn đúng.
        """
        # Hồ sơ ghi bằng bản cũ chưa có cột `attachment_path` (không tự sửa tệp bằng chứng khi chỉ đọc):
        # đọc cột nào có, thiếu thì đoán lại theo tên tệp trong từng nguồn đính kèm.
        paths = [row[0] for row in self.con.execute(
            "SELECT attachment_path FROM messages WHERE COALESCE(attachment_path, '') != ''")] \
            if self._has_column("messages", "attachment_path") else []
        if paths:
            return paths
        sources = attachments_from_meta(self.meta())
        wanted = {row[0].lower() for row in self.con.execute(
            "SELECT attachment FROM messages WHERE COALESCE(attachment, '') != ''")}
        out: list[str] = []
        for src in sources:
            if src.path is not None and src.path.is_dir():
                out.extend(str(p) for p in src.path.rglob("*") if p.is_file() and p.name.lower() in wanted)
        return out

    # -- xuất toàn bộ ----------------------------------------------------------------------
    def to_dataframe(self, tz_hours: float) -> pd.DataFrame:
        keys = self.visible_keys()
        cols = ["id", "ts"] + [k for k in keys if k != "time"]
        df = pd.read_sql_query(f"SELECT {', '.join(cols)} FROM messages ORDER BY id", self.con)
        out = pd.DataFrame(index=pd.RangeIndex(1, len(df) + 1, name="STT"))
        ts = df["ts"].to_numpy(dtype="float64", na_value=np.nan) if hasattr(df["ts"], "to_numpy") else df["ts"]
        for k in keys:
            label = time_label(tz_hours) if k == "time" else COLUMN_LABELS[k]
            out[label] = format_times(ts, tz_hours) if k == "time" else df[k].fillna("").to_numpy(dtype=object)
        return out


def _s(v) -> str:
    return "" if v is None else str(v)
