"""Phân tích dữ liệu Zalo Desktop (Windows/macOS — thư mục ZaloData).

Cấu trúc đã kiểm chứng trên bản Zalo PC hiện hành:
  ZaloData/Database/_production/<UID>/Core/Message/<hội thoại>.db   (nhóm: g<ID nhóm>.db)

Các DB hội thoại là SQLCipher 4 với khóa là UIN 32 ký tự; cột nội dung (`message`)
lại bị XOR với chính UIN. Parser này giải mã bản sao trong thư mục tạm (không đụng
vào vật chứng), giải XOR rồi đưa dòng dữ liệu vào mô hình Message chung để dùng
nguyên quy trình tạo hồ sơ, tra cứu và xuất báo cáo.

Khóa UIN là bí mật mở được toàn bộ tài khoản: chỉ nhận qua tham số, không ghi log,
không lưu vào case DB.
"""
from __future__ import annotations

import json
import os
import re
import sqlite3
import tempfile
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path

from zalo_analyzer.config.constants import DESKTOP_MEDIA_ROOTS
from zalo_analyzer.core.db.sqlite_reader import SQLiteReadError, SQLiteSource
from zalo_analyzer.core.evidence.fs_index import FsIndex
from zalo_analyzer.core.evidence.sqlcipher import prepare_plain
from zalo_analyzer.core.models import Account, AttachmentSource, Message, ParseResult
from zalo_analyzer.core.platforms.base import ParserError, ZaloParser
from zalo_analyzer.core.platforms.contacts import normalize_phone
from zalo_analyzer.core.platforms.tables import convert_rows, emit_messages, load_table, recovered_messages
from zalo_analyzer.core.platforms.values import relative_source, to_int, to_text, ts_to_ms
from zalo_analyzer.core.recovery.coverage import RecoveryCoverage

# Tên cột thay đổi theo phiên bản Zalo PC; so khớp sau khi bỏ ký tự không phải chữ/số.
_CONTENT_COLUMNS = ("message", "msgcontent", "content", "text", "body", "payload", "msg")
# `sendDttm`/`localDttm`/`serverTime` là tên cột của Zalo PC hiện hành; `originTs` có trong bảng
# nhưng phần lớn bản ghi để trống nên phải xếp sau.
_TS_COLUMNS = ("senddttm", "localdttm", "servertime", "ts", "timestamp", "msgtime", "sendtime",
               "createtime", "createdat", "clienttime", "time", "date")
_SENDER_COLUMNS = ("fromuid", "senderid", "sender", "fromid", "from", "srcuid", "useridfrom")
_RECEIVER_COLUMNS = ("touid", "receiverid", "receiver", "toid", "to", "dstuid", "useridto")
_DIRECTION_COLUMNS = ("direction", "issent", "fromme", "issend", "outgoing")
_ID_COLUMNS = ("msgid", "messageid", "msgidstr", "idstr", "id")
# Tên người gửi do Zalo lưu kèm tin (`dName`); chỉ dùng khi danh bạ chưa có tên.
_NAME_COLUMNS = ("dname", "sendername", "fromname", "displayname")
# Cột đường dẫn tệp trên máy của Zalo PC (một số bản lưu sẵn đường dẫn ảnh/tệp đính kèm).
_LOCAL_PATH_COLUMNS = ("localpath", "filepath", "fileurl", "thumbpath", "attachment")
# Dòng Zalo PC tự sinh khi có người thu hồi tin: nội dung gốc đã bị xóa khỏi CSDL, chỉ còn thông báo này.
_RECALL_NOTICE = "[Tin nhắn đã được thu hồi]"
_TABLE_HINTS = ("message", "chat", "msg")
_SENT_VALUES = {"1", "out", "sent", "send", "outgoing", "true", "yes"}
_RECEIVED_VALUES = {"0", "in", "received", "receive", "incoming", "false", "no"}


def _norm(name: str) -> str:
    return re.sub(r"[^a-z0-9]", "", str(name).lower())


def _has_production(root: Path) -> bool:
    return any((root / name / "_production").is_dir() for name in ("Database", "database"))


def _production_dir(root: Path) -> Path:
    for name in ("Database", "database"):
        if (root / name / "_production").is_dir():
            return root / name / "_production"
    raise ParserError("Thư mục ZaloData không có Database/_production")


def local_desktop_root(base: str | Path) -> Path | None:
    """Dò nhanh (không quét cả thư mục) thư mục ZaloData quanh đường dẫn người dùng chọn."""
    base = Path(base)
    candidates = [base, *list(base.parents)[:3]]
    if base.name.lower() == "database":
        candidates.insert(0, base.parent)
    if base.name.lower() == "_production":
        candidates.insert(0, base.parent.parent)
    for cand in candidates:
        if _has_production(cand):
            return cand
    try:
        for child in base.iterdir():
            if not child.is_dir():
                continue
            if _has_production(child):
                return child
            for sub in child.iterdir():
                if sub.is_dir() and _has_production(sub):
                    return sub
    except OSError:
        return None
    return None


