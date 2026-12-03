"""Đọc ảnh sao lưu iTunes / Finder (thư mục có Manifest.db + Manifest.plist).

Sao lưu iTunes không giữ tên tệp: mỗi tệp được liệt kê trong Manifest.db với
fileID = SHA-1 của "domain-relativePath", còn relativePath = DOMAIN/đường dẫn trong hộp cát.
Ta ghép các fileID của ứng dụng Zalo thành cây thư mục quen thuộc (Documents/, Library/)
rồi trích xuất vào thư mục làm việc, để phần phân tích dùng lại đúng mã của ảnh Full File System.

Chỉ nhận bản sao lưu KHÔNG mã hóa (mặc định khi không bật mục mã hóa trong Finder/iTunes).
Bản mã hóa cần mật khẩu; khi gặp, công cụ báo lỗi rõ ràng thay vì đọc sai dữ liệu.
"""
from __future__ import annotations

import plistlib
import shutil
from dataclasses import dataclass, field
from pathlib import Path

from zalo_analyzer.config.constants import BACKUP_MANIFEST_DB, BACKUP_MANIFEST_PLIST, BACKUP_STATUS_FILE
from zalo_analyzer.core.db.sqlite_reader import SQLiteReadError, SQLiteSource, is_sqlite_file
from zalo_analyzer.core.evidence.archive import safe_relative
from zalo_analyzer.core.evidence.extractor import to_long_path
from zalo_analyzer.core.reporter import NULL_REPORTER, Reporter

IOS_ZALO_DOMAINS = (
    "appdomain-vn.com.vng.zingalo",
    "appdomaingroup-group.vn.com.vng.zingalo",
    "appdomain-com.zing.zalo",
    "appdomaingroup-group.com.zing.zalo",
)
SANDBOX_UUID = "00000000-0000-0000-0000-000000000000"


class BackupError(Exception):
    """Thư mục không phải ảnh sao lưu, hoặc Manifest.db hỏng."""


class BackupLockedError(BackupError):
    """Ảnh sao lưu bị mã hóa; chưa hỗ trợ giải mã."""


def is_backup_dir(path: str | Path) -> bool:
    p = Path(path)
    if not p.is_dir():
        return False
    for name in (BACKUP_MANIFEST_DB, BACKUP_MANIFEST_PLIST, BACKUP_STATUS_FILE):
        if (p / name).is_file():
            return True
    return False


def manifest_encrypted(manifest: Path) -> bool:
    return not is_sqlite_file(manifest)


def read_info(root: str | Path) -> dict:
    path = Path(root) / BACKUP_MANIFEST_PLIST
    if not path.is_file():
        return {}
    try:
        with open(path, "rb") as fh:
            data = plistlib.load(fh)
    except Exception:  # noqa: BLE001 - plist hỏng: không có metadata
        return {}
    return data if isinstance(data, dict) else {}


@dataclass
class BackupFile:
    """Một tệp của Zalo trong ảnh sao lưu."""
    file_id: str
    domain: str
    relative: str

    @property
    def name(self) -> str:
        return self.relative.rsplit("/", 1)[-1]


@dataclass
class BackupScan:
    """Kết quả quét ứng dụng Zalo trong ảnh sao lưu."""
    root: Path
    info: dict = field(default_factory=dict)
    files: list[BackupFile] = field(default_factory=list)
    total_files: int = 0
    app_rows: int = 0
    encrypted: bool = False

    @property
    def domains(self) -> list[str]:
        return sorted({f.domain for f in self.files})

    def rel_paths(self) -> list[str]:
        return [f.relative for f in self.files]


def _physical(root: Path, file_id: str) -> Path | None:
    for rel in (file_id[:2] + "/" + file_id, file_id):
        p = root / rel
        if p.is_file():
            return p
    return None


def scan_backup(root: str | Path, reporter: Reporter = NULL_REPORTER) -> BackupScan:
    """Liệt kê các tệp Zalo trong ảnh sao lưu (không trích xuất gì)."""
    root = Path(root)
    if not is_backup_dir(root):
        raise BackupError("Không thấy " + BACKUP_MANIFEST_DB + " trong thư mục sao lưu: " + str(root))
    manifest = root / BACKUP_MANIFEST_DB
    scan = BackupScan(root=root, info=read_info(root), encrypted=manifest_encrypted(manifest))
    if scan.encrypted or bool(scan.info.get("IsEncrypted")):
        scan.encrypted = True
        raise BackupLockedError(
            "Ảnh sao lưu iTunes đã được mã hóa. Hãy tạo lại bản sao lưu mà KHÔNG chọn mục mã hóa, "
            "hoặc giải mã bằng công cụ chuyên dụng trước khi phân tích.")
    with SQLiteSource(manifest) as db:
        try:
            rows = db.query("SELECT fileID, domain, relativePath, flags FROM Files")
        except SQLiteReadError as exc:
            raise BackupError("Không đọc được Manifest.db: " + str(exc)) from exc
    for file_id, domain, relative, flags in rows:
        scan.total_files += 1
        if int(flags or 0) != 1:
            continue
        dom = str(domain or "").lower()
        rel = str(relative or "").replace(chr(92), "/").lstrip("/")
        if not rel:
            continue
        rel = safe_relative(rel)
        if rel is None:  # Manifest bị sửa: bỏ mục có đường dẫn thoát khỏi hộp cát
            continue
        if dom in IOS_ZALO_DOMAINS:
            scan.files.append(BackupFile(str(file_id), str(domain), rel))
            scan.app_rows += 1
        elif dom == "homedomain" and rel.lower() == "library/frontboard/applicationstate.db":
            scan.files.append(BackupFile(str(file_id), str(domain), rel))
    reporter.log("Manifest.db: {:,} tệp; dữ liệu Zalo: {:,} tệp ({})".format(
        scan.total_files, scan.app_rows, ", ".join(scan.domains) or "không có"))
    return scan


