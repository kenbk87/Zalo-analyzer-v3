"""Nguồn bằng chứng Zalo Desktop mà giám định viên thực sự thu được.

Trong thực tế, bằng chứng là ảnh ổ cứng của máy đã cài Zalo Desktop (ảnh NTFS thô
.dd/.img/.raw, ảnh EnCase .E01/.Ex01 — đọc trực tiếp, có thể kèm thư mục đã trích xuất
hoặc ảnh nén ZIP/TAR) và ảnh RAM.
Module này biến ảnh ổ cứng thành các thao tác thống nhất:

  * dò thư mục ZaloData và danh sách tài khoản/CSDL hội thoại;
  * lấy trang đầu một DB hội thoại để xác minh khóa (mẫu);
  * phát các luồng dữ liệu có khả năng chứa UIN (nhật ký, LevelDB, pagefile.sys…);
  * dựng cây tối thiểu (`ZaloData/Database/_production/…/Core/Message`) từ ảnh thô để
    pipeline phân tích hiện có chạy nguyên vẹn.

Người giám định không phải chọn từng tệp: chỉ trỏ tới ảnh, phần mềm tự dò.
"""
from __future__ import annotations

import os
import re
import tempfile
from collections.abc import Callable, Iterator
from dataclasses import dataclass, field
from pathlib import Path
from shutil import rmtree

from zalo_analyzer.core.evidence.archive import ArchiveReader
from zalo_analyzer.core.evidence.desktop_key import KeySearchResult, check_page, scan_streams
from zalo_analyzer.core.evidence.ewf import EwfImage, is_ewf_image
from zalo_analyzer.core.evidence.fs_index import FsIndex
from zalo_analyzer.core.evidence.ntfs import Entry, NtfsError, NtfsImage
from zalo_analyzer.core.evidence.sqlcipher import SQLCIPHER_PAGE_SIZE, is_plain_head
from zalo_analyzer.core.platforms.desktop import desktop_root, local_desktop_root

KIND_FOLDER = "folder"
KIND_ARCHIVE = "archive"
KIND_IMAGE = "image"
KIND_UNKNOWN = "unknown"

KIND_LABELS = {
    KIND_FOLDER: "Thư mục đã trích xuất",
    KIND_ARCHIVE: "Ảnh nén (ZIP/TAR)",
    KIND_IMAGE: "Ảnh ổ cứng (NTFS thô/E01)",
    KIND_UNKNOWN: "Không nhận dạng được",
}

_DB_RE = re.compile(r"(?:^|[\\/])_production[\\/](?P<uid>[^\\/]+)[\\/]core[\\/]message[\\/](?P<name>[^\\/]+\.db)$",
                    re.IGNORECASE)
_AUX_RE = re.compile(
    r"(?:^|[\\/])_production[\\/](?P<uid>[^\\/]+)[\\/]core[\\/]message[\\/](?P<name>[^\\/]+\.db)"
    r"(?P<aux>-wal|-shm|-journal)$", re.IGNORECASE)
# DB phụ của Zalo PC (không phải DB hội thoại): Index.db giữ danh bạ, nhóm, nhãn dán.
_META_RE = re.compile(r"_production[\\/](?P<uid>[^\\/]+)[\\/](?P<rel>(?:core[\\/])?index\.db(?:-wal|-shm|-journal)?)$",
                      re.IGNORECASE)
# Ảnh/tệp đính kèm Zalo PC: ZaloData/media/<UIN>/ZaloDownloads/... (kiểm chứng trên ảnh thật: 10.648 tệp).
_MEDIA_RE = re.compile(r"(?:^|[\\/])ZaloData[\\/](?P<rel>media[\\/].+)$", re.IGNORECASE)
_MEMORY_NAMES = {"pagefile.sys", "hiberfil.sys", "swapfile.sys"}
_TEXT_SUFFIXES = {".log", ".txt", ".json", ".ldb", ".sst", ".manifest", ".ini", ".xml", ".dat",
                  ".sqlite", ".sqlite3", ".smdb", ".db"}
