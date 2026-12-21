"""Quy tắc chọn file cần thiết cho phân tích Zalo (để không phải giải nén cả ảnh)."""
from __future__ import annotations

import re

from zalo_analyzer.config.constants import (
    ANDROID_CONTACT_BIN_FILES,
    ANDROID_MAIN_DB_NAME,
    ANDROID_MEDIA_ROOTS,
    ANDROID_ZALO_SUFFIXES,
    IOS_APP_STATE_DB,
    IOS_CHAT_DB,
    IOS_CHAT_DBS_DIR,
    IOS_CHATGROUP_DB,
    IOS_FRONTBOARD_SUFFIX,
    IOS_MEDIA_DIRS,
    IOS_PROFILE_DB,
    SQLITE_SUFFIXES,
)

_SIDECARS = ("-wal", "-shm", "-journal")
_ANDROID_BINS = {n.lower() for n in ANDROID_CONTACT_BIN_FILES}
_IOS_TOP_DBS = {IOS_PROFILE_DB.lower()}
_IOS_DOC_DBS = {IOS_CHAT_DB.lower(), IOS_CHATGROUP_DB.lower()}
_FRONTBOARD = "/" + IOS_FRONTBOARD_SUFFIX.lower() + "/"
# Nhóm tên thư mục ảnh/video/tệp của hộp cát iOS, dùng trong biểu thức so khớp đường dẫn.
IOS_MEDIA_NAMES = "(" + "|".join(IOS_MEDIA_DIRS) + ")"

# Kho LevelDB: Lưu trữ web của WebView (Chromium/WebKit) và KV riêng của Zalo trên di động.
_LDB_DATA_SUFFIXES = (".log", ".ldb", ".sst")
_WEB_STORAGE_DIRS = ("/local storage/leveldb/", "/session storage/leveldb/", "/indexeddb/", "/localstorage/")
_KV_STORE_DIRS = ("/documents/kvchat/", "/documents/kvs/", "/documents/kvwork/", "/documents/chat_dbs/",
                  "/documents/globalsearch/", "/documents/instantexternalcachedata/")
_MANIFEST_RE = re.compile(r"manifest-\d+$")
_IOS_CONTAINER = "/containers/data/application/"


def _core(base: str) -> str:
    for s in _SIDECARS:
        if base.endswith(s):
            return base[: -len(s)]
    return base


def _is_leveldb_evidence(key: str, core: str) -> bool:
    """Tệp của kho LevelDB (Lưu trữ web, KV riêng của Zalo) cần cho bước thu LevelDB."""
    if not (any(f"/{s}/" in key for s in ANDROID_ZALO_SUFFIXES) or _IOS_CONTAINER in key
            or "/zalodata/" in key):
        return False
    data = core == "current" or bool(_MANIFEST_RE.match(core)) or core.endswith(_LDB_DATA_SUFFIXES)
    if any(folder in key for folder in _WEB_STORAGE_DIRS):
        return data
    if any(folder in key for folder in _KV_STORE_DIRS):
        return data or core.endswith((".kv", ".kvs"))
    return _IOS_CONTAINER in key and "/documents/" in key and core.endswith((".kv", ".kvs"))


def is_zalo_relevant(key: str) -> bool:
    """key: đường dẫn chữ thường, phân tách bằng '/'. Gồm cả file -wal/-shm/-journal đi kèm DB."""
    k = "/" + key
    core = _core(key.rsplit("/", 1)[-1])

    # Zalo Desktop (Windows/macOS): ZaloData/Database/_production/<UID>/Core/Message/*.db
    if "/database/_production/" in k and core.endswith(SQLITE_SUFFIXES):
        return True

    if any(f"/{s}/" in k for s in ANDROID_ZALO_SUFFIXES):
        return (core == ANDROID_MAIN_DB_NAME or core in _ANDROID_BINS or core.endswith(SQLITE_SUFFIXES)
                or _is_leveldb_evidence(k, core))

    if _FRONTBOARD in k and core == IOS_APP_STATE_DB.lower():
        return True
    if core in _IOS_TOP_DBS:
        return True
    if core in _IOS_DOC_DBS and "/documents/" in k:
        return True
    if f"/{IOS_CHAT_DBS_DIR}/" in k and core.endswith(SQLITE_SUFFIXES):
        return True
    # Ảnh/video/tệp Zalo chép về (Documents/<uid>/image...) là nguồn đính kèm duy nhất của iOS, phải trích
    # xuất nguyên thư mục: quy tắc cũ chỉ lấy DB và LevelDB nên hồ sơ iOS luôn trống phần đính kèm.
    if AttachmentCollector.ios_media_prefix(k):
        return True
    return _is_leveldb_evidence(k, core)


