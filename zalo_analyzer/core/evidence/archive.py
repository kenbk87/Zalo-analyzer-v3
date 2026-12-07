"""Đọc trực tiếp từ file ảnh nén (.zip / .tar / .tar.gz) mà KHÔNG giải nén toàn bộ.

* Duyệt danh sách mục trong một lượt, chỉ ghi ra đĩa những file thỏa `predicate`.
* ZIP: đọc central directory và truy cập ngẫu nhiên, nên rất nhanh.
* TAR: duyệt tuần tự một lượt (tar.gz buộc phải giải nén luồng một lần, nhưng không ghi gì
  ngoài các file được chọn).
"""
from __future__ import annotations

import os
import re
import shutil
import tarfile
import zipfile
from collections.abc import Callable, Generator
from dataclasses import dataclass
from pathlib import Path
from typing import IO

from zalo_analyzer.core.evidence.extractor import to_long_path
from zalo_analyzer.core.reporter import NULL_REPORTER, Reporter

_ILLEGAL_WIN = re.compile(r'[*?:"<>|\r\n]')


def safe_relative(name: str) -> str | None:
    """Chuẩn hóa tên mục: '/', không có '..' hay đường dẫn tuyệt đối. Không an toàn -> None."""
    parts = [p for p in name.replace("\\", "/").split("/") if p not in ("", ".")]
    if not parts or ".." in parts:
        return None
    if os.name == "nt":
        parts = [_ILLEGAL_WIN.sub("_", p) for p in parts]
    return "/".join(parts)


@dataclass
class ScanStats:
    entries: int = 0
    selected: int = 0
    bytes_total: int = 0
    bytes_selected: int = 0
    skipped_unsafe: int = 0
    saw_manifest: bool = False   # có Manifest.db của sao lưu iTunes (dò luôn trong lượt quét)


def _mb(n: int) -> str:
    return f"{n / 1024 / 1024:,.1f} MB"


def _forget_members(tf: tarfile.TarFile) -> None:
    """Bỏ danh sách TarInfo mà tarfile tự giữ lại sau mỗi mục.

    TarFile.members tích lũy mọi mục đã đọc; ảnh điện thoại hàng trăm nghìn mục ngốn hàng trăm MB RAM
    mà lượt quét không cần đến. Danh sách không có trong typeshed nên lấy qua getattr.
    """
    members = getattr(tf, "members", None)
    if isinstance(members, list):
        members.clear()