def desktop_root(index: FsIndex, base: Path) -> Path | None:
    """Thư mục ZaloData chứa Database/_production, dò từ thư mục người dùng chọn hoặc từ chỉ mục ảnh."""
    quick = local_desktop_root(base)
    if quick is not None:
        return quick
    base = Path(base)
    candidates = [base, *list(base.parents)[:3]]
    if base.name.lower() == "database":
        candidates.insert(0, base.parent)
    if base.name.lower() == "_production":
        candidates.insert(0, base.parent.parent)
    for cand in candidates:
        if _has_production(cand):
            return cand
    for prod in index.dirs_ending("_production"):
        if prod.parent.name.lower() == "database" and _has_production(prod.parent.parent):
            return prod.parent.parent
    for message_dir in index.dirs_ending("core/message"):
        if len(message_dir.parents) >= 5:
            cand = message_dir.parents[4]
            if _has_production(cand):
                return cand
    return None


def xor_with_key(text: str, key: str) -> str:
    """Giải XOR nội dung tin nhắn bằng khóa UIN.

    Zalo (JavaScript) XOR theo từng **đơn vị mã UTF-16**, không theo ký tự: emoji là cặp surrogate
    nên mỗi nửa bị XOR riêng. Vì vậy phải tách ký tự thành đơn vị UTF-16 trước khi XOR, nếu XOR
    theo code point thì mọi emoji sẽ thành ký tự lạ trong vùng private use.
    """
    if not text or not key:
        return text
    units = text.encode("utf-16-le", "surrogatepass")
    mask = [ord(ch) for ch in key]
    out = bytearray(len(units))
    for i in range(0, len(units), 2):
        unit = units[i] | (units[i + 1] << 8)
        unit ^= mask[(i // 2) % len(mask)] & 0xFFFF
        out[i] = unit & 0xFF
        out[i + 1] = unit >> 8
    return bytes(out).decode("utf-16-le", "replace")


def _printable_ratio(text: str) -> float:
    if not text:
        return 1.0
    good = sum(1 for ch in text if ch.isprintable() or ch in "\r\n\t")
    return good / len(text)


def unescape_content(raw: str) -> str:
    """Bỏ lớp escape JSON mà Zalo PC dùng cho cột `message` (""\u0018A]Q..."" -> ký tự thật)."""
    text = raw.strip()
    if len(text) < 2 or text[0] != '"' or text[-1] != '"':
        return raw
    try:
        value = json.loads(text)
    except ValueError:
        return raw
    return value if isinstance(value, str) else raw


def _looks_json(text: str) -> bool:
    """Bản giải XOR là JSON hợp lệ mà Zalo lưu (`"chuỗi"`, `{...}`, `[...]`)."""
    stripped = text.lstrip()
    if not stripped or stripped[0] not in ('"', "{", "["):
        return False
    try:
        json.loads(stripped)
    except ValueError:
        return False
    return True


def _json_text(value: str) -> str:
    """Bóc lớp JSON của nội dung đã giải: chuỗi -> chuỗi, đối tượng -> JSON gọn một dòng."""
    text = value.strip()
    if not text or text[0] not in '"[{':
        return value
    try:
        inner = json.loads(text)
    except ValueError:
        return value
    if isinstance(inner, str):
        return inner
    if isinstance(inner, (dict, list)):
        return json.dumps(inner, ensure_ascii=False, separators=(",", ":"))
    return value


def decode_content(raw: str, key: str) -> str:
    """Giải nội dung Zalo Desktop: bỏ escape JSON rồi XOR bằng UIN (một số bản tắt lớp XOR)."""
    if not raw:
        return raw
    text = unescape_content(raw)
    if key:
        decoded = xor_with_key(text, key)
        # Tin ngắn (vài chữ) có thể giải ra chuỗi toàn ký tự in được, cùng tỉ lệ với bản mã, nên
        # không thể chỉ so tỉ lệ: nội dung Zalo lưu luôn là JSON chuỗi/đối tượng nên phải mở đầu
        # bằng `"`, `{` hoặc `[`. Dấu hiệu này tách được bản đã giải với bản mã còn nguyên.
        if _looks_json(decoded) or _printable_ratio(decoded) > _printable_ratio(text):
            text = decoded
    return _json_text(text)



# Tin Zalo PC lưu dạng JSON thay cho chữ: nhãn dán, cuộc gọi, liên kết, danh thiếp, vị trí, ảnh…
_CALL_KINDS = {"recommened.calltime": "call", "recommened.misscall": "missed",
               "recommened.groupcall": "group"}
_CALL_TYPES = {0: "thoại", 1: "video"}


def _payload_object(text: str) -> dict | None:
    # PROBE
    """Đối tượng JSON của một tin không phải văn bản thường (None nếu không phải)."""
    if not text.startswith("{"):
        return None
    try:
        obj = json.loads(text)
    except ValueError:
        return None
    return obj if isinstance(obj, dict) else None


def _payload_params(obj: dict) -> dict:
    """`params` của tin: Zalo lưu lúc là chuỗi JSON, lúc là đối tượng."""
    params = obj.get("params")
    if isinstance(params, str):
        try:
            params = json.loads(params)
        except ValueError:
            return {}
    return params if isinstance(params, dict) else {}


def _duration_text(seconds: int) -> str:
    if seconds <= 0:
        return ""
    hours, rest = divmod(seconds, 3600)
    minutes, secs = divmod(rest, 60)
    return f"{hours}:{minutes:02d}:{secs:02d}" if hours else f"{minutes}:{secs:02d}"


def _call_label(action: str, params: dict) -> str:
    kind = _CALL_KINDS.get(action, "call")
    call_type = to_int(params.get("calltype"))
    name = _CALL_TYPES.get(call_type if call_type is not None else -1, "thoại")
    if kind == "missed":
        return f"Cuộc gọi {name} nhỡ"
    group = " nhóm" if kind == "group" else ""
    length = _duration_text(max(0, to_int(params.get("duration")) or 0))
    return f"Cuộc gọi {name}{group}" + (f" · {length}" if length else "")


def _call_detail(action: str, params: dict) -> str:
    """Tham số dạng `key=value` để bảng calls dùng lại bộ đọc cuộc gọi của BinNet."""
    parts = [action]
    for key in ("calltype", "duration", "reason"):
        value = to_int(params.get(key))
        if value is not None:
            parts.append(f"{key}={value}")
    return " ".join(parts)


def _size_text(size: int | None) -> str:
    if not size or size <= 0:
        return ""
    if size >= 1024 * 1024:
        return f"{size / (1024 * 1024):.1f} MB"
    if size >= 1024:
        return f"{size / 1024:.0f} KB"
    return f"{size} B"


def _display_phone(value) -> str:
    """Số điện thoại trong danh bạ Zalo ("84372...") -> dạng quốc tế dễ đọc."""
    text = normalize_phone(value)
    digits = "".join(ch for ch in text if ch.isdigit())
    if text.startswith("+") or not digits:
        return text
    if digits.startswith("84") and len(digits) >= 11:
        return "+" + digits
    if digits.startswith("0") and len(digits) >= 9:
        return "+84" + digits[1:]
    return text


def _msg_id(obj: dict) -> str:
    """Khóa của tin: Zalo PC có bản để ngoài (`msgId`), có bản lồng trong `params`."""
    for holder in (obj, obj.get("params")):
        value = holder.get("msgId") if isinstance(holder, dict) else None
        text = to_text(value).strip()
        if text and text not in ("0", "None"):
            return text
    return ""


def attachment_key(obj: dict, params: dict) -> str:
    """Khóa nhận diện tệp của tin: `msgId` (số, tăng dần theo hội thoại) hoặc mã băm 32 ký tự.

    Thư mục đính kèm của Zalo PC mang chính khóa này trong tên, nhờ đó nối được tin nhắn (đã giải mã) với
    tệp trên đĩa dù tên tệp là mã băm của URL. `cliMsgId` là mã do máy gửi tự đặt, KHÔNG dùng để đối chiếu.
    """
    for value in (_msg_id(obj), params.get("thumbId"), obj.get("id")):
        text = to_text(value).strip()
        if text and (text.isdigit() or (len(text) == 32 and all(c in "0123456789abcdef" for c in text.lower()))):
            return text
    return ""


def describe_payload(text: str) -> tuple[str, str, str, str]:
    """(nội dung đọc được, tham số cuộc gọi, JSON gốc, khóa tệp đính kèm) cho tin dạng JSON.

    Nội dung gốc vẫn được giữ ở cột metadata để đối chiếu khi giám định, còn cột hiển thị
    đổi thành câu chữ (nhãn dán, cuộc gọi kèm thời lượng, liên kết, danh thiếp…).
    """
    obj = _payload_object(text)
    if obj is None:
        return text, "", "", ""
    action = to_text(obj.get("action")).strip()
    params = _payload_params(obj)
    key = attachment_key(obj, params)
    if action in _CALL_KINDS:
        return _call_label(action, params), _call_detail(action, params), text, ""
    if "catId" in obj or str(obj.get("type")) == "7":
        return "[Nhãn dán (sticker)]", "", text, ""
    if "fileExt" in params:                      # tệp đính kèm: tên tệp nằm ở `title`
        name = to_text(obj.get("title")).strip()
        kind = to_text(params.get("fileExt")).strip().upper()
        size = _size_text(to_int(params.get("fileSize")))
        info = " · ".join(part for part in (name, kind, size) if part)
        return (("[Tệp] " + info) if info else "[Tệp đính kèm]"), "", text, key
    if (str(obj.get("type")) == "2" and "id" in obj) or "thumbUrl" in obj \
            or "thumb_height" in params or any(key in obj for key in ("hd", "normalUrl", "oriUrl")):
        return "[Hình ảnh]", "", text, key
    if action == "recommened.link" or (obj.get("href") and obj.get("title")):
        title = to_text(params.get("mediaTitle") or obj.get("title")).strip()
        return (("[Liên kết] " + title) if title else "[Liên kết]"), "", text, ""
    if action == "recommened.user":
        name = to_text(obj.get("title")).strip()
        phone = _display_phone(params.get("phone"))
        if not phone:
            try:
                phone = _display_phone(json.loads(to_text(obj.get("description"))).get("phone"))
            except (ValueError, AttributeError, TypeError):
                phone = ""
        info = " · ".join(part for part in (name, phone) if part)
        return (("[Danh thiếp] " + info) if info else "[Danh thiếp]"), "", text, ""
    if "lat" in obj and ("lo" in obj or "lng" in obj):
        place = to_text(obj.get('desc')).strip() or f"{obj.get('lat')},{obj.get('lo') or obj.get('lng')}"
        return "[Vị trí] " + place, "", text, ""
    if any(k in params for k in ("hd", "normalUrl", "oriUrl")):
        return "[Hình ảnh]", "", text, key
    if "zinstant_data" in obj:
        return "[Tin đặc biệt của Zalo (zinstant)]", "", text, ""
    desc = to_text(obj.get("description")).strip()
    if desc and "\n" not in desc and not desc.startswith(("{", "[")):
        return desc, "", text, ""
    # Zalo PC: tin ảnh/tệp không phải lúc nào cũng kèm `type`, `thumbUrl` hay `fileExt` (bản PC lưu khá tối
    # giản). Tin có khóa (msgId) là tin mang ảnh/tệp, phải mang khóa đi, nếu không sẽ mất liên kết với tệp
    # đính kèm dù tệp vẫn nằm trên đĩa.
    if key:
        return "[Hình ảnh hoặc tệp đính kèm]", "", text, key
    return text, "", "", ""

_KEY_IN_NAME = re.compile(r"\b(\d{1,12}|[0-9a-f]{32})\b")
_Z_PREFIX = re.compile(r"^z(\d{6,})_")


def media_dirs(root: Path) -> list[tuple[str, Path]]:
    """[(nhãn trong thư mục xuất, thư mục thật)] ở các thư mục chứa ảnh/tệp đính kèm Zalo PC.

    Chỉ trả về thư mục thật sự có trong nguồn, để hồ sơ không ghi nguồn đính kèm rỗng. Tên trên đĩa là
    `media` (chữ thường) nhưng đĩa/macOS mặc định không phân biệt hoa thường và bản cũ có thể là `Media`,
    nên so khớp không phân biệt hoa/thường thay vì dựa vào đúng một cách viết.
    """
    out: list[tuple[str, Path]] = []
    for label, suffix in DESKTOP_MEDIA_ROOTS:
        wanted = Path(suffix).parts[-1].lower()
        parent = root.joinpath(*Path(suffix).parts[:-1])
        if not parent.is_dir():
            continue
        try:
            children = sorted(parent.iterdir())
        except OSError:
            continue
        for child in children:
            if child.is_dir() and child.name.lower() == wanted:
                out.append((label, child))
                break
    return out


def _keys_of(name: str) -> list[str]:
    """Khóa nhận diện tin nhắn rút từ TÊN tệp (chữ thường): `msgId` và mã băm 32 ký tự.

    Zalo PC đặt tên ảnh là `z<msgId>_<mã băm>.jxl`, video là chính `<msgId>`, tệp tải về là `<mã băm>`.
    `\b` không tách được `z` khỏi dãy số (cả hai đều là ký tự từ), nên msgId lấy bằng mẫu riêng.
    """
    stem = name.rsplit(".", 1)[0]
    keys: list[str] = []
    if name.isdigit():
        keys.append(name)
    prefixed = _Z_PREFIX.match(stem)
    if prefixed:
        keys.append(prefixed.group(1))
    keys.extend(found.group(1) for found in _KEY_IN_NAME.finditer(stem))
    return keys


class MediaIndex:
    """Chỉ mục tệp đính kèm Zalo PC: tên tệp / phần gốc tên / `msgId` -> tệp trên đĩa.

    Kiểm chứng trên ảnh thật (C of Ken.E01), `ZaloData/media/<UIN>/ZaloDownloads/`:
      * `picture/<hội thoại>/z<msgId>_<mã băm>.jxl`  — ảnh, msgId nằm ngay trong TÊN tệp;
      * `video/[group/]<msgId>`                      — video đặt tên bằng chính msgId;
      * `richThumb/[group/]z<msgId>_<mã băm>.jpg`    — ảnh thu nhỏ cùng gốc tên với ảnh lớn;
      * `fileNoise/[group/]<mã băm>`                 — tệp tải về, chỉ có mã băm trong tên.
    Tên thư mục con là MÃ HỘI THOẠI (hoặc UIN), không phải msgId, nên chỉ mục đi theo TÊN TỆP.
    """

    def __init__(self) -> None:
        self.by_key: dict[str, Path] = {}     # khóa (msgId/mã băm) -> tệp ưu tiên (bản đầy đủ trước thu nhỏ)
        self.by_name: dict[str, Path] = {}    # tên tệp đầy đủ (chữ thường) -> tệp

    def add_dir(self, folder: Path) -> int:
        """Nạp mọi tệp dưới một thư mục media. -> số tệp đã ghi nhận."""
        found = 0
        for cur, _dirs, names in os.walk(folder):
            for name in names:
                self._add(Path(cur) / name)
                found += 1
        return found

    def _add(self, file: Path) -> None:
        """`richThumb` nạp trước hay sau không quan trọng: bản thật luôn thắng nhờ thứ tự ưu tiên khóa."""
        low = file.name.lower()
        stem = low.rsplit(".", 1)[0]
        self.by_name.setdefault(low, file)
        for key in filter(None, (stem, low, *_keys_of(low))):
            self.by_key.setdefault(key, file)

    def file_for(self, key: str) -> Path | None:
        """Tệp của một khóa; khóa có thể là msgId, tên tệp hoặc phần gốc tên."""
        if not key:
            return None
        low = key.strip().lower()
        return self.by_name.get(low) or self.by_key.get(low)


def _pick_column(columns: list[str], wanted: tuple[str, ...]) -> str | None:
    """Cột khớp chính xác tên gợi ý trước, sau đó khớp nếu tên chứa gợi ý."""
    exact = {_norm(c): c for c in columns}
    for name in wanted:
        if name in exact:
            return exact[name]
    for name in wanted:
        for col in columns:
            norm = _norm(col)
            if norm == name or norm.endswith(name) or norm.startswith(name):
                return col
    return None


def _ts_ms(value) -> int | None:
    ms = ts_to_ms(value)
    if ms is not None and ms < 100_000_000_000:   # DB một số bản lưu giây thay vì mili-giây
        ms *= 1000
    return ms


def _conversation_id(db_path: Path) -> tuple[int | None, bool]:
    """(ID hội thoại, có phải nhóm) từ tên tệp: `g123.db` -> (123, True); `456.db` -> (456, False)."""
    stem = db_path.stem.lower()
    if stem.startswith("group"):
        return to_int(re.sub(r"^group_?", "", stem)), True
    if stem.startswith("g") and stem[1:].isdigit():
        return int(stem[1:]), True
    return to_int(stem), False


class _Columns:
    """Cột đã chọn trong một bảng tin nhắn."""

    def __init__(self, content: str, ts: str | None, sender: str | None, receiver: str | None,
                 direction: str | None, msg_id: str | None, name: str | None = None,
                 local_path: str | None = None) -> None:
        self.content = content
        self.ts = ts
        self.sender = sender
        self.receiver = receiver
        self.direction = direction
        self.msg_id = msg_id
        self.name = name      # `dName`: tên người gửi do chính Zalo lưu kèm tin
        self.local_path = local_path   # cột đường dẫn tệp đính kèm (nếu bảng có)

    @property
    def names(self) -> list[str]:
        return [c for c in (self.content, self.ts, self.sender, self.receiver, self.direction,
                            self.msg_id, self.name, self.local_path) if c]


@dataclass
class _Catalog:
    """Danh bạ, nhóm và nhãn dán đọc từ Index.db của một tài khoản Zalo PC."""

    contacts: dict[int, str] = field(default_factory=dict)
    phones: dict[int, str] = field(default_factory=dict)
    groups: set[int] = field(default_factory=set)


_FRIEND_COLUMNS = ("userId", "displayName", "zaloName", "username", "phoneNumber")
_GROUP_COLUMNS = ("userId", "displayName", "memberIds", "creatorId", "totalMember")


def _table_columns(con: sqlite3.Connection, table: str) -> list[str]:
    try:
        return [str(row[1]) for row in con.execute(f'PRAGMA table_info("{_quote(table)}")')]
    except sqlite3.Error:
        return []


def _catalog_rows(con: sqlite3.Connection, table: str, wanted: tuple[str, ...]) -> list[dict]:
    """Các dòng của bảng danh bạ/nhóm, chỉ lấy cột có thật (schema đổi theo bản Zalo)."""
    lower = {name.lower(): name for name in _table_columns(con, table)}
    present = [lower[name.lower()] for name in wanted if name.lower() in lower]
    if not present:
        return []
    sql = "SELECT " + ", ".join(f'"{_quote(name)}"' for name in present) + f' FROM "{_quote(table)}"'
    try:
        rows = con.execute(sql).fetchall()
    except sqlite3.Error:
        return []
    return [dict(zip(present, row, strict=False)) for row in rows]


class DesktopParser(ZaloParser):
    """Đọc DB hội thoại Zalo Desktop sau khi giải mã SQLCipher và XOR cột message."""

    platform = "desktop"
    _recall_notices = 0   # số dòng "thu hồi" Zalo tự sinh (nội dung gốc không còn để phục hồi)
    _media: MediaIndex | None = None   # chỉ mục tệp đính kèm theo khóa msgId (None khi chưa có thư mục media)

    def parse(self) -> ParseResult:
        rp = self.reporter
        key = self.secret.strip()
        if not key:
            raise ParserError("Dữ liệu Zalo Desktop được mã hóa: cần nhập khóa UIN (32 ký tự) trước khi phân tích")
        root = desktop_root(self.index, self.base_dir)
        if root is None:
            raise ParserError("Không tìm thấy thư mục ZaloData (Database/_production) trong nguồn đã chọn")
        accounts = self._account_dirs(root)
        if not accounts:
            raise ParserError("Không tìm thấy tài khoản Zalo Desktop nào trong thư mục Database/_production")

        result = ParseResult(platform=self.platform, source_dir=root)
        # Ảnh/tệp đính kèm nằm ngoài các DB hội thoại, trong ZaloData/Media (và Cache): ghi nhận nguồn để
        # bước xuất sao chép được, đúng như Android/iOS; chỉ mục ghi nhớ tệp theo khóa msgId.
        media = MediaIndex()
        for label, folder in media_dirs(root):
            n = media.add_dir(folder)
            result.attachments.append(AttachmentSource(label, folder))
            if n:
                rp.log(f"Tệp đính kèm {label}: {n} tệp")
        self._media = media
        self._learned_names: dict[int, str] = {}   # tên người gửi học từ cột `dName` của tin nhắn
        self._group_mode = False
        self._recall_notices = 0
        coverage = RecoveryCoverage() if self.recover else None
        encrypted_dbs = plain_dbs = total = wal_frames = journal_pages = 0
        with (rp.stage("Giải mã và đọc CSDL Zalo Desktop", 5, 95),
              tempfile.TemporaryDirectory(prefix="zalo_desktop_") as tmp):
                for account_no, (account_dir, account_id) in enumerate(accounts):
                    catalog = self._load_catalog(account_dir, Path(tmp), key)
                    result.contacts.update(catalog.contacts)
                    result.phones.update(catalog.phones)
                    result.group_ids.update(catalog.groups)
                    result.accounts.append(
                        Account(account_id, catalog.contacts.get(account_id) or "Chủ máy", account_dir))
                    dbs = self._message_dbs(account_dir)
                    if not dbs:
                        rp.log(f"Tài khoản {account_id}: không có DB hội thoại")
                        continue
                    rp.log(f"Tài khoản {account_id}: {len(dbs)} DB hội thoại")
                    for n, db in enumerate(dbs, 1):
                        rp.emit((account_no + n / len(dbs)) / len(accounts) * 100)
                        plain = Path(tmp) / f"{account_id}_{n:05d}.db"
                        try:
                            copy = prepare_plain(db, plain, key)
                        except ValueError as exc:
                            raise ParserError(f"Không giải mã được {db.name}: {exc}") from exc
                        if copy.encrypted:
                            encrypted_dbs += 1
                        else:
                            plain_dbs += 1
                        if copy.wal_frames or copy.journal_pages:
                            # WAL/journal đã giải mã: SQLite tự phát lại, bản gốc vẫn để phục hồi quét.
                            rp.log(f"{db.name}: WAL {copy.wal_frames} khung, journal {copy.journal_pages} bản ghi")
                            wal_frames += copy.wal_frames
                            journal_pages += copy.journal_pages
                        for note in copy.notes:
                            rp.log(f"{db.name}: {note}")
                        try:
                            msgs, is_group = self._read_db(plain, db, account_id, root, coverage)
                        except sqlite3.DatabaseError as exc:
                            rp.log(f"Không mở được {db.name}: {exc}")
                            continue
                        conversation, _ = _conversation_id(db)
                        for uid, value in self._learned_names.items():
                            result.contacts.setdefault(uid, value)
                        if is_group and conversation is not None:
                            result.group_ids.add(conversation)
                        result.conversation_count += 1
                        total += len(msgs)
                        emit_messages(result, msgs, self.sink)
        rp.log(f"Zalo Desktop: {encrypted_dbs} DB mã hóa, {plain_dbs} DB thường, {total:,} tin nhắn")
        if wal_frames or journal_pages:
            rp.log(f"Đã dùng {wal_frames} khung WAL và {journal_pages} bản ghi journal đi kèm")
        if self.recover and self._recall_notices:
            rp.log(f"Zalo PC: {self._recall_notices:,} thông báo thu hồi trong dữ liệu; tin gốc đã bị xóa khỏi CSDL")
        if coverage is not None:
            coverage.note("Zalo PC (SQLCipher) ghi đè vùng trang đã giải phóng (secure_delete) nên tin đã xóa/thu hồi "
                          "không còn nội dung để phục hồi; dấu vết còn lại chỉ là dòng thông báo "
                          "«[Tin nhắn đã được thu hồi]».")
        if coverage is not None:
            result.recovery = coverage.to_meta()
        if total == 0:
            raise ParserError("Đã giải mã DB nhưng không tìm thấy bảng tin nhắn phù hợp (schema lạ)")
        return result

    # ------------------------------------------------------------ thư mục
    def _account_dirs(self, root: Path) -> list[tuple[Path, int]]:
        prod = _production_dir(root)
        out: list[tuple[Path, int]] = []
        for child in self.index.child_dirs(prod):
            if child.is_dir() and (child / "Core" / "Message").is_dir():
                out.append((child, to_int(child.name) or 0))
        return sorted(out, key=lambda item: item[0].name)

    def _message_dbs(self, account_dir: Path) -> list[Path]:
        folder = account_dir / "Core" / "Message"
        return sorted(self.index.files_ending(".db", under=folder))

    # ------------------------------------------------------------ danh bạ
    def _load_catalog(self, account_dir: Path, tmp: Path, key: str) -> _Catalog:
        """Đọc Index.db (cùng khóa SQLCipher): tên liên hệ, số điện thoại, tên nhóm."""
        catalog = _Catalog()
        found = self.index.files_named("Index.db", under=account_dir)
        if not found:
            return catalog
        db = found[0]
        plain = tmp / f"catalog_{account_dir.name}.db"
        con: sqlite3.Connection | None = None
        try:
            prepare_plain(db, plain, key)
            con = sqlite3.connect(str(plain))
        except (ValueError, sqlite3.Error) as exc:
            self.reporter.log(f"Không đọc được danh bạ ({db.name}): {exc}")
            return catalog
        try:
            for table in ("friend", "friends_info"):
                for row in _catalog_rows(con, table, _FRIEND_COLUMNS):
                    self._add_person(catalog, row)
            for row in _catalog_rows(con, "group", _GROUP_COLUMNS):
                uid = to_int(to_text(row.get("userId")).strip().lstrip("gG"))
                name = to_text(row.get("displayName")).strip()
                if uid and name:
                    catalog.groups.add(uid)
                    catalog.contacts.setdefault(uid, name)
                self._add_members(catalog, row.get("memberIds"))
        except sqlite3.Error as exc:
            self.reporter.log(f"Danh bạ {db.name}: {exc}")
        finally:
            con.close()
        if catalog.contacts:
            self.reporter.log(f"Danh bạ {db.name}: {len(catalog.contacts):,} liên hệ/nhóm,"
                              f" {len(catalog.phones):,} số điện thoại, {len(catalog.groups):,} nhóm")
        return catalog

    @staticmethod
    def _add_members(catalog: _Catalog, raw) -> None:
        """Tên thành viên nhóm: `memberIds` lúc là danh sách ID, lúc là danh sách {id, dName}."""
        text = to_text(raw).strip()
        if not text.startswith("["):
            return
        try:
            members = json.loads(text)
        except ValueError:
            return
        if not isinstance(members, list):
            return
        for member in members:
            if not isinstance(member, dict):
                continue           # chỉ có ID, không kèm tên
            uid = to_int(to_text(member.get("id")).strip())
            name = to_text(member.get("dName") or member.get("displayName")).strip()
            if uid and name and not name.isdigit():
                catalog.contacts.setdefault(uid, name)

    @staticmethod
    def _sender_name(values: dict, cols: _Columns) -> str:
        """Tên người gửi Zalo lưu kèm tin (`dName`); bỏ giá trị chỉ là số (ID) và của chủ máy."""
        if not cols.name:
            return ""
        value = to_text(values.get(cols.name)).strip()
        return value if value and not value.isdigit() else ""

    @staticmethod
    def _add_person(catalog: _Catalog, row: dict) -> None:
        uid = to_int(to_text(row.get("userId")).strip())
        if not uid:
            return
        name = ""
        for key in ("displayName", "zaloName", "username"):
            name = to_text(row.get(key)).strip()
            if name:
                break
        if name and not catalog.contacts.get(uid):
            catalog.contacts[uid] = name
        phone = _display_phone(row.get("phoneNumber"))
        if phone and not catalog.phones.get(uid):
            catalog.phones[uid] = phone

    # ------------------------------------------------------------ đọc DB

    def _read_db(self, plain: Path, src: Path, account_id: int, root: Path,
                 coverage: RecoveryCoverage | None = None) -> tuple[list[Message], bool]:
        conversation, is_group = _conversation_id(src)
        self._group_mode = is_group
        source = relative_source(src, root)
        if self.recover:
            msgs = self._read_db_recover(plain, src, conversation, account_id, source, coverage)
            return msgs, is_group
        con = sqlite3.connect(str(plain))
        try:
            table, cols = self._choose_table(con)
            if table is None or cols is None:
                self.reporter.log(f"Bỏ qua {src.name}: không có cột nội dung tin nhắn")
                return [], is_group
            rows = con.execute(self._select_sql(table, cols)).fetchall()
        finally:
            con.close()
        return [self._message(row, cols, conversation, account_id, source) for row in rows], is_group

    def _read_db_recover(self, plain: Path, src: Path, conversation: int | None, account_id: int,
                         source: str, coverage: RecoveryCoverage | None) -> list[Message]:
        """Đọc bảng hiện hành + phục hồi bản ghi đã xóa/đã sửa từ trang trống, WAL và journal."""
        self._group_mode = _conversation_id(src)[1]
        if coverage is not None:
            coverage.scanned(str(src))
        try:
            with SQLiteSource(plain) as db:
                table_name, cols = self._choose_table_source(db)
                if table_name is None or cols is None:
                    self.reporter.log(f"Bỏ qua {src.name}: không có cột nội dung tin nhắn")
                    return []
                table = load_table(db, table_name, cols.names)
        except (sqlite3.DatabaseError, SQLiteReadError, ValueError) as exc:
            self.reporter.log(f"Không mở được {src.name}: {exc}")
            return []

        def make(vals: tuple, status: str = "", origin: str = "", note: str = "") -> Message:
            return self._message(vals, cols, conversation, account_id, source, status, origin, note)

        # Phải chạy trước convert_rows: hàm đó ghi None đè lên live_rows để nhả bộ nhớ.
        recovered = recovered_messages(plain, table, cols.ts, self.reporter, make, cols.content, {},
                                       coverage=coverage)
        out = convert_rows(table.live_rows, table.pick, make)
        if recovered:
            self.reporter.log(f"Phục hồi {src.name}: thêm {len(recovered):,} bản ghi đã xóa/đã sửa")
        out.extend(recovered)
        return out

    @staticmethod
    def _choose_table(con: sqlite3.Connection) -> tuple[str | None, _Columns | None]:
        tables = [str(r[0]) for r in con.execute("SELECT name FROM sqlite_master WHERE type = 'table'")
                  if not str(r[0]).lower().startswith("sqlite_")]
        return DesktopParser._best_table(
            tables, lambda name: [str(r[1]) for r in con.execute(f'PRAGMA table_info("{_quote(name)}")')])

    @staticmethod
    def _choose_table_source(db: SQLiteSource) -> tuple[str | None, _Columns | None]:
        tables = [name for name in db.tables() if not name.lower().startswith("sqlite_")]
        return DesktopParser._best_table(
            tables, lambda name: [str(r[1]) for r in db.query(f'PRAGMA table_info("{_quote(name)}")')])

    @staticmethod
    def _best_table(tables: list[str], columns_of: Callable[[str], list[str]]
                    ) -> tuple[str | None, _Columns | None]:
        """Chọn bảng tin nhắn hợp lý nhất trong các bảng có cột nội dung."""
        best: tuple[int, str, _Columns] | None = None
        for table in tables:
            columns = columns_of(table)
            content = _pick_column(columns, _CONTENT_COLUMNS)
            if content is None:
                continue
            cols = _Columns(
                content=content,
                ts=_pick_column(columns, _TS_COLUMNS),
                sender=_pick_column(columns, _SENDER_COLUMNS),
                receiver=_pick_column(columns, _RECEIVER_COLUMNS),
                direction=_pick_column(columns, _DIRECTION_COLUMNS),
                msg_id=_pick_column(columns, _ID_COLUMNS),
                name=_pick_column(columns, _NAME_COLUMNS),
                local_path=_pick_column(columns, _LOCAL_PATH_COLUMNS),
            )
            score = 10
            score += 3 if cols.ts else 0
            score += 3 if cols.sender else 0
            score += 2 if cols.receiver else 0
            score += 2 if cols.direction else 0
            if any(hint in table.lower() for hint in _TABLE_HINTS):
                score += 2
            if best is None or score > best[0]:
                best = (score, table, cols)
        return (best[1], best[2]) if best else (None, None)

    @staticmethod
    def _select_sql(table: str, cols: _Columns) -> str:
        names = ", ".join(f'"{_quote(c)}"' for c in cols.names)
        return f'SELECT {names} FROM "{_quote(table)}"'

    def _message(self, row: tuple, cols: _Columns, conversation: int | None,
                 account_id: int, source: str, status: str = '', origin: str = '',
                 note: str = '') -> Message:
        values = dict(zip(cols.names, row, strict=False))
        raw = decode_content(to_text(values.get(cols.content, "")), self.secret.strip())
        content, call_detail, payload, att_key = describe_payload(raw)
        # `local_path` là đường dẫn tệp đính kèm: cột `Attachment` sẵn có trong bảng tin nhắn của Zalo PC,
        # nếu trống thì đoán từ chỉ mục Media (khóa msgId trong tên thư mục).
        local_path = to_text(values.get(cols.local_path)).strip() if cols.local_path else ""
        if not local_path and self._media is not None:
            found = self._media.file_for(att_key)
            local_path = str(found) if found else ""
        sender = to_int(values.get(cols.sender)) if cols.sender else None
        who = self._sender_name(values, cols)
        receiver = to_int(values.get(cols.receiver)) if cols.receiver else None
        direction = to_text(values.get(cols.direction)).strip().lower() if cols.direction else ""
        if direction:
            if direction in _SENT_VALUES:
                sender, receiver = account_id, conversation
            elif direction in _RECEIVED_VALUES:
                sender, receiver = conversation, account_id
        else:
            # Zalo PC ghi `fromUid = 0` cho tin của chính chủ máy; còn lại là UIN người gửi.
            sender = sender or account_id
            if self._group_mode:
                receiver = conversation          # trong nhóm, người nhận là chính nhóm
            elif not receiver or receiver == sender:
                receiver = account_id if sender != account_id else conversation
        if who and sender is not None and sender != account_id:
            self._learned_names.setdefault(sender, who)
        if content.strip() == _RECALL_NOTICE:
            self._recall_notices += 1
        return Message(
            sender_id=sender,
            conversation_id=conversation,
            receiver_id=receiver,
            timestamp_ms=_ts_ms(values.get(cols.ts)) if cols.ts else None,
            content=content,
            local_path=local_path,
            metadata=payload,
            binnet_detail=call_detail,
            source_file=source,
            account_id=account_id,
            status=status,
            origin=origin,
            note=note,
        )


def _quote(name: str) -> str:
    return str(name).replace('"', '""')
