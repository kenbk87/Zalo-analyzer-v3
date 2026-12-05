"""Đọc ảnh sao lưu iTunes / Finder (thư mục có Manifest.db + Manifest.plist).

Sao lưu iTunes không giữ tên tệp: mỗi tệp được liệt kê trong Manifest.db với
fileID = SHA-1 của "domain-relativePath", còn relativePath = DOMAIN/đường dẫn trong hộp cát.
Ta ghép các fileID của ứng dụng Zalo thành cây thư mục quen thuộc (Documents/, Library/)
rồi trích xuất vào thư mục làm việc, để phần phân tích dùng lại đúng mã của ảnh Full File System.

Ảnh KHÔNG mã hóa được đọc trực tiếp. Ảnh CÓ mã hóa được nhận diện trước; người dùng nhập mật khẩu
(mật khẩu đã đặt trong Finder/iTunes) để giải mã Manifest.db và từng tệp Zalo trong thư mục tạm.
Mật khẩu chỉ tồn tại trong tiến trình phân tích, không ghi vào log, audit hay case DB.
"""
from __future__ import annotations

import contextlib
import plistlib
import shutil
import struct
import tempfile
from dataclasses import dataclass, field
from pathlib import Path

from cryptography.hazmat.primitives import hashes, keywrap
from cryptography.hazmat.primitives.ciphers import Cipher, algorithms, modes
from cryptography.hazmat.primitives.kdf.pbkdf2 import PBKDF2HMAC

from zalo_analyzer.config.constants import BACKUP_MANIFEST_DB, BACKUP_MANIFEST_PLIST, BACKUP_STATUS_FILE
from zalo_analyzer.core.db.sqlite_reader import SQLiteReadError, SQLiteSource, is_sqlite_file
from zalo_analyzer.core.evidence.archive import ArchiveReader, safe_relative
from zalo_analyzer.core.evidence.extractor import to_long_path
from zalo_analyzer.core.reporter import NULL_REPORTER, Reporter

IOS_ZALO_DOMAINS = (
    "appdomain-vn.com.vng.zingalo",
    "appdomaingroup-group.vn.com.vng.zingalo",
    "appdomain-com.zing.zalo",
    "appdomaingroup-group.com.zing.zalo",
)
SANDBOX_UUID = "00000000-0000-0000-0000-000000000000"

_AES_BLOCK = 16
_WRAP_PASSPHRASE = 2
_MAX_ITER = 20_000_000
_MAX_DPIC = 1_000_000


class BackupError(Exception):
    """Thư mục không phải ảnh sao lưu, hoặc Manifest.db hỏng."""


class BackupLockedError(BackupError):
    """Ảnh sao lưu bị mã hóa và chưa có mật khẩu đúng."""


class BackupWrongPasswordError(BackupLockedError):
    """Đã nhập mật khẩu nhưng không mở được ảnh sao lưu."""


def is_backup_dir(path: str | Path) -> bool:
    p = Path(path)
    if not p.is_dir():
        return False
    return any((p / name).is_file()
               for name in (BACKUP_MANIFEST_DB, BACKUP_MANIFEST_PLIST, BACKUP_STATUS_FILE))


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
    file_blob: bytes = b""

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
    decryptor: BackupDecryptor | None = None

    @property
    def domains(self) -> list[str]:
        return sorted({f.domain for f in self.files})

    def rel_paths(self) -> list[str]:
        return [f.relative for f in self.files]

    def close(self) -> None:
        if self.decryptor is not None:
            self.decryptor.close()
            self.decryptor = None


def _physical(root: Path, file_id: str) -> Path | None:
    for rel in (file_id[:2] + "/" + file_id, file_id):
        p = root / rel
        if p.is_file():
            return p
    return None


# --------------------------------------------------------------------------- #
# Khóa và giải mã ảnh sao lưu iTunes
# --------------------------------------------------------------------------- #
def _tlv(data: bytes):
    pos, total = 0, len(data)
    while pos + 8 <= total:
        tag = data[pos:pos + 4]
        size = struct.unpack(">L", data[pos + 4:pos + 8])[0]
        if size > total - pos - 8:
            break
        yield tag, data[pos + 8:pos + 8 + size]
        pos += 8 + size


