"""Dò khóa UIN của Zalo Desktop từ ảnh bằng chứng — hoàn toàn ngoại tuyến.

UIN là chuỗi 32 ký tự hex do máy chủ Zalo cấp khi đăng nhập; không thể tính từ UID,
số điện thoại hay mật khẩu. Trong giám định thực tế, khóa còn sót lại ở nơi:
  * ảnh ổ cứng: nhật ký ứng dụng, cấu hình, LevelDB của Chromium, pagefile.sys,
    hiberfil.sys, tệp CSDL không mã hóa (Zalo lưu thông tin đăng nhập ở đó);
  * ảnh RAM: chuỗi khóa còn trong bộ nhớ tiến trình, nhất là khi Zalo vừa được
    mở hoặc vừa đăng nhập (ASCII hoặc UTF-16LE tùy cách chương trình lưu).

Cách làm: gom mọi chuỗi 32 hex, giải mã trang đầu (HMAC + header SQLite) của một DB
hội thoại thật để xác minh. Chỉ khóa đúng mới qua được kiểm tra toàn vẹn nên kết quả
không phải đoán.
"""
from __future__ import annotations

import os
import re
from collections.abc import Callable, Iterable, Iterator
from concurrent.futures import Future, ThreadPoolExecutor
from dataclasses import dataclass
from pathlib import Path

from zalo_analyzer.core.evidence.fs_index import FsIndex
from zalo_analyzer.core.evidence.sqlcipher import (
    SQLCIPHER_PAGE_SIZE,
    is_plain_sqlite,
    looks_encrypted,
    verify_key,
    verify_page1,
)
from zalo_analyzer.core.platforms.desktop import desktop_root

UIN_RE = re.compile(r"^[0-9a-fA-F]{32}$")
_HEX32 = re.compile(rb"(?<![0-9a-fA-F])[0-9a-fA-F]{32}(?![0-9a-fA-F])")
_WIDE_HEX = re.compile(rb"(?:[0-9a-fA-F]\x00){32}")
_HEX_LEN = 32
_HINT_WORDS = (b"uin", b"dkey", b"cipher", b"zalo", b"secret")
_HINT_WINDOW = 96                 # từ khóa .. khóa: tối đa 32 ký tự không phải hex rồi 32 hex
_HEX_MARKS = bytes(1 if chr(value) in "0123456789abcdefABCDEF" else 0 for value in range(256))
_HEX_RUN = b"\x01" * _HEX_LEN
_WIDE_RUN = b"\x01\x00" * _HEX_LEN
_NARROW_NULS = b"\x00" * _HEX_LEN

_CHUNK = 4 * 1024 * 1024
_OVERLAP = 256
_MAX_FILE = 4 * 1024 * 1024 * 1024
_MAX_MEMORY = 512 * 1024 * 1024 * 1024      # ảnh RAM: quét toàn bộ, kể cả 512 GB
_SKIP_EXT = {".jpg", ".jpeg", ".png", ".gif", ".webp", ".mp4", ".mov", ".mp3", ".m4a", ".zip", ".rar",
             ".7z", ".exe", ".dll", ".pdb", ".ttf", ".woff", ".woff2", ".db"}
MAX_VERIFY = 200_000             # trần an toàn; mỗi khóa tốn ~0,2 giây PBKDF2 nên thử song song theo nhân CPU
_MAX_WORKERS = 12                # số nhân thử khóa cùng lúc (PBKDF2 nhả GIL nên chạy song song thật)
_SCAN_REPORT = 64 * 1024 * 1024  # báo tiến độ đọc dữ liệu sau mỗi 64 MB
_MAX_CANDIDATES = 50_000         # trần ứng viên mỗi loại khi quét ảnh RAM lớn
_VERIFY_BATCH = 32               # thử ngay từng lô nhỏ trong lúc quét: khóa đúng lộ ra sớm


def is_uin_format(value: str) -> bool:
    """True nếu chuỗi đúng dạng UIN (32 ký tự hex)."""
    return bool(UIN_RE.match((value or "").strip()))


@dataclass(frozen=True)
class KeySearchResult:
    """Kết quả dò khóa: khóa (rỗng nếu không), số ứng viên đã thử và có bị dừng sớm không."""

    key: str = ""
    tried: int = 0
    candidates: int = 0
    stopped: bool = False
    db: str = ""
    verified: bool = True            # False khi không có DB mẫu để xác minh (ví dụ chỉ có ảnh RAM)