def dest_for(work: Path, f: BackupFile) -> Path:
    """Vị trí ghi tệp trong thư mục làm việc (mô phỏng cấu trúc ảnh Full File System)."""
    base = work / "private/var/mobile"
    low = f.relative.lower()
    if f.domain.lower() == "homedomain" or low.startswith("library/frontboard/"):
        return base / f.relative
    return base / "Containers/Data/Application" / SANDBOX_UUID / f.relative


def extract_zalo(root: str | Path, work: str | Path,
                 reporter: Reporter = NULL_REPORTER) -> BackupScan:
    """Trích xuất các tệp Zalo từ ảnh sao lưu vào thư mục làm việc để phân tích."""
    scan = scan_backup(root, reporter)
    work = Path(work)
    missing = 0
    for i, f in enumerate(scan.files, 1):
        src = _physical(scan.root, f.file_id)
        if src is None:
            missing += 1
            continue
        out = Path(to_long_path(dest_for(work, f)))
        out.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(src, out)
        if i % 200 == 0 or i == len(scan.files):
            reporter.status("Trích xuất Zalo: {:,}/{:,} tệp".format(i, len(scan.files)))
            reporter.emit(round(i / max(len(scan.files), 1) * 100, 2))
    reporter.log("Đã trích xuất {:,} tệp Zalo từ ảnh sao lưu{}".format(
        len(scan.files) - missing, "; thiếu {:,} tệp trong ảnh".format(missing) if missing else ""))
    if not scan.files:
        raise BackupError("Không thấy dữ liệu ứng dụng Zalo trong ảnh sao lưu iTunes")
    return scan



def extract_zalo_from_archive(reader, work: str | Path, temp_dir: str | Path,
                              reporter: Reporter = NULL_REPORTER) -> BackupScan:
    """Trích xuất Zalo từ file .zip chứa thư mục sao lưu iTunes (Manifest.db ở trong zip)."""
    names = reader.member_names()
    lower = {n.lower(): n for n in names}
    manifest = next((n for n in names
                     if (n.replace(chr(92), "/").lower() == BACKUP_MANIFEST_DB.lower()
                         or n.replace(chr(92), "/").lower().endswith("/" + BACKUP_MANIFEST_DB.lower()))), None)
    if manifest is None:
        raise BackupError("File zip không chứa ảnh sao lưu iTunes (" + BACKUP_MANIFEST_DB + ")")
    norm = manifest.replace(chr(92), "/")
    prefix = norm.rsplit("/", 1)[0] + "/" if "/" in norm else ""
    tmp = Path(temp_dir)
    tmp.mkdir(parents=True, exist_ok=True)
    if not reader.extract_member(manifest, tmp / BACKUP_MANIFEST_DB):
        raise BackupError("Không giải nén được " + BACKUP_MANIFEST_DB + " từ file zip")
    plist = lower.get((prefix + BACKUP_MANIFEST_PLIST).lower())
    if plist:
        reader.extract_member(plist, tmp / BACKUP_MANIFEST_PLIST)
    scan = scan_backup(tmp, reporter)
    work = Path(work)
    dests: dict = {}
    missing = 0
    for f in scan.files:
        for cand in (prefix + f.file_id[:2] + "/" + f.file_id, prefix + f.file_id):
            actual = lower.get(cand.lower())
            if actual:
                dests[actual] = Path(to_long_path(dest_for(work, f)))
                break
        else:
            missing += 1
    reader.extract_members(dests)
    reporter.log("Ảnh sao lưu zip: {:,} tệp Zalo; đã giải nén {:,}{}".format(
        len(scan.files), len(dests),
        "; thiếu {:,} tệp trong ảnh".format(missing) if missing else ""))
    if not dests:
        raise BackupError("Không thấy dữ liệu ứng dụng Zalo trong ảnh sao lưu iTunes")
    reporter.emit(100)
    return scan
