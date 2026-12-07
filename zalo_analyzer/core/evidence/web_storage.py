"""Thu các kho LevelDB của Zalo trên di động: lưu trữ web (WebView) và kho KV của chính ứng dụng.

Zalo di động giữ tin nhắn trong SQLite, nhưng bên cạnh đó ứng dụng còn dùng LevelDB cho hai việc khác nhau:

  * lớp web (Android `app_webview/.../Local Storage|Session Storage|IndexedDB`, iOS
    `Library/WebKit/WebsiteData/...`): token/phiên đăng nhập, cấu hình, JSON đã cache, dữ liệu mini-app;
  * kho KV riêng của Zalo (iOS `Documents/KVChat`, `Documents/kvs`, `Documents/KVWork`, các tệp
    `*.kvs`/`*.kv` như `chat_dbs/zdb.kvs`): trạng thái đã xem, cấu hình hội thoại, hàng đợi gửi lại,
    phiên E2EE, thống kê sticker... Dữ liệu ở đây không phải bảng tin nhắn nhưng hay chứa khoá nối tới
    hội thoại và bản ghi cũ chưa bị compaction.

Module này tìm các thư mục LevelDB (dấu hiệu: tệp `CURRENT` + `MANIFEST-*`) trong thư mục Zalo đã trích
xuất, đọc từng tệp `.log/.ldb/.sst` bằng `core.evidence.leveldb`, giải mã khoá Local Storage của Chromium
rồi gộp bản ghi trùng (giữ bản mới hơn theo sequence). Kết quả chỉ để đối chiếu/tra cứu, không thay bảng
tin nhắn: mỗi bản ghi đều giữ tệp nguồn để truy vết.

Không đọc IndexedDB `.blob` (giá trị lớn nằm ngoài LevelDB) và không đọc `.localstorage` (SQLite của
WebKit) — hai loại này chỉ được ghi nhận để báo cáo, tránh kết luận thiếu căn cứ.
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field
from pathlib import Path

from zalo_analyzer.core.evidence.fs_index import FsIndex
from zalo_analyzer.core.evidence.leveldb import (
    LevelDbError,
    classify,
    decode_value,
    iter_records,
    split_local_storage_key,
)

MAX_FILE_BYTES = 256 * 1024 * 1024
MAX_RECORDS = 50_000
MAX_VALUE_CHARS = 4_000
DATA_SUFFIXES = (".ldb", ".sst", ".log")

# Loại lưu trữ web: nhận theo đường dẫn (Chromium và WebKit đặt tên thư mục khác nhau).
_WEB_RULES = (
    ("/local storage/leveldb/", "local_storage"),
    ("/localstorage/", "local_storage"),
    ("/session storage/leveldb/", "session_storage"),
    ("/sessionstorage/", "session_storage"),
    ("/indexeddb/", "indexeddb"),
)
_ORIGIN_DIR = re.compile(r"^(?P<scheme>https?|file)_(?P<host>[^_]+?)(?:_(?P<port>\d+))?$")
_IDB_SUFFIXES = (".indexeddb.leveldb", ".indexeddb.blob", ".indexeddb")


@dataclass(frozen=True)
class StorageFile:
    """Một tệp LevelDB, kèm loại kho và origin suy ra từ đường dẫn."""

    kind: str
    path: Path
    origin: str


@dataclass(frozen=True)
class StorageRecord:
    """Một mục trong kho LevelDB: đủ để hiển thị, lọc và truy vết về tệp nguồn."""

    kind: str
    origin: str
    key: str
    value: str
    category: str
    seq: int | None
    deleted: bool
    source: str


@dataclass
class StorageResult:
    records: list[StorageRecord] = field(default_factory=list)
    dirs: list[str] = field(default_factory=list)
    notes: list[str] = field(default_factory=list)

    def counts(self) -> dict[str, int]:
        data: dict[str, int] = {"total": len(self.records), "token": 0, "json": 0, "text": 0,
                                "url": 0, "empty": 0, "binary": 0, "deleted": 0}
        for item in self.records:
            data[item.category] = data.get(item.category, 0) + 1
            if item.deleted:
                data["deleted"] += 1
        return data

    def summary(self) -> dict:
        kinds: dict[str, int] = {}
        for item in self.records:
            kinds[item.kind] = kinds.get(item.kind, 0) + 1
        return {"counts": self.counts(), "kinds": kinds, "dirs": self.dirs, "notes": self.notes}


def kind_of(path: str | Path) -> str | None:
    """Nhận loại lưu trữ web từ đường dẫn; trả None nếu không thuộc Local/Session/IndexedDB."""
    posix = "/" + str(path).replace("\\", "/").lower().lstrip("/")
    for needle, kind in _WEB_RULES:
        if needle in posix:
            return kind
    return None


def origin_from_dir(name: str) -> str:
    """Giải mã tên thư mục origin của IndexedDB, ví dụ https_zalo.me_0 -> https://zalo.me."""
    base = name
    low = base.lower()
    for suffix in _IDB_SUFFIXES:
        if low.endswith(suffix):
            base = base[: -len(suffix)]
            break
    match = _ORIGIN_DIR.match(base)
    if not match:
        return ""
    host = match.group("host")
    port = match.group("port")
    origin = f"{match.group('scheme')}://{host}"
    if port and port != "0":
        origin += f":{port}"
    return origin



