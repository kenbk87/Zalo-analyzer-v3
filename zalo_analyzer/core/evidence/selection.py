"""Quy tắc chọn file cần thiết cho phân tích Zalo (để không phải giải nén cả ảnh)."""
from __future__ import annotations

import re

from zalo_analyzer.config.constants import (
    ANDROID_CONTACT_BIN_FILES, ANDROID_MAIN_DB_NAME, ANDROID_MEDIA_SUFFIX, ANDROID_ZALO_SUFFIXES,
    IOS_APP_STATE_DB, IOS_CHAT_DB, IOS_CHATGROUP_DB, IOS_CHAT_DBS_DIR, IOS_FRONTBOARD_SUFFIX, IOS_PROFILE_DB,
)

_SIDECARS = ("-wal", "-shm", "-journal")
_ANDROID_BINS = {n.lower() for n in ANDROID_CONTACT_BIN_FILES}
_IOS_TOP_DBS = {IOS_PROFILE_DB.lower()}
_IOS_DOC_DBS = {IOS_CHAT_DB.lower(), IOS_CHATGROUP_DB.lower()}
_FRONTBOARD = "/" + IOS_FRONTBOARD_SUFFIX.lower() + "/"


def _core(base: str) -> str:
    for s in _SIDECARS:
        if base.endswith(s):
            return base[: -len(s)]
    return base


def is_zalo_relevant(key: str) -> bool:
    """key: đường dẫn chữ thường, phân tách bằng '/'. Gồm cả file -wal/-shm/-journal đi kèm DB."""
    k = "/" + key
    core = _core(key.rsplit("/", 1)[-1])

    if any(f"/{s}/" in k for s in ANDROID_ZALO_SUFFIXES):
        return core == ANDROID_MAIN_DB_NAME or core in _ANDROID_BINS or core.endswith(".db")

    if _FRONTBOARD in k and core == IOS_APP_STATE_DB.lower():
        return True
    if core in _IOS_TOP_DBS:
        return True
    if core in _IOS_DOC_DBS and "/documents/" in k:
        return True
    return f"/{IOS_CHAT_DBS_DIR}/" in k and core.endswith(".db")


class AttachmentCollector:
    """Ghi nhận (không giải nén) vị trí tệp đính kèm trong archive trong lúc quét."""
    _ios_docs = re.compile(r"^(.*?/documents/(\d+))/", re.I)
    _media_marker = ANDROID_MEDIA_SUFFIX + "/"

    def __init__(self) -> None:
        self.android_media: str | None = None
        self.ios_documents: dict[int, str] = {}
        self.media_names: list[str] = []      # mọi tệp dưới thư mục media/documents của Zalo (để đối chiếu đính kèm)

    def feed(self, rel: str) -> None:
        low = rel.lower()
        if self.android_media is None and self._media_marker in low:
            i = low.find(self._media_marker)
            if "media" in low[:i] and (i == 0 or low[i - 1] == "/"):
                self.android_media = rel[: i + len(ANDROID_MEDIA_SUFFIX)]
        if self.android_media is not None and low.startswith(self.android_media.lower() + "/"):
            self.media_names.append(rel)
        if "/documents/" in low:
            m = self._ios_docs.match(rel)
            if m:
                self.ios_documents.setdefault(int(m.group(2)), m.group(1))
                self.media_names.append(rel)