_TEXT_NAMES = {"cookies", "cookies-journal", "history", "history-journal", "preferences", "local state",
               "lock", "login data", "network persistent state", "transportsecurity", "sharedstorage"}
_SKIP_SUFFIXES = {".jpg", ".jpeg", ".png", ".gif", ".webp", ".mp4", ".mov", ".mp3", ".m4a", ".zip",
                  ".rar", ".7z", ".exe", ".dll", ".pdb", ".ttf", ".woff", ".woff2"}
_MAX_TEXT = 2 * 1024 * 1024 * 1024        # quét tới 2 GB mỗi tệp (đủ cho pagefile.sys)


def is_ntfs_image(path: str | Path) -> bool:
    """True nếu tệp mở đầu bằng boot sector NTFS (ảnh ổ cứng thô)."""
    try:
        with open(path, "rb") as f:
            head = f.read(11)
    except OSError:
        return False
    return head[3:11] == b"NTFS    "


def is_ewf_image_file(path: str | Path) -> bool:
    """True nếu tệp là phân đoạn ảnh EnCase (E01/Ex01)."""
    return is_ewf_image(path)


def is_disk_image(path: str | Path) -> bool:
    """True nếu tệp là ảnh ổ cứng đọc trực tiếp được (NTFS thô hoặc E01/Ex01)."""
    return is_ntfs_image(path) or is_ewf_image(path)


def detect_kind(path: str | Path) -> str:
    """Loại nguồn: thư mục, ảnh nén, ảnh ổ cứng (NTFS thô/E01) hoặc không nhận dạng được."""
    target = Path(path)
    if target.is_dir():
        return KIND_FOLDER
    if not target.is_file():
        return KIND_UNKNOWN
    if is_disk_image(target):
        return KIND_IMAGE
    try:
        ArchiveReader(target)
    except (ValueError, FileNotFoundError, OSError):
        return KIND_UNKNOWN
    return KIND_ARCHIVE


def _wanted_text(relative_lower: str, size: int, context_lower: str = "") -> bool:
    """Tệp văn bản/cấu hình có khả năng chứa UIN (trong phạm vi dữ liệu Zalo)."""
    name = relative_lower.rsplit("/", 1)[-1]
    if size <= 0 or size > _MAX_TEXT:
        return False
    suffix = Path(name).suffix
    if suffix in _SKIP_SUFFIXES:
        return False
    scope = relative_lower + "|" + context_lower
    if not ("zalodata" in scope or "_production" in scope or "zalo" in scope):
        return False
    return (suffix in _TEXT_SUFFIXES or name in _TEXT_NAMES or "leveldb" in relative_lower
            or "local storage" in relative_lower or "session storage" in relative_lower)