class KeyCandidates:
    """Gom chuỗi 32 hex (ASCII và UTF-16LE); ưu tiên chuỗi nằm cạnh từ khóa uin/dkey/cipher."""

    def __init__(self) -> None:
        self.hinted: list[str] = []
        self.plain: list[str] = []
        self._seen: set[str] = set()
        self._tail = b""

    def __len__(self) -> int:
        return len(self._seen)

    def __iter__(self) -> Iterator[str]:
        return iter(self.keys())

    def keys(self) -> list[str]:
        """Toàn bộ ứng viên, nhóm có ngữ cảnh gợi ý đứng trước."""
        return self.hinted + self.plain

    def _store(self, key: str, hinted: bool) -> bool:
        """Lưu ứng viên nếu chưa có; trả về True khi thật sự thêm mới."""
        if key in self._seen:
            return False
        if len(self.hinted if hinted else self.plain) >= _MAX_CANDIDATES:
            return False                # ảnh RAM lớn: chặn bộ nhớ, giữ ứng viên đã có
        self._seen.add(key)
        (self.hinted if hinted else self.plain).append(key)
        return True

    def _add(self, key: str, hinted: bool, fresh: list[str]) -> None:
        if self._store(key, hinted):
            fresh.append(key)
        lower = key.lower()
        if lower != key and self._store(lower, hinted):
            fresh.append(lower)         # nhật ký có thể ghi khóa dạng chữ hoa: thử thêm dạng thường

    def feed(self, chunk: bytes) -> list[str]:
        """Nạp thêm dữ liệu; trả về ứng viên MỚI (để thử ngay trong lúc quét)."""
        data = self._tail + chunk
        fresh: list[str] = []
        for start in _hint_offsets(data):
            window = _HEX32.search(data, start, min(len(data), start + _HINT_WINDOW))
            if window is not None:
                self._add(window.group(0).decode("ascii"), True, fresh)
        marks = data.translate(_HEX_MARKS)
        for position in _hex_runs(marks):
            self._add(data[position:position + _HEX_LEN].decode("ascii"), False, fresh)
        for position in _wide_runs(marks, data):
            self._add(data[position:position + 2 * _HEX_LEN:2].decode("ascii"), False, fresh)
        self._tail = data[-_OVERLAP:]
        return fresh


def _hint_offsets(data: bytes) -> Iterator[int]:
    """Vị trí các từ khóa gợi ý (uin/dkey/cipher…): chỉ dò quanh chúng, không regex cả khối."""
    low = data.lower()
    for word in _HINT_WORDS:
        position = low.find(word)
        while position >= 0:
            yield position
            position = low.find(word, position + 1)


def _hex_runs(marks: bytes) -> Iterator[int]:
    """Vị trí dãy đúng 32 hex ASCII đứng riêng: `marks` đánh dấu byte hex bằng 1."""
    position = marks.find(_HEX_RUN)
    while position >= 0:
        run_end = marks.find(b"\x00", position)
        if run_end < 0:
            run_end = len(marks)
        if run_end - position == _HEX_LEN:          # dãy dài hơn 32 là một chuỗi hex khác
            yield position
        position = marks.find(_HEX_RUN, run_end)


def _wide_runs(marks: bytes, data: bytes) -> Iterator[int]:
    """Vị trí chuỗi 32 hex dạng UTF-16LE (`a\x00b\x00…`) — dạng chuỗi trong bộ nhớ Windows."""
    position = marks.find(_WIDE_RUN)
    while position >= 0:
        end = position + 2 * _HEX_LEN
        if data[position + 1:end:2] == _NARROW_NULS:
            yield position
            position = marks.find(_WIDE_RUN, end)
        else:
            position = marks.find(_WIDE_RUN, position + 1)

