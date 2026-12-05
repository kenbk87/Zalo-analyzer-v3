"""Đọc ảnh Android Backup (.ab) do adb backup tạo ra.

File .ab = dòng tiêu đề văn bản ("ANDROID BACKUP", phiên bản, cờ nén, thuật toán mã hóa) rồi
đến luồng tar (có thể nén zlib) chứa dữ liệu từng ứng dụng. Ta chỉ trích xuất các mục của gói
Zalo rồi đổi đường dẫn sao lưu về cây quen thuộc của ảnh Full File System:
 apps/com.zing.zalo/db/zalo -> data/data/com.zing.zalo/databases/zalo
 apps/com.zing.zalo/f/... -> data/data/com.zing.zalo/files/...
 apps/com.zing.zalo/ef/... -> sdcard/Android/data/com.zing.zalo/files/...
Nhờ vậy parser Zalo Android hiện có dùng lại được mà không cần nhánh mã riêng.

Ảnh có mật khẩu (mã hóa AES-256) được nhận diện trước; người dùng nhập mật khẩu đã đặt khi
chạy adb backup để giải mã luồng tar. Mật khẩu chỉ tồn tại trong tiến trình, không ghi log.
"""
from __future__ import annotations

import contextlib
import io
import struct
import tarfile
import zlib
from dataclasses import dataclass
from pathlib import Path

from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.ciphers import Cipher, algorithms, modes
from cryptography.hazmat.primitives.kdf.pbkdf2 import PBKDF2HMAC

from zalo_analyzer.config.constants import (
    ANDROID_BACKUP_DOMAINS,
    ANDROID_BACKUP_MAGIC,
    ANDROID_BACKUP_PACKAGES,
)
from zalo_analyzer.core.evidence.archive import safe_relative
from zalo_analyzer.core.evidence.extractor import to_long_path
from zalo_analyzer.core.reporter import NULL_REPORTER, Reporter

_AES_BLOCK = 16
_MAX_PBKDF2_ROUNDS = 20_000_000


class AndroidBackupError(Exception):
    """File không phải Android Backup hoặc luồng tar hỏng."""


class AndroidBackupLockedError(AndroidBackupError):
    """Ảnh Android Backup có mật khẩu; chưa có mật khẩu đúng để giải mã."""


@dataclass(frozen=True)
class BackupHeader:
    version: int
    compressed: bool
    encryption: str
    user_salt: bytes = b""
    checksum_salt: bytes = b""
    rounds: int = 0
    user_iv: bytes = b""
    master_blob: bytes = b""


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
    """Đọc tiêu đề .ab; với ảnh mã hóa, đọc thêm tham số PBKDF2 và master key blob."""
    magic = fp.readline(64)
    if magic.rstrip(b"\r\n") != ANDROID_BACKUP_MAGIC:
        raise AndroidBackupError("Không phải file Android Backup")
    try:
        version = int(fp.readline(16).strip() or b"1")
        compressed = fp.readline(16).strip() == b"1"
        encryption = fp.readline(64).strip().decode("ascii", "replace")
        if encryption.lower() != "none":
            if encryption.lower() not in ("aes-256", "aes256"):
                raise AndroidBackupLockedError(
                    "Ảnh Android Backup dùng thuật toán mã hóa chưa hỗ trợ: " + encryption)
            user_salt = _hex_line(fp)
            checksum_salt = _hex_line(fp)
            rounds_line = fp.readline(64).strip()
            rounds = int(rounds_line or b"0")
            user_iv = _hex_line(fp)
            master_blob = _hex_line(fp)
            if not (0 < rounds <= _MAX_PBKDF2_ROUNDS):
                raise AndroidBackupLockedError("Số vòng PBKDF2 trong ảnh không hợp lệ")
            return BackupHeader(version, compressed, encryption, user_salt,
                                checksum_salt, rounds, user_iv, master_blob)
    except (ValueError, OSError) as exc:
        raise AndroidBackupError(f"Tiêu đề Android Backup không hợp lệ: {exc}") from exc
    return BackupHeader(version, compressed, encryption)


