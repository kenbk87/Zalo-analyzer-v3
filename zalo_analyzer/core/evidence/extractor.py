"""Giải nén ảnh .zip / .tar một cách an toàn (chống path traversal)."""
from __future__ import annotations

import os
import re
import tarfile
import tempfile
import zipfile
from pathlib import Path

from zalo_analyzer.core.reporter import NULL_REPORTER, Reporter

EXTRACT_MARKER = ".zalo_analyzer_extracted"
_ILLEGAL_WIN = re.compile(r'[*?:"<>|\'\r\n]')


_WORKDIR_HELP = (
    "Windows không cho phép tạo/ghi thư mục này. Thường do: (1) thư mục chỉ đọc hoặc do tài khoản khác/admin tạo, "
    "(2) Windows Defender > Ransomware protection > Controlled folder access đang chặn Desktop/Documents, "
    "(3) thư mục đang bị chương trình khác giữ, (4) OneDrive/ổ mạng chưa đồng bộ. "
    "Hãy chọn 'Thư mục làm việc' ở ổ đĩa thường (ví dụ D:/ZaloWork) hoặc gỡ chặn trong Defender rồi chạy lại.")


class WorkdirError(OSError):
    """Không tạo hoặc không ghi được thư mục làm việc (quyền, khóa file, đường dẫn không phải thư mục)."""


def default_work_root() -> Path:
    """Thư mục làm việc dự phòng luôn ghi được: LOCALAPPDATA/ZaloAnalyzer/work (hoặc thư mục tạm)."""
    return Path(os.environ.get("LOCALAPPDATA") or tempfile.gettempdir()) / "ZaloAnalyzer" / "work"


def to_long_path(p: Path) -> str:
    """Windows: thêm tiền tố \\\\?\\ để vượt giới hạn 260 ký tự."""
    s = str(p.resolve())
    return "\\\\?\\" + s if os.name == "nt" and not s.startswith("\\\\?\\") else s


def extraction_dir_for(archive: Path, dest_root: Path) -> Path:
    return dest_root / f"{archive.stem}_extracted"


def selective_dir_for(archive: Path, dest_root: Path) -> Path:
    return dest_root / f"{archive.stem}_zalo_files"


def make_workdir(path: Path, archive: Path) -> Path:
    """Tạo thư mục làm việc kèm file đánh dấu (để chỉ xóa đúng thư mục do tool tạo).

    Lỗi quyền/khóa file được đổi thành WorkdirError kèm hướng dẫn, thay vì để nguyên "WinError 5" khó hiểu.
    """
    try:
        path.mkdir(parents=True, exist_ok=True)
        if not path.is_dir():                     # có file trùng tên thư mục -> mkdir không tạo được
            raise NotADirectoryError(str(path))
        (path / EXTRACT_MARKER).write_text(str(archive), encoding="utf-8")
    except OSError as exc:
        raise WorkdirError(f"Không làm việc được với thư mục: {path}\n{_WORKDIR_HELP}") from exc
    return path


def _workdir_or_fallback(target: Path, fallback: Path, archive: Path, reporter: Reporter) -> Path:
    """Dùng `target`; không ghi được thì dùng `fallback` và ghi cảnh báo vào nhật ký."""
    try:
        return make_workdir(target, archive)
    except WorkdirError as exc:
        if fallback == target:
            raise
        reporter.log(f"CẢNH BÁO: {exc.args[0].splitlines()[0]}")
        reporter.log(f"Tạm dùng thư mục dự phòng: {fallback}")
        return make_workdir(fallback, archive)


def prepare_workdir(work_root: str | Path, archive: Path, reporter: Reporter = NULL_REPORTER) -> Path:
    """Thư mục làm việc của `archive`; nếu thư mục người dùng chọn không dùng được thì chuyển sang thư mục dự
    phòng của người dùng thay vì bỏ dở cả lần phân tích (đường dẫn thật vẫn được lưu vào meta để dọn đúng chỗ).
    """
    return _workdir_or_fallback(selective_dir_for(archive, Path(work_root)),
                               selective_dir_for(archive, default_work_root()), archive, reporter)


def extract_archive(archive: str | Path, dest_root: str | Path, reporter: Reporter = NULL_REPORTER) -> Path:
    archive, dest_root = Path(archive), Path(dest_root)
    if not archive.is_file():
        raise FileNotFoundError(f"Không tìm thấy file ảnh: {archive}")
    out = _workdir_or_fallback(extraction_dir_for(archive, dest_root),
                            extraction_dir_for(archive, default_work_root()), archive, reporter)
    reporter.log(f"Thư mục giải nén: {out}")
    target = to_long_path(out)

    if zipfile.is_zipfile(archive):
        _extract_zip(archive, target, reporter)
    elif tarfile.is_tarfile(archive):
        _extract_tar(archive, target, reporter)
    else:
        raise ValueError("Định dạng không được hỗ trợ (chỉ .zip hoặc .tar/.tar.gz)")
    reporter.log(f"Giải nén xong: {archive.name}")
    return out


def _extract_zip(archive: Path, target: str, rp: Reporter) -> None:
    with zipfile.ZipFile(archive) as zf:
        names = zf.namelist()
        for i, name in enumerate(names, 1):
            rp.progress(round(i / max(len(names), 1) * 100, 2))
            try:
                zf.extract(name, target)  # zipfile tự loại '..' và đường dẫn tuyệt đối
            except Exception as exc:
                rp.log(f"Lỗi giải nén {name}: {exc}")


def _extract_tar(archive: Path, target: str, rp: Reporter) -> None:
    safe_filter = hasattr(tarfile, "data_filter")
    if not safe_filter:
        rp.log("Cảnh báo: Python quá cũ, không có tarfile filter='data'; hãy nâng cấp >= 3.11.4")
    with tarfile.open(archive) as tf:
        members = tf.getmembers()
        for i, m in enumerate(members, 1):
            rp.progress(round(i / max(len(members), 1) * 100, 2))
            try:
                name = m.name.lstrip("/")
                if os.name == "nt":
                    name = _ILLEGAL_WIN.sub("_", name)
                if not name:
                    continue
                m.name = name
                if safe_filter:
                    tf.extract(m, target, filter="data")
                else:
                    dest = os.path.realpath(os.path.join(target, name))
                    if not dest.startswith(os.path.realpath(target)):
                        raise ValueError("đường dẫn thoát khỏi thư mục đích")
                    tf.extract(m, target)
            except Exception as exc:
                rp.log(f"Lỗi giải nén {m.name}: {exc}")