def scan_streams(
    streams: Iterable[tuple[str, Iterator[bytes]]],
    sample_page: bytes | None,
    *,
    label: str = "",
    max_verify: int = MAX_VERIFY,
    on_progress: Callable[[int, int], None] | None = None,
    stop: Callable[[], bool] | None = None,
    on_scan: Callable[[int, int, str], None] | None = None,
) -> KeySearchResult:
    """Dò khóa trên nhiều luồng byte; xác minh bằng trang đầu DB SQLCipher (`sample_page`).

    Ứng viên được thử ngay trong lúc quét, từng lô nhỏ và song song trên nhiều nhân CPU: khóa đúng
    thường lộ ra sau vài giây làm việc, lúc đó dừng quét luôn thay vì đọc tiếp phần dữ liệu còn lại
    (trên ảnh thật, quét hết vài GB có thể mất cả chục phút). `on_scan(đã đọc, số ứng viên, tệp)`
    báo tiến độ đọc để thanh tiến độ không đứng yên; `on_progress(đã thử, tổng)` báo sau từng khóa.
    """
    scanner = KeyCandidates()
    swept = 0
    reported = 0
    current = ""
    tried = 0
    attempted: set[str] = set()
    batch: list[str] = []
    limit = _verify_limit(max_verify)
    workers = max(1, min(_MAX_WORKERS, os.cpu_count() or 1))
    with ThreadPoolExecutor(max_workers=workers, thread_name_prefix="uin-verify") as pool:
        for name, chunks in streams:
            current = name
            for chunk in chunks:
                if stop is not None and stop():
                    return KeySearchResult(tried=tried, candidates=len(scanner), stopped=True,
                                           db=label, verified=sample_page is not None)
                batch.extend(scanner.feed(chunk))
                swept += len(chunk)
                if on_scan is not None and swept - reported >= _SCAN_REPORT:
                    reported = swept
                    on_scan(swept, len(scanner), current)
                if sample_page is None or len(batch) < _VERIFY_BATCH or tried >= limit:
                    continue
                attempted.update(batch)
                found_key, tried = _verify_with_pool(pool, batch, sample_page, tried, limit,
                                                     len(scanner), label=label,
                                                     on_progress=on_progress, stop=stop)
                batch = []
                if found_key is not None:
                    return found_key
            if on_scan is not None:
                reported = swept
                on_scan(swept, len(scanner), current)
        rest = [key for key in scanner if key not in attempted]
        if sample_page is None or not rest:
            return KeySearchResult(tried=tried, candidates=len(scanner), db=label,
                                   verified=sample_page is not None)
        found_key, tried = _verify_with_pool(pool, rest, sample_page, tried, limit,
                                             len(scanner), label=label,
                                             on_progress=on_progress, stop=stop)
        if found_key is not None:
            return found_key
        return KeySearchResult(tried=tried, candidates=len(scanner), db=label, verified=True)


def _verify_limit(max_verify: int) -> int:
    return MAX_VERIFY if max_verify is None or max_verify <= 0 else max_verify


def _verify_with_pool(
    pool: ThreadPoolExecutor,
    keys: list[str],
    sample_page: bytes,
    tried: int,
    limit: int,
    candidates: int,
    *,
    label: str = "",
    on_progress: Callable[[int, int], None] | None = None,
    stop: Callable[[], bool] | None = None,
) -> tuple[KeySearchResult | None, int]:
    """Thử một lô ứng viên; trả về (kết quả nếu phải dừng, số khóa đã thử)."""
    todo = keys[: max(0, limit - tried)]
    futures: list[tuple[Future[bool], str]] = [
        (pool.submit(verify_page1, sample_page, key), key) for key in todo
    ]
    result: KeySearchResult | None = None
    for index, (future, key) in enumerate(futures):
        tried += 1
        if on_progress is not None:          # báo ngay cả lần thử tìm thấy khóa
            on_progress(tried, max(tried, min(candidates, limit)))
        try:
            found = future.result()
        except Exception:  # noqa: BLE001 - một ứng viên lỗi không được làm hỏng cả lần dò
            found = False
        if found:
            result = KeySearchResult(key=key, tried=tried, candidates=max(candidates, tried),
                                     db=label)
        elif stop is not None and stop():
            result = KeySearchResult(tried=tried, candidates=max(candidates, tried),
                                     stopped=True, db=label, verified=True)
        if result is not None:
            for other, _key in futures[index + 1:]:
                other.cancel()
            break
    return result, tried


def _read_page(path: Path) -> bytes:
    try:
        with open(path, "rb") as f:
            return f.read(SQLCIPHER_PAGE_SIZE)
    except OSError:
        return b""


def _message_dbs(index: FsIndex | None, root: Path) -> list[Path]:
    if index is not None:
        return [p for p in index.files_ending(".db", under=root)
                if "message" in "/" + p.relative_to(root).as_posix().lower()]
    out: list[Path] = []
    for base, _dirs, files in os.walk(root):
        if "message" not in base.replace("\\", "/").lower():
            continue
        out.extend(Path(base) / name for name in files if name.lower().endswith(".db"))
    return out


def find_encrypted_db(root: Path, index: FsIndex | None = None) -> Path | None:
    """DB hội thoại có mã hóa đầu tiên — mẫu để thử khóa."""
    for db in _message_dbs(index, root):
        if looks_encrypted(db):
            return db
    return None


def check_uin(root: Path, key: str, index: FsIndex | None = None) -> str:
    """Kiểm tra khóa: "ok" | "wrong" | "plain" (DB không mã hóa) | "no_db" (không có DB)."""
    key = (key or "").strip()
    if not is_uin_format(key):
        return "wrong"
    dbs = _message_dbs(index, root)
    if not dbs:
        return "no_db"
    encrypted = [db for db in dbs if looks_encrypted(db)]
    if not encrypted:
        return "plain" if all(is_plain_sqlite(db) for db in dbs if db.stat().st_size) else "no_db"
    return "ok" if verify_key(encrypted[0], key) else "wrong"