def _pbkdf2(hash_name: str, password: bytes, salt: bytes, rounds: int, size: int = 32) -> bytes:
    algorithm = hashes.SHA256() if hash_name == "sha256" else hashes.SHA1()
    kdf = PBKDF2HMAC(algorithm=algorithm, length=size, salt=salt, iterations=rounds)
    return kdf.derive(password)


class _KeyBag:
    """Keybag trong Manifest.plist; mở khóa bằng mật khẩu do người dùng nhập."""

    def __init__(self, data: bytes) -> None:
        self.attrs: dict = {}
        self.classes: list[dict] = []
        current: dict | None = None
        have_uuid = False
        for tag, raw in _tlv(data):
            value: object = raw
            if len(raw) == 4:
                value = struct.unpack(">L", raw)[0]
            if tag == b"UUID":
                if not have_uuid:
                    have_uuid = True
                    self.attrs[tag] = value
                    continue
                if current is not None:
                    self.classes.append(current)
                current = {tag: value}
            elif tag in (b"CLAS", b"WRAP", b"WPKY", b"KTYP", b"PBKY"):
                if current is not None:
                    current[tag] = value
                else:
                    self.attrs[tag] = value
            else:
                self.attrs[tag] = value
        if current is not None:
            self.classes.append(current)

    def unlock(self, password: str) -> bool:
        try:
            iterations = int(self.attrs.get(b"ITER", 0))
            dpic = int(self.attrs.get(b"DPIC", 0))
            salt = self.attrs.get(b"SALT", b"")
            dp_salt = self.attrs.get(b"DPSL", b"")
            if not (0 < iterations <= _MAX_ITER and 0 < dpic <= _MAX_DPIC):
                return False
            if not isinstance(salt, bytes) or not isinstance(dp_salt, bytes):
                return False
            if not salt or not dp_salt:
                return False
            raw = password.encode("utf-8")
            round1 = _pbkdf2("sha256", raw, dp_salt, dpic)
            key = _pbkdf2("sha1", round1, salt, iterations)
            unlocked = 0
            for cls in self.classes:
                if int(cls.get(b"WRAP", 0) or 0) & _WRAP_PASSPHRASE:
                    wrapped = cls.get(b"WPKY", b"")
                    if not wrapped:
                        continue
                    cls[b"KEY"] = keywrap.aes_key_unwrap(key, wrapped)
                    unlocked += 1
            return unlocked > 0
        except Exception:  # noqa: BLE001 - mật khẩu sai hoặc keybag hỏng
            return False

    def unwrap(self, protection_class: int, wrapped: bytes) -> bytes:
        for cls in self.classes:
            if int(cls.get(b"CLAS", -1)) == int(protection_class) and b"KEY" in cls:
                try:
                    return keywrap.aes_key_unwrap(cls[b"KEY"], wrapped)
                except Exception as exc:  # noqa: BLE001
                    raise BackupError("Không mở được khóa tệp trong ảnh sao lưu") from exc
        raise BackupError("Ảnh sao lưu thiếu khóa cho lớp bảo vệ " + str(protection_class))


def _aes_decrypt(data: bytes, key: bytes, iv: bytes = b"\x00" * _AES_BLOCK) -> bytes:
    if not data:
        return b""
    if len(data) % _AES_BLOCK:
        raise BackupError("Dữ liệu mã hóa không đúng kích thước khối AES")
    decryptor = Cipher(algorithms.AES(key), modes.CBC(iv)).decryptor()
    return decryptor.update(data) + decryptor.finalize()


def _remove_padding(data: bytes) -> bytes:
    if not data:
        raise BackupError("Dữ liệu giải mã rỗng")
    n = data[-1]
    if n < 1 or n > _AES_BLOCK or n > len(data) or data[-n:] != bytes([n]) * n:
        raise BackupError("Sai mật khẩu hoặc dữ liệu sao lưu bị hỏng")
    return data[:-n]