def _hex_line(fp) -> bytes:
    raw = fp.readline(1 << 16).strip()
    try:
        return bytes.fromhex(raw.decode("ascii"))
    except (ValueError, UnicodeDecodeError) as exc:
        raise AndroidBackupError("Tham số mã hóa của Android Backup không hợp lệ") from exc


def _aes_decrypt(data: bytes, key: bytes, iv: bytes) -> bytes:
    if not data:
        return b""
    if len(data) % _AES_BLOCK:
        raise AndroidBackupError("Dữ liệu mã hóa không đúng kích thước khối AES")
    decryptor = Cipher(algorithms.AES(key), modes.CBC(iv)).decryptor()
    return decryptor.update(data) + decryptor.finalize()


def _remove_padding(data: bytes) -> bytes:
    if not data:
        raise AndroidBackupError("Dữ liệu giải mã rỗng")
    n = data[-1]
    if n < 1 or n > _AES_BLOCK or n > len(data) or data[-n:] != bytes([n]) * n:
        raise AndroidBackupError("Sai mật khẩu hoặc dữ liệu Android Backup bị hỏng")
    return data[:-n]


def _pbkdf2(password: bytes, salt: bytes, rounds: int, hash_name: str = "sha1") -> bytes:
    algorithm = hashes.SHA256() if hash_name == "sha256" else hashes.SHA1()
    return PBKDF2HMAC(algorithm=algorithm, length=32, salt=salt,
                      iterations=rounds).derive(password)


def _java_char_key(master_key: bytes) -> bytes:
    """Chuyển byte -> char Java (sign extension) -> UTF-16 -> UTF-8 như AOSP."""
    signed = [b if b < 128 else b - 256 for b in master_key]
    unsigned16 = [value & 0xFFFF for value in signed]
    pattern = ">" + "H" * len(unsigned16)
    text = struct.pack(pattern, *unsigned16).decode("utf-16-be", "surrogatepass")
    return text.encode("utf-8", "surrogatepass")


def _master_key(header: BackupHeader, password: str) -> tuple[bytes, bytes]:
    if not password:
        raise AndroidBackupLockedError(
            "Ảnh Android Backup đã được mã hóa. Hãy nhập mật khẩu đã đặt khi chạy adb backup.")
    try:
        user_key = _pbkdf2(password.encode("utf-8"), header.user_salt, header.rounds)
        blob = _remove_padding(_aes_decrypt(header.master_blob, user_key, header.user_iv))
        pos = 0
        iv_len = blob[pos]
        pos += 1
        master_iv = blob[pos:pos + iv_len]
        pos += iv_len
        key_len = blob[pos]
        pos += 1
        master_key = blob[pos:pos + key_len]
        pos += key_len
        check_len = blob[pos]
        pos += 1
        checksum = blob[pos:pos + check_len]
        pos += check_len
        if pos != len(blob) or len(master_iv) != _AES_BLOCK or len(master_key) != 32:
            raise ValueError("master key blob không đúng cấu trúc")
        candidates = {
            _pbkdf2(_java_char_key(master_key), header.checksum_salt, header.rounds),
            _pbkdf2(master_key, header.checksum_salt, header.rounds),
        }
        if checksum not in candidates:
            raise ValueError("checksum không khớp")
        return master_iv, master_key
    except AndroidBackupLockedError:
        raise
    except Exception as exc:  # noqa: BLE001 - sai mật khẩu hoặc header hỏng
        raise AndroidBackupLockedError(
            "Mật khẩu không đúng hoặc ảnh Android Backup bị hỏng.") from exc


class _AesCbcReader(io.RawIOBase):
    """Bọc luồng AES-256-CBC, bỏ padding PKCS#7 ở cuối để tar/zlib đọc tiếp."""

    def __init__(self, fp, key: bytes, iv: bytes) -> None:
        self._fp = fp
        self._decryptor = Cipher(algorithms.AES(key), modes.CBC(iv)).decryptor()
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
                if len(chunk) % _AES_BLOCK:
                    raise AndroidBackupError("Luồng mã hóa AES bị cắt giữa khối")
                self._buf = self._decryptor.update(chunk)
            else:
                try:
                    self._buf = self._decryptor.finalize()
                except Exception as exc:  # noqa: BLE001
                    raise AndroidBackupError("Không giải mã được cuối luồng Android Backup") from exc
                self._eof = True
        n = min(len(target), len(self._buf))
        target[:n] = self._buf[:n]
        self._buf = self._buf[n:]
        return n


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