@dataclass
class DesktopEvidence:
    """Ảnh ổ cứng/thư mục bằng chứng đã được dò sẵn dữ liệu Zalo Desktop."""

    path: Path
    kind: str
    accounts: list[str] = field(default_factory=list)
    databases: int = 0
    root_label: str = ""
    notes: list[str] = field(default_factory=list)
    _root: Path | None = field(default=None, repr=False)
    _ntfs: NtfsImage | None = field(default=None, repr=False)
    _ewf: EwfImage | None = field(default=None, repr=False)
    _temp: Path | None = field(default=None, repr=False)
    _db_entries: list[tuple[Entry, str, str]] = field(default_factory=list, repr=False)
    _aux_entries: list[tuple[Entry, str, str]] = field(default_factory=list, repr=False)
    _meta_entries: list[tuple[Entry, str, str]] = field(default_factory=list, repr=False)
    _db_paths: list[Path] = field(default_factory=list, repr=False)
    media_copied: int = 0             # số tệp ảnh/tài liệu đã chép ra thư mục làm việc khi dựng cây

    # ------------------------------------------------------------ khởi tạo
    @classmethod
    def open(cls, path: str | Path, index: FsIndex | None = None) -> DesktopEvidence:
        """Mở nguồn bằng chứng và dò sẵn ZaloData/CSDL hội thoại."""
        target = Path(path)
        kind = detect_kind(target)
        evidence = cls(path=target, kind=kind)
        try:
            if kind == KIND_IMAGE:
                evidence._open_image()
            elif kind == KIND_ARCHIVE:
                evidence._open_archive()
            elif kind == KIND_FOLDER:
                evidence._open_folder(index, target)
        except (NtfsError, ValueError, OSError):
            evidence.close()
            raise
        return evidence

    def _open_folder(self, index: FsIndex | None, base: Path | None = None) -> None:
        base_path = base or self.path
        root = local_desktop_root(base_path)
        if root is None and index is not None:
            root = desktop_root(index, base_path)
        self._root = root or base_path
        self._db_paths = self._folder_dbs(self._root)
        self.accounts = self._folder_accounts(self._root)
        self.databases = len(self._db_paths)
        self.root_label = str(self._root)

    def _open_archive(self) -> None:
        temp = Path(tempfile.mkdtemp(prefix="zalo_disk_"))
        self._temp = temp
        reader = ArchiveReader(self.path)
        reader.extract_selected(
            lambda rel: _wanted_text(rel.lower(), 1) or ("_production" in rel.lower() and rel.lower().endswith(".db")),
            temp,
        )
        self._open_folder(None, temp)
        self.kind = KIND_ARCHIVE

    def _open_image(self) -> None:
        stream = None
        if is_ewf_image(self.path):        # ảnh EnCase: giải nén chunk ngay khi đọc
            self._ewf = stream = EwfImage(self.path)
            self.notes.extend(self._ewf.warnings)
            if self._ewf.bad_chunks:
                self.notes.append(f"{self._ewf.bad_chunks} chunk hỏng trong ảnh E01")
        self._ntfs = NtfsImage(self.path, stream=stream)
        entries: list[tuple[Entry, str, str]] = []
        aux: list[tuple[Entry, str, str]] = []
        meta: list[tuple[Entry, str, str]] = []
        for file_entry in self._ntfs.files():
            normal = file_entry.path.replace("\\", "/")
            match = _DB_RE.search(normal)
            if match is not None:
                entries.append((file_entry, match.group("uid"), match.group("name")))
                continue
            extra = _AUX_RE.search(normal)
            if extra is not None:          # -wal/-journal/-shm đi kèm DB hội thoại
                aux.append((file_entry, extra.group("uid"), extra.group("name") + extra.group("aux")))
                continue
            side = _META_RE.search(normal)
            if side is not None:           # Index.db: danh bạ, nhóm, nhãn dán
                meta.append((file_entry, side.group("uid"), side.group("rel").replace("\\", "/")))
        if not entries:                       # đường dẫn ghép lỗi: nhận theo tên DB hội thoại
            for file_entry in self._ntfs.files():
                normal = file_entry.path.replace("\\", "/").lower()
                if "message" in normal and file_entry.name.lower().endswith(".db"):
                    entries.append((file_entry, "0", file_entry.name))
        self._db_entries = entries
        self._aux_entries = aux
        self._meta_entries = meta
        self.databases = len(entries)
        self.accounts = sorted({uid for _entry, uid, _name in entries})
        self.root_label = str(self.path)

    # ------------------------------------------------------------ truy vấn
    @staticmethod
    def _folder_dbs(root: Path) -> list[Path]:
        out: list[Path] = []
        for base, _dirs, files in os.walk(root):
            parts = [part.lower() for part in Path(base).parts]
            if "_production" in parts and "message" in parts:
                out.extend(Path(base) / name for name in files if name.lower().endswith(".db"))
        return out

    @staticmethod
    def _folder_accounts(root: Path) -> list[str]:
        accounts: set[str] = set()
        for part in root.rglob("_production"):
            if not part.is_dir():
                continue
            accounts.update(child.name for child in part.iterdir() if child.is_dir())
        return sorted(accounts)

    def describe(self) -> str:
        """Mô tả ngắn gọn cho giao diện."""
        if self.kind == KIND_UNKNOWN:
            return ("Không nhận dạng được ảnh (cần ảnh EnCase .E01/.Ex01/.L01, ảnh NTFS thô "
                    ".dd/.img/.raw, thư mục đã trích xuất hoặc ZIP/TAR)")
        label = KIND_LABELS.get(self.kind, self.kind)
        if not self.databases:
            return f"{label} • không thấy dữ liệu Zalo Desktop"
        accounts = ", ".join(self.accounts[:4]) + ("…" if len(self.accounts) > 4 else "")
        who = accounts or "không rõ"
        base = f"{label} • {self.databases} DB hội thoại • tài khoản {who}"
        return base + (f" • {self.notes[0]}" if self.notes else "")

    def sample_page(self) -> tuple[bytes, str]:
        """(trang đầu DB hội thoại mã hóa, nhãn DB) — dùng để xác minh khóa."""
        plain_fallback: tuple[bytes, str] = (b"", "")
        if self.kind == KIND_IMAGE and self._ntfs is not None:
            for entry, _uid, name in self._db_entries:
                page = self._ntfs.read_head(entry, SQLCIPHER_PAGE_SIZE)
                if len(page) < SQLCIPHER_PAGE_SIZE:
                    continue
                if not is_plain_head(page):
                    return page, name
                if not plain_fallback[0]:
                    plain_fallback = (page, name)
            return plain_fallback
        for db in self._db_paths:
            try:
                with open(db, "rb") as f:
                    page = f.read(SQLCIPHER_PAGE_SIZE)
            except OSError:
                continue
            if len(page) < SQLCIPHER_PAGE_SIZE:
                continue
            if not is_plain_head(page):
                return page, str(db)
            if not plain_fallback[0]:
                plain_fallback = (page, str(db))
        return plain_fallback

    def check(self, key: str) -> str:
        """Kiểm tra khóa với DB mẫu: "ok" | "wrong" | "plain" | "no_db"."""
        page, _label = self.sample_page()
        return check_page(page, key)

    def text_sources(self) -> Iterator[tuple[str, Iterator[bytes]]]:
        """Các luồng dữ liệu có khả năng chứa UIN (nhật ký, LevelDB, pagefile.sys…)."""
        if self.kind == KIND_IMAGE and self._ntfs is not None:
            for entry in self._ntfs.files():
                normal = entry.path.replace("\\", "/")
                lower = normal.lower()
                if entry.name.lower() in _MEMORY_NAMES:
                    yield normal, self._ntfs.iter_bytes(entry)
                    continue
                if _wanted_text(lower, entry.size):
                    yield normal, self._ntfs.iter_bytes(entry)
            return
        root = self._root or self.path
        context = str(root).replace("\\", "/").lower()
        for file_path in sorted(root.rglob("*")):
            if not file_path.is_file():
                continue
            relative = file_path.relative_to(root).as_posix().lower()
            name = file_path.name.lower()
            if name in _MEMORY_NAMES:
                yield str(file_path), _file_chunks(file_path)
                continue
            try:
                size = file_path.stat().st_size
            except OSError:
                continue
            if _wanted_text(relative, size, context):
                yield str(file_path), _file_chunks(file_path)

    def find_key(self, *, on_progress: Callable[[int, int], None] | None = None,
                 stop: Callable[[], bool] | None = None,
                 on_scan: Callable[[int, int, str], None] | None = None) -> KeySearchResult:
        """Tự dò khóa trong toàn bộ ảnh (không cần chọn từng tệp).

        `on_scan(đã đọc, số ứng viên, tên tệp)` chạy trong lúc quét dữ liệu để giao diện thấy
        được tiến độ dù chưa tới bước thử khóa.
        """
        page, label = self.sample_page()
        return scan_streams(self.text_sources(), page or None, label=label,
                            on_progress=on_progress, stop=stop, on_scan=on_scan)

    # ------------------------------------------------------------ dựng cây
    def media_entries(self) -> list[tuple[Entry, str]]:
        """[(tệp, đường dẫn tương đối tính từ ZaloData)] của thư mục ảnh/tệp đính kèm (`media`).

        Toàn bộ ảnh/video/tệp tải về nằm ở đây (ảnh thật: 10.648 tệp / 7,37 GB). Trước đây bước dựng cây
        bỏ qua hoàn toàn thư mục này nên hồ sơ phân tích từ ảnh luôn có 0 tệp đính kèm dù tệp vẫn nằm
        trong ảnh — đó là lý do báo cáo xuất ra không kèm được tệp nào.
        """
        if self.kind != KIND_IMAGE or self._ntfs is None:
            return []
        out: list[tuple[Entry, str]] = []
        for entry in self._ntfs.files():
            normal = entry.path.replace("\\", "/")
            match = _MEDIA_RE.search(normal)
            if match is not None:
                out.append((entry, match.group("rel")))
        return out

    def materialize(self, dest: str | Path, stop: Callable[[], bool] | None = None,
                    with_media: bool = True) -> Path | None:
        """Dựng cây ZaloData tối thiểu (DB hội thoại + -wal/-journal/-shm) từ ảnh để phân tích.

        `with_media` chép thêm thư mục `media` (ảnh/tệp đính kèm) đúng cấu trúc thư mục con: thiếu nó thì
        bộ đọc không đối chiếu được tệp nào và báo cáo xuất ra không có tệp đính kèm.
        """
        if self.kind != KIND_IMAGE or self._ntfs is None:
            return self._root
        out = Path(dest)
        written = 0
        for entry, uid, name in self._db_entries:
            target = out / "ZaloData" / "Database" / "_production" / uid / "Core" / "Message" / name
            if self._ntfs.copy_to(entry, target, stop) == 0:
                if stop is not None and stop():
                    return None
                continue
            written += 1
        for entry, uid, name in self._aux_entries:
            target = out / "ZaloData" / "Database" / "_production" / uid / "Core" / "Message" / name
            if self._ntfs.copy_to(entry, target, stop) == 0 and stop is not None and stop():
                return None
        for entry, uid, rel in self._meta_entries:
            target = out / "ZaloData" / "Database" / "_production" / uid / rel
            if self._ntfs.copy_to(entry, target, stop) == 0 and stop is not None and stop():
                return None
        if with_media:
            self.media_copied = self._materialize_media(out / "ZaloData", stop)
        return out if written else None

    def _materialize_media(self, zalo_root: Path, stop: Callable[[], bool] | None) -> int:
        """Chép thư mục `media` (ảnh/video/tệp) ra thư mục làm việc. -> số tệp đã chép.

        Giữ nguyên đường dẫn con: bộ đọc đối chiếu theo TÊN tệp, nhưng tên trùng nhau giữa các hội thoại
        là chuyện bình thường, nên giữ đúng cây `media/<UIN>/ZaloDownloads/<loại>/...` để không ghi đè.
        """
        if self._ntfs is None:
            return 0
        copied = 0
        for entry, rel in self.media_entries():
            target = zalo_root.joinpath(*rel.split("/"))
            if self._ntfs.copy_to(entry, target, stop) == 0:
                if stop is not None and stop():
                    return copied
                continue
            copied += 1
        return copied

    def close(self) -> None:
        if self._ntfs is not None:
            self._ntfs.close()
            self._ntfs = None
        if self._ewf is not None:
            self._ewf.close()
            self._ewf = None
        if self._temp is not None:
            rmtree(self._temp, ignore_errors=True)
            self._temp = None

    def __enter__(self) -> DesktopEvidence:
        return self

    def __exit__(self, *exc: object) -> None:
        self.close()


def _file_chunks(path: Path) -> Iterator[bytes]:
    """Đọc tệp theo khối 4 MB."""
    try:
        with open(path, "rb") as f:
            while True:
                chunk = f.read(4 * 1024 * 1024)
                if not chunk:
                    return
                yield chunk
    except OSError:
        return


def open_evidence(path: str | Path, index: FsIndex | None = None) -> DesktopEvidence:
    """Mở ảnh/thư mục bằng chứng (bao gồm tự dò ZaloData)."""
    return DesktopEvidence.open(path, index)