def _archiver_root(blob: bytes):
    if not blob:
        return None
    try:
        obj = plistlib.loads(blob)
    except Exception:  # noqa: BLE001 - không phải NSKeyedArchiver
        return None
    if not isinstance(obj, dict):
        return None
    objects = obj.get("$objects")
    top = obj.get("$top")
    if not isinstance(objects, list) or not isinstance(top, dict):
        return None
    root = top.get("root")
    if isinstance(root, plistlib.UID):
        index = root.data
    elif isinstance(root, int):
        index = root
    else:
        return None
    if not (0 <= index < len(objects)):
        return None
    return objects[index] if isinstance(objects[index], dict) else None


def _key_from_file_blob(blob: bytes) -> tuple[int, bytes] | None:
    root = _archiver_root(blob)
    if not root or "EncryptionKey" not in root:
        return None
    ref = root.get("EncryptionKey")
    key_obj = None
    try:
        objraw = plistlib.loads(blob)
        objects = objraw.get("$objects", [])
        if isinstance(ref, plistlib.UID):
            key_obj = objects[ref.data]
        elif isinstance(ref, dict):
            key_obj = ref
    except Exception:  # noqa: BLE001
        return None
    if not isinstance(key_obj, dict):
        return None
    raw = key_obj.get("NS.data")
    if not isinstance(raw, bytes) or len(raw) <= 4:
        return None
    return int(root.get("ProtectionClass", 0) or 0), raw[4:]


class BackupDecryptor:
    """Mở Manifest.db và giải mã các tệp Zalo của một ảnh sao lưu iTunes có mật khẩu."""

    def __init__(self, root: Path, info: dict, password: str) -> None:
        tempdir = Path(tempfile.mkdtemp(prefix="zalo_ios_dec_"))
        self._tempdir: Path | None = tempdir     # None sau close()
        self.manifest_path = tempdir / BACKUP_MANIFEST_DB
        try:
            raw_keybag = info.get("BackupKeyBag")
            if not isinstance(raw_keybag, bytes) or not raw_keybag:
                raise BackupLockedError("Ảnh sao lưu không có BackupKeyBag để kiểm tra mật khẩu")
            self._keybag = _KeyBag(raw_keybag)
            if not self._keybag.unlock(password):
                raise BackupWrongPasswordError("Mật khẩu không đúng hoặc ảnh sao lưu bị hỏng")
            self._open_manifest(root / BACKUP_MANIFEST_DB, info)
        except Exception:
            self.close()
            raise

    def _open_manifest(self, manifest: Path, info: dict) -> None:
        key_blob = info.get("ManifestKey")
        if not isinstance(key_blob, bytes) or len(key_blob) <= 4:
            raise BackupLockedError("Ảnh sao lưu thiếu ManifestKey để giải mã Manifest.db")
        protection_class = struct.unpack("<i", key_blob[:4])[0]
        key = self._keybag.unwrap(protection_class, key_blob[4:])
        try:
            raw = manifest.read_bytes()
        except OSError as exc:
            raise BackupError("Không đọc được Manifest.db: " + str(exc)) from exc
        plain = _remove_padding(_aes_decrypt(raw, key))
        if not plain.startswith(b"SQLite format 3\x00"):
            raise BackupWrongPasswordError("Mật khẩu không đúng hoặc Manifest.db bị hỏng")
        self.manifest_path.write_bytes(plain)

    def decrypt_file(self, src: Path, dest: Path, file_blob: bytes) -> bool:
        """Giải mã một tệp; trả False nếu tệp vốn không có khóa (được sao chép nguyên)."""
        key_info = _key_from_file_blob(file_blob)
        if key_info is None:
            shutil.copy2(src, dest)
            return False
        protection_class, wrapped = key_info
        key = self._keybag.unwrap(protection_class, wrapped)
        try:
            plain = _remove_padding(_aes_decrypt(src.read_bytes(), key))
        except BackupError as exc:
            raise BackupError("Không giải mã được tệp " + src.name + ": " + str(exc)) from exc
        dest.write_bytes(plain)
        with contextlib.suppress(OSError):
            shutil.copystat(src, dest)
        return True

    def close(self) -> None:
        tempdir = getattr(self, "_tempdir", None)
        if tempdir is not None:
            shutil.rmtree(tempdir, ignore_errors=True)
            self._tempdir = None