class AttachmentCollector:
    """Ghi nhận (không giải nén) vị trí tệp đính kèm trong archive trong lúc quét.

    Danh sách thư mục nằm ở ANDROID_MEDIA_ROOTS (Pictures/Zalo, Movies/Zalo, Zalo/Pictures, files của ứng
    dụng...). Chỉ ghi NHỮNG thư mục thật sự có tệp trong ảnh và chỉ ghi tên tệp dưới các thư mục đó, nên
    quét ảnh lớn không tốn thêm RAM.
    """

    _ios_docs = re.compile(r"^(.*?/documents/(\d+))/", re.I)   # Documents/<mã tài khoản>/...
    # iOS: ảnh/video/tệp Zalo chép về nằm ngay trong hộp cát ứng dụng, ở Documents/<uid>/{image,video,file}
    # (bản sao lưu lược bớt đoạn <uid>). Nhận theo HẬU TỐ thư mục thay vì số thư mục cố định.
    _ios_media = re.compile(r"^(.*?/documents/(?:[^/]+/)?" + IOS_MEDIA_NAMES + r")(?:/|$)", re.I)

    def __init__(self) -> None:
        # (ưu tiên trong ANDROID_MEDIA_ROOTS, nhãn, tiền tố thư mục trong archive) - thứ tự chỉ để sắp xếp
        self.media: list[tuple[int, str, str]] = []
        self.ios_documents: dict[int, str] = {}
        self.media_names: list[str] = []      # mọi tệp dưới các thư mục trên (để đối chiếu đính kèm)
        self._prefixes: set[str] = set()
        self._names: set[str] = set()

    @property
    def android_media(self) -> str | None:
        """Tiền tố thư mục media Android đầu tiên (giữ tương thích với mã đọc cũ)."""
        best = min(self.media, default=None, key=lambda m: m[0])
        return best[2] if best else None

    def media_roots(self) -> list[tuple[str, str]]:
        """[(nhãn, tiền tố trong archive)] theo đúng thứ tự ưu tiên của ANDROID_MEDIA_ROOTS."""
        return [(label, prefix) for _p, label, prefix in sorted(self.media, key=lambda m: m[0])]

    def feed(self, rel: str) -> None:
        low = rel.lower()
        for priority, (label, suffix) in enumerate(ANDROID_MEDIA_ROOTS):
            end = self._root_end(low, suffix)
            if end is not None:
                self._add_root(priority, label, rel[:end])
                self._add_name(rel)
                return
        m = self._ios_docs.match(rel)
        if m:
            self.ios_documents.setdefault(int(m.group(2)), m.group(1))
            self._add_name(rel)
            return
        m = self._ios_media.match(rel)
        if m:
            self._add_root(len(ANDROID_MEDIA_ROOTS), f"Documents/{m.group(2)}", m.group(1))
            self._add_name(rel)

    @classmethod
    def ios_media_prefix(cls, key: str) -> str | None:
        """Tiền tố thư mục ảnh/video/tệp iOS chứa `key` (đường dẫn chữ thường, "/"), None nếu không có."""
        m = cls._ios_media.match(key)
        return m.group(1) if m else None

    @staticmethod
    def _root_end(low: str, suffix: str) -> int | None:
        """Vị trí kết thúc thư mục có đuôi `suffix` trong đường dẫn (None nếu không có)."""
        i = low.find("/" + suffix + "/")
        return None if i < 0 else i + 1 + len(suffix)

    def _add_root(self, priority: int, label: str, prefix: str) -> None:
        key = prefix.lower()
        if key in self._prefixes:
            return
        self._prefixes.add(key)
        used = {lab.lower() for _p, lab, _pref in self.media}
        if label.lower() in used:                     # hai thư mục cùng tên (vd. bản Zalo cũ và mới)
            n = 2
            while f"{label} ({n})".lower() in used:
                n += 1
            label = f"{label} ({n})"
        self.media.append((priority, label, prefix))

    def _add_name(self, rel: str) -> None:
        if rel not in self._names:
            self._names.add(rel)
            self.media_names.append(rel)