class ArchiveReader:
    def __init__(self, path: str | Path):
        self.path = Path(path)
        if not self.path.is_file():
            raise FileNotFoundError(f"Không tìm thấy file ảnh: {self.path}")
        if zipfile.is_zipfile(self.path):
            self.kind = "zip"
        elif tarfile.is_tarfile(self.path):
            self.kind = "tar"
        else:
            raise ValueError("Định dạng không được hỗ trợ (chỉ .zip hoặc .tar/.tar.gz)")

    # -- duyệt mục --------------------------------------------------------------
    def _iter(self) -> Generator[tuple[str, int, Callable[[], IO[bytes]], float], None, None]:
        """Sinh (tên, kích thước, hàm mở file, tiến độ 0..1). Chỉ gọi hàm mở với mục được chọn.

        Trả về Generator (không phải Iterator) để người gọi đóng được sớm bằng .close()
        khi đã tìm đủ mục — nhờ vậy không phải đọc hết ảnh nén.
        """
        if self.kind == "zip":
            with zipfile.ZipFile(self.path) as zf:
                infos = zf.infolist()
                for i, info in enumerate(infos, 1):
                    if not info.is_dir():
                        def open_zip_member(info: zipfile.ZipInfo = info) -> IO[bytes]:
                            return zf.open(info)
                        yield info.filename, info.file_size, open_zip_member, i / len(infos)
        else:
            size = self.path.stat().st_size or 1
            with open(self.path, "rb") as raw, tarfile.open(fileobj=raw, mode="r:*") as tf:
                for m in tf:
                    if m.isfile():  # bỏ qua thư mục, symlink, thiết bị
                        def open_tar_member(m: tarfile.TarInfo = m) -> IO[bytes]:
                            handle = tf.extractfile(m)
                            if handle is None:
                                raise OSError("Không đọc được mục trong ảnh tar: " + m.name)
                            return handle
                        yield m.name, m.size, open_tar_member, min(raw.tell() / size, 1.0)
                    _forget_members(tf)

    def _scan(self, predicate: Callable[[str], bool], dest: Path | None, reporter: Reporter,
              on_name: Callable[[str], None] | None = None, strip: int = 0) -> ScanStats:
        stats, last = ScanStats(), -1
        for name, size, opener, frac in self._iter():
            stats.entries += 1
            stats.bytes_total += size
            rel = safe_relative(name)
            if rel is None:
                stats.skipped_unsafe += 1
                continue
            if on_name:
                on_name(rel)
            if rel.rsplit("/", 1)[-1].lower() == "manifest.db":
                stats.saw_manifest = True
            if predicate(rel.lower()):
                stats.selected += 1
                stats.bytes_selected += size
                if dest is not None:
                    self._write(opener, dest, rel[strip:])
            pct = int(frac * 100)
            if pct != last:
                reporter.emit(pct)
                last = pct
            if stats.entries % 20_000 == 0:      # ảnh lớn: cập nhật trạng thái để biết vẫn đang quét
                reporter.status(f"Đang quét ảnh: {stats.entries:,} mục")
        return stats

    @staticmethod
    def _write(opener: Callable[[], IO[bytes]], dest: Path, rel: str) -> None:
        target = Path(to_long_path(dest)) / rel
        target.parent.mkdir(parents=True, exist_ok=True)
        with opener() as src, open(target, "wb") as out:
            shutil.copyfileobj(src, out, 1024 * 1024)

    # -- API ---------------------------------------------------------------------
    def extract_selected(self, predicate: Callable[[str], bool], dest: str | Path,
                         reporter: Reporter = NULL_REPORTER,
                         on_name: Callable[[str], None] | None = None) -> ScanStats:
        """Trích xuất các file có đường dẫn (chữ thường, '/') thỏa predicate, giữ nguyên cấu trúc thư mục."""
        stats = self._scan(predicate, Path(dest), reporter, on_name)
        reporter.log(f"Quét {stats.entries:,} mục ({_mb(stats.bytes_total)}); chỉ trích xuất "
                     f"{stats.selected:,} file ({_mb(stats.bytes_selected)})")
        if stats.skipped_unsafe:
            reporter.log(f"Bỏ qua {stats.skipped_unsafe} mục có đường dẫn không an toàn")
        return stats

    def member_names(self) -> list[str]:
        """Danh sách tên mục (tệp) trong ảnh; dùng để dò Manifest.db của sao lưu iTunes."""
        if self.kind == "zip":
            with zipfile.ZipFile(self.path) as zf:
                return [i.filename for i in zf.infolist() if not i.is_dir()]
        with tarfile.open(self.path, mode="r:*") as tf:
            return [m.name for m in tf.getmembers() if m.isfile()]

    def extract_member(self, member: str, dest_file: str | Path) -> bool:
        """Trích xuất đúng MỘT tệp (đường dẫn trong archive, không phân biệt hoa/thường); dừng ngay khi thấy."""
        want = (safe_relative(member) or "").lower()
        if not want:
            return False
        gen = self._iter()
        try:
            for name, _size, opener, _frac in gen:
                rel = safe_relative(name)
                if rel is not None and rel.lower() == want:
                    dest = Path(dest_file)
                    dest.parent.mkdir(parents=True, exist_ok=True)
                    with opener() as src, open(dest, "wb") as out:
                        shutil.copyfileobj(src, out, 1024 * 1024)
                    return True
        finally:
            gen.close()
        return False

    def extract_members(self, wanted: dict[str, Path]) -> int:
        """Trích xuất NHIỀU tệp trong MỘT lượt duyệt. wanted: {đường dẫn trong archive: tệp đích}; dừng khi đủ."""
        todo = {(safe_relative(k) or "").lower(): Path(v) for k, v in wanted.items() if safe_relative(k)}
        found = 0
        gen = self._iter()
        try:
            for name, _size, opener, _frac in gen:
                if not todo:
                    break
                rel = safe_relative(name)
                dest = todo.pop(rel.lower(), None) if rel else None
                if dest is not None:
                    dest.parent.mkdir(parents=True, exist_ok=True)
                    with opener() as src, open(dest, "wb") as out:
                        shutil.copyfileobj(src, out, 1024 * 1024)
                    found += 1
        finally:
            gen.close()
        return found

    def extract_prefix(self, prefix: str, dest: str | Path, reporter: Reporter = NULL_REPORTER) -> int:
        """Trích xuất mọi file dưới `prefix` (đường dẫn trong archive) vào dest, bỏ phần prefix."""
        prefix = prefix.strip("/")
        low = prefix.lower() + "/"
        stats = self._scan(lambda k: k.startswith(low), Path(dest), reporter, strip=len(prefix) + 1)
        return stats.selected