def scan_backup(root: str | Path, reporter: Reporter = NULL_REPORTER,
                password: str = "") -> BackupScan:
    """Liệt kê các tệp Zalo trong ảnh sao lưu (không trích xuất gì)."""
    root = Path(root)
    if not is_backup_dir(root):
        raise BackupError("Không thấy " + BACKUP_MANIFEST_DB + " trong thư mục sao lưu: " + str(root))
    info = read_info(root)
    manifest = root / BACKUP_MANIFEST_DB
    encrypted = manifest_encrypted(manifest) or bool(info.get("IsEncrypted"))
    scan = BackupScan(root=root, info=info, encrypted=encrypted)
    try:
        if encrypted:
            if not password:
                raise BackupLockedError(
                    "Ảnh sao lưu iTunes đã được mã hóa. Hãy nhập mật khẩu đã đặt trong Finder/iTunes "
                    "để công cụ giải mã và tiếp tục phân tích.")
            try:
                scan.decryptor = BackupDecryptor(root, info, password)
            except (BackupLockedError, BackupWrongPasswordError):
                raise
            except Exception as exc:  # noqa: BLE001
                raise BackupWrongPasswordError(
                    "Mật khẩu không đúng hoặc ảnh sao lưu bị hỏng: " + str(exc)) from exc
            manifest = scan.decryptor.manifest_path
        with SQLiteSource(manifest) as db:
            try:
                rows = db.query("SELECT fileID, domain, relativePath, flags, file FROM Files")
            except SQLiteReadError as exc:
                raise BackupError("Không đọc được Manifest.db: " + str(exc)) from exc
            for file_id, domain, relative, flags, file_blob in rows:
                scan.total_files += 1
                if int(flags or 0) != 1:
                    continue
                dom = str(domain or "").lower()
                rel = str(relative or "").replace(chr(92), "/").lstrip("/")
                if not rel:
                    continue
                safe = safe_relative(rel)
                if safe is None:  # Manifest bị sửa: bỏ mục có đường dẫn thoát khỏi hộp cát
                    continue
                if dom in IOS_ZALO_DOMAINS:
                    scan.files.append(BackupFile(str(file_id), str(domain), safe,
                                                 bytes(file_blob or b"")))
                    scan.app_rows += 1
                elif dom == "homedomain" and safe.lower() == "library/frontboard/applicationstate.db":
                    scan.files.append(BackupFile(str(file_id), str(domain), safe,
                                                 bytes(file_blob or b"")))
    except Exception:
        scan.close()
        raise
    reporter.log("Manifest.db: {:,} tệp; dữ liệu Zalo: {:,} tệp ({}){}".format(
        scan.total_files, scan.app_rows, ", ".join(scan.domains) or "không có",
        "; đã giải mã bằng mật khẩu" if encrypted else ""))
    return scan


def dest_for(work: Path, f: BackupFile) -> Path:
    """Vị trí ghi tệp trong thư mục làm việc (mô phỏng cấu trúc ảnh Full File System)."""
    base = work / "private/var/mobile"
    low = f.relative.lower()
    if f.domain.lower() == "homedomain" or low.startswith("library/frontboard/"):
        return base / f.relative
    return base / "Containers/Data/Application" / SANDBOX_UUID / f.relative


def extract_zalo(root: str | Path, work: str | Path,
                 reporter: Reporter = NULL_REPORTER, password: str = "") -> BackupScan:
    """Trích xuất các tệp Zalo từ ảnh sao lưu vào thư mục làm việc để phân tích."""
    scan = scan_backup(root, reporter, password)
    work = Path(work)
    missing = 0
    try:
        for i, f in enumerate(scan.files, 1):
            src = _physical(scan.root, f.file_id)
            if src is None:
                missing += 1
                continue
            out = Path(to_long_path(dest_for(work, f)))
            out.parent.mkdir(parents=True, exist_ok=True)
            if scan.decryptor is not None:
                scan.decryptor.decrypt_file(src, out, f.file_blob)
            else:
                shutil.copy2(src, out)
            if i % 200 == 0 or i == len(scan.files):
                reporter.status(f"Trích xuất Zalo: {i:,}/{len(scan.files):,} tệp")
            reporter.emit(round(i / max(len(scan.files), 1) * 100, 2))
        reporter.log("Đã trích xuất {:,} tệp Zalo từ ảnh sao lưu{}".format(
            len(scan.files) - missing,
            f"; thiếu {missing:,} tệp trong ảnh" if missing else ""))
        if not scan.files:
            raise BackupError("Không thấy dữ liệu ứng dụng Zalo trong ảnh sao lưu iTunes")
        return scan
    finally:
        scan.close()