class PasswordChecker:
    """Kiểm tra nhanh mật khẩu của một ảnh .ab, giữ header đã đọc để dò nhiều lần."""

    def __init__(self, source: str | Path) -> None:
        p = Path(source)
        if not is_android_backup(p):
            raise AndroidBackupError("Không phải file Android Backup (.ab)")
        try:
            with open(p, "rb") as fh:
                self.header = read_header(fh)
        except OSError as exc:
            raise AndroidBackupError(f"Không đọc được file Android Backup: {exc}") from exc

    def check(self, password: str) -> bool:
        if self.header.encryption.lower() == "none":
            return True
        if not password:
            return False
        try:
            _master_key(self.header, password)
        except AndroidBackupLockedError:
            return False
        return True

    def hashcat_hash(self) -> tuple[int, str] | None:
        """Chuỗi hash mode 18900 để hashcat thử trên GPU; None nếu không phù hợp."""
        h = self.header
        if h.encryption.lower() == "none":
            return None
        if (len(h.user_salt), len(h.checksum_salt), len(h.user_iv),
                len(h.master_blob)) != (64, 64, 16, 96):
            return None
        if not 0 < h.rounds <= 999_999:  # token "iter" của hashcat tối đa 6 chữ số
            return None
        line = "$ab$%d*%d*%d*%s*%s*%s*%s" % (
            h.version, 1 if h.compressed else 0, h.rounds,
            h.user_salt.hex(), h.checksum_salt.hex(), h.user_iv.hex(),
            h.master_blob.hex())
        return 18900, line

    def close(self) -> None:
        """Đối xứng với PasswordChecker của iTunes; không có tài nguyên tạm cần dọn."""


def verify_password(source: str | Path, password: str) -> bool:
    """Kiểm tra nhanh mật khẩu của ảnh Android Backup mà không trích xuất dữ liệu.

    Chỉ thử mở master key/checksum; trả False khi sai mật khẩu. Mật khẩu không
    được đưa vào thông điệp lỗi, log hay audit.
    """
    p = Path(source)
    if not is_android_backup(p):
        raise AndroidBackupError("Không phải file Android Backup (.ab)")
    try:
        with open(p, "rb") as fh:
            header = read_header(fh)
        if header.encryption.lower() == "none":
            return True
        if not password:
            return False
        try:
            _master_key(header, password)
        except AndroidBackupLockedError:
            return False
        return True
    except AndroidBackupError:
        raise
    except OSError as exc:
        raise AndroidBackupError(f"Không đọc được file Android Backup: {exc}") from exc


def extract_zalo(backup: str | Path, dest: str | Path,
                 reporter: Reporter = NULL_REPORTER, password: str = "") -> dict:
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
        if header.encryption.lower() != "none":
            master_iv, master_key = _master_key(header, password)
            stream = io.BufferedReader(_AesCbcReader(raw, master_key, master_iv),
                                       buffer_size=1 << 20)
        if header.compressed:
            stream = io.BufferedReader(_ZlibReader(stream), buffer_size=1 << 20)
        try:
            tf = tarfile.open(fileobj=stream, mode="r|")   # noqa: SIM115 - cần bắt lỗi ngay khi mở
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
                    reporter.status("Trích xuất Zalo: {:,} tệp".format(stats["selected"]))
                with contextlib.suppress(OSError):
                    reporter.emit(round(raw.tell() / total * 100, 2))
    reporter.log("Android Backup: {:,} mục; trích xuất {:,} tệp Zalo{}".format(
        stats["entries"], stats["selected"],
        "; đã giải mã bằng mật khẩu" if header.encryption.lower() != "none" else ""))
    if not stats["selected"]:
        raise AndroidBackupError(
            "Không thấy dữ liệu Zalo (apps/com.zing.zalo) trong ảnh Android Backup. "
            "Hãy chắc chắn bản sao lưu có chọn ứng dụng Zalo.")
    return stats