def leveldb_dirs(index: FsIndex, base: str | Path | None = None) -> list[Path]:
    """Thư mục LevelDB trong chỉ mục, nhận qua tệp `CURRENT`; giới hạn trong `base` nếu có."""
    under = Path(base) if base else None
    seen: dict[str, Path] = {}
    for marker in index.files_named("CURRENT", under=under):
        parent = marker.parent
        seen[str(parent)] = parent
    return sorted(seen.values(), key=str)


def discover(index: FsIndex, base: str | Path | None = None) -> list[StorageFile]:
    """Tìm mọi tệp LevelDB cần đọc: trong thư mục có CURRENT, cộng các tệp web lẻ còn sót lại."""
    found: dict[str, StorageFile] = {}
    under = Path(base) if base else None
    for directory in leveldb_dirs(index, base):
        try:
            children = list(directory.iterdir())
        except OSError:
            continue
        for path in children:
            if not path.is_file() or path.suffix.lower() not in DATA_SUFFIXES:
                continue
            kind = kind_of(path) or "app_kv"
            origin = origin_from_dir(directory.name) if kind == "indexeddb" else ""
            found[str(path)] = StorageFile(kind, path, origin)
    for suffix in DATA_SUFFIXES:
        for path in index.files_ending(suffix, under=under):
            web_kind = kind_of(path)
            if web_kind is None or str(path) in found:
                continue
            origin = origin_from_dir(path.parent.name) if web_kind == "indexeddb" else ""
            found[str(path)] = StorageFile(web_kind, path, origin)
    files = list(found.values())
    files.sort(key=lambda item: (item.kind, item.origin, str(item.path)))
    return files


def _printable_ratio(raw: bytes) -> float:
    if not raw:
        return 0.0
    sample = raw[:2048]
    good = sum(1 for byte in sample if 32 <= byte < 127 or byte in (9, 10, 13))
    return good / len(sample)


def _visible_score(text: str) -> float:
    """Tỉ lệ ký tự trông như chữ thật: loại mojibake CJK sinh ra khi giải UTF-16 nhầm dữ liệu ASCII."""
    if not text:
        return 0.0
    good = sum(1 for char in text if char.isprintable() and ord(char) < 0x2500)
    return good / len(text)


def decode_blob(raw: bytes | None) -> str:
    """Lấy phần văn bản đọc được của một giá trị nhị phân (IndexedDB và kho KV của ứng dụng).

    Dữ liệu Zalo iOS là protobuf: chuỗi có thể là ASCII/UTF-8 hoặc UTF-16LE nằm xen giữa các trường nhị
    phân. Hàm này thử cả hai cách rồi chọn cách cho ra nhiều chữ đọc được hơn, nhờ vậy không hiển thị
    mojibake khi dữ liệu thật ra là ASCII.
    """
    if not raw:
        return ""
    if _printable_ratio(raw) >= 0.85:
        return decode_value(raw)[:MAX_VALUE_CHARS]
    sample = raw[: MAX_VALUE_CHARS * 2]
    ascii_runs = " ".join(match.group().decode("ascii") for match in re.finditer(rb"[\x20-\x7e]{4,}", sample))
    utf16_text = sample.decode("utf-16-le", "ignore")
    utf16_runs = " ".join(re.findall(r"[\x20-\x7e\u00a0-\uffff]{4,}", utf16_text))
    latin_runs = " ".join(re.findall(r"[\x20-\x7e]{4,}", sample.decode("latin-1", "ignore")))
    best = max((ascii_runs, utf16_runs, latin_runs),
               key=lambda text: (_visible_score(text), len(text)))
    return best[:MAX_VALUE_CHARS].strip()