def extract_zalo_from_archive(reader, work: str | Path, temp_dir: str | Path,
                              reporter: Reporter = NULL_REPORTER,
                              password: str = "") -> BackupScan:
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
    scan = scan_backup(tmp, reporter, password)
    work = Path(work)
    enc_dir = tmp / "_encrypted_ios"
    dests: dict = {}
    missing = 0
    try:
        for f in scan.files:
            actual = next((lower.get(cand.lower()) for cand in (
                prefix + f.file_id[:2] + "/" + f.file_id, prefix + f.file_id)
                if lower.get(cand.lower())), None)
            if actual is None:
                missing += 1
                continue
            out = Path(to_long_path(dest_for(work, f)))
            out.parent.mkdir(parents=True, exist_ok=True)
            if scan.decryptor is not None:
                src = enc_dir / f.file_id
                src.parent.mkdir(parents=True, exist_ok=True)
                reader.extract_member(actual, src)
                scan.decryptor.decrypt_file(src, out, f.file_blob)
            else:
                dests[actual] = out
        if dests:
            reader.extract_members(dests)
        reporter.log("Ảnh sao lưu zip: {:,} tệp Zalo; đã giải nén {:,}{}{}".format(
            len(scan.files), len(scan.files) - missing,
            f"; thiếu {missing:,} tệp trong ảnh" if missing else "",
            "; đã giải mã bằng mật khẩu" if scan.decryptor is not None else ""))
        if not scan.files:
            raise BackupError("Không thấy dữ liệu ứng dụng Zalo trong ảnh sao lưu iTunes")
        reporter.emit(100)
        return scan
    finally:
        scan.close()
        shutil.rmtree(enc_dir, ignore_errors=True)


