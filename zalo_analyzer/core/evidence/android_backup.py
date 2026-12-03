"""Đọc ảnh Android Backup (.ab) do adb backup tạo ra.

File .ab = dòng tiêu đề văn bản ("ANDROID BACKUP", phiên bản, cờ nén, thuật toán mã hóa) rồi
đến luồng tar (có thể nén zlib) chứa dữ liệu từng ứng dụng. Ta chỉ trích xuất các mục của gói
Zalo rồi đổi đường dẫn sao lưu về cây quen thuộc của ảnh Full File System:
  apps/com.zing.zalo/db/zalo            -> data/data/com.zing.zalo/databases/zalo
  apps/com.zing.zalo/f/...              -> data/data/com.zing.zalo/files/...
  apps/com.zing.zalo/ef/...             -> sdcard/Android/data/com.zing.zalo/files/...
Nhờ vậy parser Zalo Android hiện có dùng lại được mà không cần nhánh mã riêng.

Chỉ nhận bản sao lưu KHÔNG mã hóa (mặc định của adb backup). Bản mã hóa cần mật khẩu,
công cụ báo lỗi rõ ràng thay vì giải nén sai.
"""
from __future__ import annotations

import io
import tarfile
import zlib
from dataclasses import dataclass
from pathlib import Path

from zalo_analyzer.config.constants import (
    ANDROID_BACKUP_DOMAINS, ANDROID_BACKUP_MAGIC, ANDROID_BACKUP_PACKAGES,
)
from zalo_analyzer.core.evidence.archive import safe_relative
from zalo_analyzer.core.evidence.extractor import to_long_path
from zalo_analyzer.core.reporter import NULL_REPORTER, Reporter


class AndroidBackupError(Exception):
    """File không phải Android Backup hoặc luồng tar hỏng."""


class AndroidBackupLockedError(AndroidBackupError):
    """Ảnh Android Backup có mật khẩu; chưa hỗ trợ giải mã."""


@dataclass(frozen=True)
class BackupHeader:
    version: int
    compressed: bool
    encryption: str


def is_android_backup(path: str | Path) -> bool:
    p = Path(path)
    if not p.is_file():
        return False
    try:
        with open(p, "rb") as fh:
            return fh.read(len(ANDROID_BACKUP_MAGIC) + 1) == ANDROID_BACKUP_MAGIC + b"\n"
    except OSError:
        return False


def read_header(fp) -> BackupHeader:
    """Đọc tiêu đề .ab; bỏ qua phần mô tả mã hóa nếu có và báo lỗi vì chưa hỗ trợ."""
    magic = fp.readline(64)
    if magic.rstrip(b"\r\n") != ANDROID_BACKUP_MAGIC:
        raise AndroidBackupError("Không phải file Android Backup")
    try:
        version = int(fp.readline(16).strip() or b"1")
        compressed = fp.readline(16).strip() == b"1"
        encryption = fp.readline(64).strip().decode("ascii", "replace")
    except (ValueError, OSError) as exc:
        raise AndroidBackupError(f"Tiêu đề Android Backup không hợp lệ: {exc}") from exc
    if encryption.lower() != "none":
        raise AndroidBackupLockedError(
            "Ảnh Android Backup được tạo có mật khẩu (mã hóa " + encryption + "). "
            "Hãy tạo lại bằng adb backup không đặt mật khẩu, hoặc giải mã bằng công cụ chuyên dụng.")
    return BackupHeader(version, compressed, encryption)


class _ZlibReader(io.RawIOBase):
    """Bọc luồng zlib thô (không phải gzip) để tarfile đọc tuần tự."""

    def __init__(self, fp) -> None:
        self._fp = fp
        self._inflater = zlib.decompressobj()
        self._buf = b""
        self._eof = False

    def readable(self) -> bool:
        return True

    def readinto(self, target) -> int:
        while not self._buf:
            if self._eof:
                return 0
            chunk = self._fp.read(1 << 20)
            if chunk:
                try:
                    self._buf = self._inflater.decompress(chunk)
                except zlib.error as exc:
                    raise AndroidBackupError(f"Luồng nén zlib hỏng: {exc}") from exc
            else:
                try:
                    self._buf = self._inflater.flush()
                except zlib.error as exc:
                    raise AndroidBackupError(f"Luồng nén zlib hỏng: {exc}") from exc
                self._eof = True
        n = min(len(target), len(self._buf))
        target[:n] = self._buf[:n]
        self._buf = self._buf[n:]
        return n