def _record_from(kind: str, origin_hint: str, item, source: str) -> StorageRecord:
    if kind in ("local_storage", "session_storage"):
        origin, key = split_local_storage_key(item.key)
        value = decode_value(item.value)
    else:
        origin = origin_hint
        key = decode_blob(item.key)[:400] or item.key.hex()[:120]
        value = decode_blob(item.value)
    key = key[:400]
    category = classify(key, value) if value else "empty"
    return StorageRecord(kind=kind, origin=origin or origin_hint, key=key, value=value,
                         category=category, seq=item.seq, deleted=item.deleted, source=source)


def read_file(item: StorageFile, *, limit: int = MAX_RECORDS) -> list[StorageRecord]:
    """Đọc một tệp LevelDB thành các bản ghi; tệp hỏng bị bỏ qua thay vì làm hỏng cả lượt thu."""
    try:
        if item.path.stat().st_size > MAX_FILE_BYTES:
            return []
        out: list[StorageRecord] = []
        for record in iter_records(item.path):
            out.append(_record_from(item.kind, item.origin, record, str(item.path)))
            if len(out) >= limit:
                break
        return out
    except (OSError, LevelDbError):
        return []


def collect(index: FsIndex, base: str | Path | None = None, *,
            limit: int = MAX_RECORDS) -> StorageResult:
    """Thu toàn bộ kho LevelDB của Zalo, gộp bản ghi trùng và ưu tiên bản mới hơn (sequence lớn hơn)."""
    result = StorageResult()
    files = discover(index, base)
    result.dirs = sorted({str(item.path.parent) for item in files})
    best: dict[tuple[str, str, str], StorageRecord] = {}
    for item in files:
        for record in read_file(item, limit=limit):
            key = (record.kind, record.origin, record.key)
            old = best.get(key)
            if old is None or _newer(record, old):
                best[key] = record
    records = list(best.values())
    records.sort(key=lambda r: (r.category != "token", r.kind, r.origin, r.key.lower()))
    result.records = records[:limit]
    if len(records) > limit:
        result.notes.append(f"Chỉ giữ {limit} bản ghi đầu trong {len(records)} — bản ghi còn lại bị cắt bớt.")
    kinds = {item.kind for item in files}
    if not files:
        result.notes.append("Không thấy thư mục LevelDB nào của Zalo (thiếu CURRENT/MANIFEST hoặc chưa trích xuất).")
    if "indexeddb" in kinds:
        result.notes.append("IndexedDB có thể chứa tệp .blob (giá trị lớn) — module này chỉ đọc phần LevelDB.")
    if "app_kv" in kinds:
        result.notes.append("Kho KV của ứng dụng (KVChat/kvs/zdb…) không phải bảng tin nhắn; chỉ dùng để đối chiếu.")
    return result


def _newer(candidate: StorageRecord, current: StorageRecord) -> bool:
    """Bản ghi mới hơn của cùng một khoá: số thứ tự quyết định, ngang nhau thì ưu tiên bản chưa xoá.

    LevelDB đánh số tăng dần cho từng thao tác, nên một bản ghi XOÁ có số lớn hơn nghĩa là giá trị cũ đã bị xoá;
    ghi xoá không được phép bị bản ghi cũ “hồi sinh”. Ngược lại, giá trị ghi sau thời điểm xoá thì giữ.
    """
    if candidate.seq is not None and current.seq is not None and candidate.seq != current.seq:
        return candidate.seq > current.seq
    if candidate.deleted != current.deleted:
        return not candidate.deleted
    return candidate.seq is not None or current.seq is None


__all__ = [
    "MAX_RECORDS", "StorageFile", "StorageRecord", "StorageResult", "collect", "decode_blob",
    "discover", "kind_of", "leveldb_dirs", "origin_from_dir", "read_file",
]