class PasswordChecker:
    """Kiểm tra mật khẩu ảnh iTunes/Finder mà không tạo thư mục giải mã cho từng lần thử.

    Với file .zip, Manifest.db và Manifest.plist được giải nén một lần vào thư mục tạm.
    Mỗi lần thử chỉ chạy PBKDF2 + mở keybag + giải mã Manifest.db trong bộ nhớ.
    """

    def __init__(self, source: str | Path) -> None:
        self._tmp = None
        root = Path(source)
        try:
            if not root.is_dir():
                from zalo_analyzer.core.evidence.archive import ArchiveReader
                self._tmp = tempfile.TemporaryDirectory(prefix="zalo_pw_probe_")
                self._extract_archive(ArchiveReader(root), Path(self._tmp.name))
                root = Path(self._tmp.name)
            if not is_backup_dir(root):
                raise BackupError("Không thấy " + BACKUP_MANIFEST_DB
                                  + " trong thư mục sao lưu: " + str(root))
            self.info = read_info(root)
            manifest = root / BACKUP_MANIFEST_DB
            self.encrypted = manifest_encrypted(manifest) or bool(self.info.get("IsEncrypted"))
            self._keybag = None
            self._manifest = b""
            self._protection_class = 0
            if not self.encrypted:
                return
            raw_keybag = self.info.get("BackupKeyBag")
            if not isinstance(raw_keybag, bytes) or not raw_keybag:
                raise BackupLockedError("Ảnh sao lưu không có BackupKeyBag để kiểm tra mật khẩu")
            key_blob = self.info.get("ManifestKey")
            if not isinstance(key_blob, bytes) or len(key_blob) <= 4:
                raise BackupLockedError("Ảnh sao lưu thiếu ManifestKey để giải mã Manifest.db")
            self._keybag = _KeyBag(raw_keybag)
            self._protection_class = struct.unpack("<i", key_blob[:4])[0]
            self._wrapped_key = key_blob[4:]
            self._manifest = manifest.read_bytes()
        except Exception:
            self.close()
            raise

    @staticmethod
    def _extract_archive(reader, tmp: Path) -> None:
        names = reader.member_names()
        lower = {n.lower(): n for n in names}
        manifest = next((n for n in names
                         if (n.replace(chr(92), "/").lower() == BACKUP_MANIFEST_DB.lower()
                             or n.replace(chr(92), "/").lower().endswith(
                                 "/" + BACKUP_MANIFEST_DB.lower()))), None)
        if manifest is None:
            raise BackupError("File zip không chứa ảnh sao lưu iTunes ("
                              + BACKUP_MANIFEST_DB + ")")
        norm = manifest.replace(chr(92), "/")
        prefix = norm.rsplit("/", 1)[0] + "/" if "/" in norm else ""
        if not reader.extract_member(manifest, tmp / BACKUP_MANIFEST_DB):
            raise BackupError("Không giải nén được " + BACKUP_MANIFEST_DB + " từ file zip")
        plist = lower.get((prefix + BACKUP_MANIFEST_PLIST).lower())
        if plist:
            reader.extract_member(plist, tmp / BACKUP_MANIFEST_PLIST)

    def check(self, password: str) -> bool:
        if not self.encrypted:
            return True
        if not password or self._keybag is None:
            return False
        try:
            # Keybag giữ khóa đã mở từ lần thử trước; xóa trước khi thử mật khẩu mới.
            for cls in self._keybag.classes:
                cls.pop(b"KEY", None)
            if not self._keybag.unlock(password):
                return False
            key = self._keybag.unwrap(self._protection_class, self._wrapped_key)
            plain = _remove_padding(_aes_decrypt(self._manifest, key))
            return plain.startswith(b"SQLite format 3\x00")
        except Exception:  # noqa: BLE001 - sai mật khẩu hoặc keybag hỏng
            return False

    def hashcat_hash(self) -> tuple[int, str] | None:
        """Chuỗi hash mode 14800 để hashcat thử keybag trên GPU; None nếu thiếu dữ liệu."""
        if not self.encrypted or self._keybag is None:
            return None
        version = str(self.info.get("Version", "10"))
        if not version.startswith("10"):
            return None
        attrs = self._keybag.attrs
        try:
            iterations = int(attrs.get(b"ITER", 0))
            dpic = int(attrs.get(b"DPIC", 0))
        except (TypeError, ValueError):
            return None
        salt = attrs.get(b"SALT", b"")
        dp_salt = attrs.get(b"DPSL", b"")
        if not (iterations > 0 and dpic > 0):
            return None
        if not isinstance(salt, bytes) or len(salt) != 20:
            return None
        if not isinstance(dp_salt, bytes) or len(dp_salt) != 20:
            return None
        wrapped = b""
        for cls in self._keybag.classes:
            try:
                wraps = int(cls.get(b"WRAP", 0) or 0)
            except (TypeError, ValueError):
                continue
            if wraps & _WRAP_PASSPHRASE:
                candidate = cls.get(b"WPKY", b"")
                if isinstance(candidate, bytes) and len(candidate) == 40:
                    wrapped = candidate
                    break
        if not wrapped:
            return None
        line = "$itunes_backup$*10*%s*%d*%s*%d*%s" % (
            wrapped.hex(), iterations, salt.hex(), dpic, dp_salt.hex())
        return 14800, line

    def close(self) -> None:
        if self._tmp is not None:
            self._tmp.cleanup()
            self._tmp = None