def map_member(name: str) -> str | None:
    """Đường dẫn trong .ab -> đường dẫn tương đối trong thư mục làm việc; None nếu bỏ qua."""
    rel = safe_relative(name)
    if not rel:
        return None
    parts = rel.split("/")
    low = rel.lower()
    if parts[0].lower() == "shared":
        inner = "/".join(parts[1:])
        if any(k in low for k in ("pictures/zalo", "movies/zalo", "dcim/zalo",
                                  "zalo/pictures", "zalo/movies", "zalo/voice",
                                  "zalo/files", "downloads/zalo")):
            return "sdcard/" + inner
        return None
    if parts[0].lower() != "apps" or len(parts) < 3:
        return None
    pkg = parts[1]
    if pkg.lower() not in {p.lower() for p in ANDROID_BACKUP_PACKAGES}:
        return None
    rest = parts[2:]
    if rest[0].lower() == "_manifest":
        return None
    domain = rest[0].lower()
    tail = rest[1:]
    if domain == "ef":
        return "sdcard/Android/data/" + pkg + "/files/" + "/".join(tail)
    folder = ANDROID_BACKUP_DOMAINS.get(domain)
    if folder is None:
        return "data/data/" + pkg + "/" + "/".join(rest)
    if folder:
        return "data/data/" + pkg + "/" + folder + "/" + "/".join(tail)
    return "data/data/" + pkg + "/" + "/".join(tail)


def extract_zalo(backup: str | Path, dest: str | Path,
                 reporter: Reporter = NULL_REPORTER) -> dict:
    """Trích xuất các mục Zalo trong .ab vào `dest`; trả về thống kê."""
    backup = Path(backup)
    if not is_android_backup(backup):
        raise AndroidBackupError("Không phải file Android Backup (.ab)")
    total = backup.stat().st_size or 1
    dest = Path(dest)
    stats = {"entries": 0, "selected": 0, "bytes": 0}
    with open(backup, "rb") as raw:
        header = read_header(raw)
        stream = raw
        if header.compressed:
            stream = io.BufferedReader(_ZlibReader(raw), buffer_size=1 << 20)
        try:
            tf = tarfile.open(fileobj=stream, mode="r|")
        except tarfile.TarError as exc:
            raise AndroidBackupError(f"Không đọc được luồng tar trong .ab: {exc}") from exc
        with tf:
            for member in tf:
                stats["entries"] += 1
                if not member.isfile():
                    continue
                target = map_member(member.name)
                if not target:
                    continue
                src = tf.extractfile(member)
                if src is None:
                    continue
                out = Path(to_long_path(dest)) / target
                out.parent.mkdir(parents=True, exist_ok=True)
                with src, open(out, "wb") as fh:
                    while True:
                        chunk = src.read(1 << 20)
                        if not chunk:
                            break
                        fh.write(chunk)
                        stats["bytes"] += len(chunk)
                stats["selected"] += 1
                if stats["selected"] % 50 == 0:
                    reporter.status("Trích xuất Zalo: {:,} tệp".format(stats['selected']))
                try:
                    reporter.emit(round(raw.tell() / total * 100, 2))
                except OSError:
                    pass
    reporter.log("Android Backup: {:,} mục; trích xuất {:,} tệp Zalo".format(
        stats['entries'], stats['selected']))
    if not stats['selected']:
        raise AndroidBackupError(
            "Không thấy dữ liệu Zalo (apps/com.zing.zalo) trong ảnh Android Backup. "
            "Hãy chắc chắn bản sao lưu có chọn ứng dụng Zalo.")
    return stats