def check_page(page: bytes, key: str) -> str:
    """Kiểm tra khóa bằng trang đầu DB trong ảnh: "ok" | "wrong" | "plain" | "no_db"."""
    if not is_uin_format(key):
        return "wrong"
    if len(page) < SQLCIPHER_PAGE_SIZE:
        return "no_db"
    if page[:16] == b"SQLite format 3\x00":
        return "plain"
    return "ok" if verify_page1(page, key) else "wrong"


def _file_chunks(path: Path, limit_bytes: int = _MAX_FILE) -> Iterator[bytes]:
    read = 0
    try:
        with open(path, "rb") as f:
            while read < limit_bytes:
                chunk = f.read(min(_CHUNK, limit_bytes - read))
                if not chunk:
                    break
                read += len(chunk)
                yield chunk
    except OSError:
        return


def _iter_file_tokens(path: Path, limit_bytes: int = _MAX_FILE) -> Iterator[str]:
    """Phát các chuỗi 32 hex trong tệp, đọc theo khối (không nạp cả tệp vào RAM)."""
    scanner = KeyCandidates()
    for chunk in _file_chunks(path, limit_bytes):
        scanner.feed(chunk)
    yield from scanner.keys()


def _candidate_files(root: Path) -> Iterator[Path]:
    for base, dirs, files in os.walk(root):
        dirs.sort()
        for name in sorted(files):
            path = Path(base) / name
            if path.suffix.lower() in _SKIP_EXT:
                continue
            try:
                if path.stat().st_size > _MAX_FILE:
                    continue
            except OSError:
                continue
            yield path


def collect_candidates(root: Path, extra_files: Iterable[str | Path] = ()) -> list[str]:
    """Ứng viên trong thư mục (và tệp chỉ định): có ngữ cảnh gợi ý trước, sau đó mọi chuỗi 32 hex."""
    scanner = KeyCandidates()
    for path in list(_candidate_files(root)) + [Path(p) for p in extra_files]:
        if not path.is_file():
            continue
        try:
            if path.stat().st_size > _MAX_FILE:
                continue
        except OSError:
            continue
        for chunk in _file_chunks(path):
            scanner.feed(chunk)
    return scanner.keys()


def _folder_streams(root: Path, extra_files: Iterable[str | Path]) -> Iterator[tuple[str, Iterator[bytes]]]:
    for path in list(_candidate_files(root)) + [Path(p) for p in extra_files]:
        if not path.is_file():
            continue
        try:
            if path.stat().st_size > _MAX_FILE:
                continue
        except OSError:
            continue
        yield str(path), _file_chunks(path)


def find_uin(root: str | Path, extra_files: Iterable[str | Path] = (), index: FsIndex | None = None,
             on_progress: Callable[[int, int], None] | None = None,
             stop: Callable[[], bool] | None = None,
             max_verify: int = MAX_VERIFY,
             on_scan: Callable[[int, int, str], None] | None = None) -> KeySearchResult:
    """Dò UIN trong thư mục (và tệp bổ sung), xác minh trên DB hội thoại thật."""
    root = Path(root)
    db = find_encrypted_db(root, index)
    if db is None:
        return KeySearchResult()
    return scan_streams(_folder_streams(root, extra_files), _read_page(db), label=str(db),
                        max_verify=max_verify, on_progress=on_progress, stop=stop, on_scan=on_scan)


def find_uin_in_memory(image: str | Path, sample_page: bytes | None = None, *,
                       on_progress: Callable[[int, int], None] | None = None,
                       stop: Callable[[], bool] | None = None,
                       max_verify: int = MAX_VERIFY,
                       on_scan: Callable[[int, int, str], None] | None = None) -> KeySearchResult:
    """Dò UIN trong ảnh RAM (ASCII và UTF-16LE), xác minh bằng trang đầu DB từ ảnh ổ cứng.

    Không có `sample_page` (chưa có DB mẫu) thì trả về danh sách ứng viên nhưng
    `verified=False` — người giám định cần DB mẫu để biết chắc khóa nào đúng.
    """
    image = Path(image)
    if not image.is_file():
        raise FileNotFoundError(f"Không tìm thấy ảnh RAM: {image}")
    streams = [(str(image), _file_chunks(image, _MAX_MEMORY))]
    return scan_streams(streams, sample_page, label=str(image), max_verify=max_verify,
                        on_progress=on_progress, stop=stop, on_scan=on_scan)


def find_zalo_root(index: FsIndex, base: Path) -> Path | None:
    """Thư mục ZaloData trong nguồn đã chọn (dùng chung logic với parser)."""
    return desktop_root(index, base)