def verify_password(source: str | Path, password: str) -> bool:
    """Kiểm tra nhanh mật khẩu ảnh sao lưu iTunes/Finder đã giải nén.

    Chỉ mở khóa keybag và giải mã Manifest.db, không trích xuất dữ liệu Zalo.
    Trả False khi sai mật khẩu; không để lộ mật khẩu trong thông điệp lỗi.
    """
    root = Path(source)
    if not is_backup_dir(root):
        raise BackupError("Không thấy " + BACKUP_MANIFEST_DB
                          + " trong thư mục sao lưu: " + str(root))
    info = read_info(root)
    manifest = root / BACKUP_MANIFEST_DB
    encrypted = manifest_encrypted(manifest) or bool(info.get("IsEncrypted"))
    if not encrypted:
        return True
    if not password:
        return False
    decryptor = None
    try:
        decryptor = BackupDecryptor(root, info, password)
        return True
    except (BackupLockedError, BackupWrongPasswordError):
        return False
    except BackupError:
        return False
    finally:
        if decryptor is not None:
            decryptor.close()


def verify_archive_password(reader, temp_dir: str | Path, password: str) -> bool:
    """Kiểm tra mật khẩu của file .zip chứa thư mục sao lưu iTunes."""
    names = reader.member_names()
    lower = {n.lower(): n for n in names}
    manifest = next((n for n in names
                     if (n.replace(chr(92), "/").lower() == BACKUP_MANIFEST_DB.lower()
                         or n.replace(chr(92), "/").lower().endswith(
                             "/" + BACKUP_MANIFEST_DB.lower()))), None)
    if manifest is None:
        raise BackupError("File zip không chứa ảnh sao lưu iTunes ("
                          + BACKUP_MANIFEST_DB + ")")
    norm = manifest.replace(chr(92), "/")
    prefix = norm.rsplit("/", 1)[0] + "/" if "/" in norm else ""
    tmp = Path(temp_dir)
    tmp.mkdir(parents=True, exist_ok=True)
    if not reader.extract_member(manifest, tmp / BACKUP_MANIFEST_DB):
        raise BackupError("Không giải nén được " + BACKUP_MANIFEST_DB
                          + " từ file zip")
    plist = lower.get((prefix + BACKUP_MANIFEST_PLIST).lower())
    if plist:
        reader.extract_member(plist, tmp / BACKUP_MANIFEST_PLIST)
    return verify_password(tmp, password)


def encryption_status(source: str | Path) -> tuple[bool, str]:
    """Dò nhanh nguồn có mã hóa hay không. Trả (cần mật khẩu, tên loại ảnh)."""
    p = Path(source)
    try:
        if p.is_dir() and is_backup_dir(p):
            info = read_info(p)
            enc = bool(info.get("IsEncrypted")) or manifest_encrypted(p / BACKUP_MANIFEST_DB)
            return enc, "iTunes/Finder"
        if not p.is_file():
            return False, ""
        from zalo_analyzer.core.evidence.android_backup import is_android_backup, read_header
        if is_android_backup(p):
            with open(p, "rb") as fh:
                header = read_header(fh)
            return header.encryption.lower() != "none", "Android Backup"
        try:
            reader = ArchiveReader(p)
        except Exception:  # noqa: BLE001 - không phải zip/tar
            return False, ""
        names = reader.member_names()
        target = next((n for n in names
                       if n.replace(chr(92), "/").lower().endswith("/" + BACKUP_MANIFEST_DB.lower())
                       or n.replace(chr(92), "/").lower() == BACKUP_MANIFEST_DB.lower()), None)
        if target is None:
            return False, ""
        norm = target.replace(chr(92), "/")
        prefix = norm.rsplit("/", 1)[0] + "/" if "/" in norm else ""
        with tempfile.TemporaryDirectory(prefix="zalo_enc_probe_") as tmp:
            tmp_path = Path(tmp)
            if not reader.extract_member(target, tmp_path / BACKUP_MANIFEST_DB):
                return False, "iTunes/Finder"
            plist = next((n for n in names
                          if n.replace(chr(92), "/").lower() == (prefix + BACKUP_MANIFEST_PLIST).lower()), None)
            if plist:
                reader.extract_member(plist, tmp_path / BACKUP_MANIFEST_PLIST)
            info = read_info(tmp_path)
            enc = bool(info.get("IsEncrypted")) or manifest_encrypted(tmp_path / BACKUP_MANIFEST_DB)
            return enc, "iTunes/Finder"
    except Exception:  # noqa: BLE001 - để tác vụ chính báo lỗi chi tiết
        return False, ""
