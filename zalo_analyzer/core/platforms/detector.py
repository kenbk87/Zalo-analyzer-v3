"""Nhận diện hệ điều hành của ảnh trích xuất."""
from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

from zalo_analyzer.config.constants import ANDROID_ZALO_SUFFIXES, IOS_FRONTBOARD_SUFFIX
from zalo_analyzer.core.evidence.fs_index import FsIndex
from zalo_analyzer.core.platforms.android import AndroidParser
from zalo_analyzer.core.platforms.base import ZaloParser
from zalo_analyzer.core.platforms.desktop import DesktopParser, desktop_root
from zalo_analyzer.core.platforms.ios import IOSParser


@dataclass(frozen=True)
class PlatformInfo:
    name: str
    base_dir: Path
    parser_cls: type[ZaloParser]


def detect_platform(index: FsIndex, folder: Path | None = None) -> PlatformInfo | None:
    # Zalo Desktop trước tiên: thư mục ZaloData/Database/_production không bao giờ trùng Android/iOS.
    root = desktop_root(index, Path(folder) if folder is not None else index.root)
    if root is not None:
        return PlatformInfo("desktop", root, DesktopParser)
    for suffix in ANDROID_ZALO_SUFFIXES:
        found = index.dirs_ending(suffix)
        if found:
            return PlatformInfo("android", min(found, key=lambda p: len(str(p))), AndroidParser)
    found = index.dirs_ending(IOS_FRONTBOARD_SUFFIX)
    if found:
        return PlatformInfo("ios", min(found, key=lambda p: len(str(p))), IOSParser)
    return None
