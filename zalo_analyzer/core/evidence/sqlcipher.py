"""Giải mã CSDL SQLCipher 4 — định dạng Zalo Desktop dùng cho các DB hội thoại.

Zalo PC (Electron) mã hóa từng file `.db` bằng SQLCipher 4 với tham số mặc định:
  * PBKDF2-HMAC-SHA512, 256.000 vòng, muối 16 byte nằm ở đầu trang 1;
  * AES-256-CBC cho phần thân trang; IV 16 byte và HMAC 64 byte nằm cuối trang;
  * khóa (passphrase) là chuỗi UIN 32 ký tự do máy chủ Zalo cấp lúc đăng nhập.

Phần này chỉ mở khóa chứ không tự sinh khóa; khóa do người dùng cung cấp (hoặc
tìm được bằng `desktop_key`). Mọi thao tác đọc đều chạy trên bản sao, không ghi
ngược vào tệp vật chứng.

`-wal`/`-journal` đi kèm cũng được xử lý: SQLCipher mã hóa cả trang trong WAL, còn
journal thì giữ nguyên trang thường — nếu ứng dụng bị đóng đột ngột, hai tệp này chứa
tin nhắn chưa kịp ghi vào DB chính (và cả bản CŨ của trang đã bị sửa/xóa).
"""
from __future__ import annotations

import hashlib
import hmac
import os
import shutil
import struct
from dataclasses import dataclass, field
from pathlib import Path

from cryptography.hazmat.primitives.ciphers import Cipher, algorithms, modes

from zalo_analyzer.core.recovery.journal import MAGIC as JOURNAL_MAGIC
from zalo_analyzer.core.recovery.journal import JournalError, JournalFile, page_checksum
from zalo_analyzer.core.recovery.wal import FRAME_HEADER as WAL_FRAME_HEADER
from zalo_analyzer.core.recovery.wal import HEADER_SIZE as WAL_HEADER_SIZE
from zalo_analyzer.core.recovery.wal import MAGIC_BE, MAGIC_LE, WalError, WalFile, wal_checksum

SQLCIPHER_PAGE_SIZE = 4096
SQLCIPHER_KDF_ITERATIONS = 256_000
SQLCIPHER_SALT_SIZE = 16
SQLCIPHER_IV_SIZE = 16
SQLCIPHER_HMAC_SIZE = 64
SQLCIPHER_RESERVE = SQLCIPHER_IV_SIZE + SQLCIPHER_HMAC_SIZE
SQLITE_HEADER = b"SQLite format 3\x00"


class SQLCipherError(ValueError):
    """Tệp không phải SQLCipher, sai khóa hoặc hỏng."""


def is_plain_sqlite(path: str | Path) -> bool:
    """True nếu tệp mở đầu bằng header SQLite thường (DB chưa mã hóa)."""
    try:
        with open(path, "rb") as f:
            head = f.read(16)
    except OSError:
        return False
    return head == SQLITE_HEADER


def looks_encrypted(path: str | Path) -> bool:
    """True nếu tệp có kích thước bội số trang nhưng không có header SQLite."""
    try:
        size = os.path.getsize(path)
        with open(path, "rb") as f:
            head = f.read(16)
    except OSError:
        return False
    return size >= SQLCIPHER_PAGE_SIZE and size % SQLCIPHER_PAGE_SIZE == 0 and head != SQLITE_HEADER


def derive_keys(passphrase: str, salt: bytes) -> tuple[bytes, bytes]:
    """(khóa mã hóa, khóa HMAC) từ passphrase và muối của trang 1."""
    text = (passphrase or "").strip()
    if not text:
        raise SQLCipherError("Khóa không được để trống")
    master = hashlib.pbkdf2_hmac("sha512", text.encode("utf-8"), salt,
                                 SQLCIPHER_KDF_ITERATIONS, dklen=32)
    mac_salt = bytes(b ^ 0x3A for b in salt)
    mac_key = hashlib.pbkdf2_hmac("sha512", master, mac_salt, 2, dklen=32)
    return master, mac_key


def _page_mac(mac_key: bytes, cipher: bytes, iv: bytes, pgno: int) -> bytes:
    h = hmac.new(mac_key, digestmod=hashlib.sha512)
    h.update(cipher)
    h.update(iv)
    h.update(struct.pack("<I", pgno))
    return h.digest()[:SQLCIPHER_HMAC_SIZE]


def _aes(key: bytes, iv: bytes, decrypt: bool):
    cipher = Cipher(algorithms.AES(key), modes.CBC(iv))
    return cipher.decryptor() if decrypt else cipher.encryptor()


def _decrypt_page(page: bytes, pgno: int, master: bytes, mac_key: bytes) -> bytes:
    if len(page) != SQLCIPHER_PAGE_SIZE:
        raise SQLCipherError("Trang CSDL không đủ kích thước")
    body = page[SQLCIPHER_SALT_SIZE:] if pgno == 1 else page
    cipher, iv = body[:-SQLCIPHER_RESERVE], body[-SQLCIPHER_RESERVE:-SQLCIPHER_HMAC_SIZE]
    stored = body[-SQLCIPHER_HMAC_SIZE:]
    if not hmac.compare_digest(_page_mac(mac_key, cipher, iv, pgno), stored):
        raise SQLCipherError("Sai khóa hoặc trang CSDL bị hỏng")
    dec = _aes(master, iv, decrypt=True)
    plain = dec.update(cipher) + dec.finalize()
    if pgno == 1:
        return SQLITE_HEADER + plain + b"\x00" * SQLCIPHER_RESERVE
    return plain + b"\x00" * SQLCIPHER_RESERVE


def _encrypt_page(plain: bytes, pgno: int, salt: bytes, master: bytes, mac_key: bytes) -> bytes:
    start = SQLCIPHER_SALT_SIZE if pgno == 1 else 0
    data = plain[start:SQLCIPHER_PAGE_SIZE - SQLCIPHER_RESERVE]
    iv = os.urandom(SQLCIPHER_IV_SIZE)
    enc = _aes(master, iv, decrypt=False)
    cipher = enc.update(data) + enc.finalize()
    mac = _page_mac(mac_key, cipher, iv, pgno)
    if pgno == 1:
        return salt + cipher + iv + mac
    return cipher + iv + mac


def _check_header(plain: bytes) -> None:
    if plain[:16] != SQLITE_HEADER:
        raise SQLCipherError("Sai khóa: trang đầu không phải header SQLite")
    page_size = int.from_bytes(plain[16:18], "big")
    if page_size != SQLCIPHER_PAGE_SIZE:
        raise SQLCipherError(f"Chỉ hỗ trợ trang {SQLCIPHER_PAGE_SIZE} byte (tệp dùng {page_size})")


def is_plain_head(head: bytes) -> bool:
    """True nếu khối đầu tệp là header SQLite thường (DB không mã hóa)."""
    return head[:16] == SQLITE_HEADER


def verify_page1(page1: bytes, passphrase: str) -> bool:
    """Kiểm tra khóa bằng trang 1 (4 096 byte) của DB SQLCipher, không cần tệp trên đĩa.

    Dùng khi DB nằm trong ảnh ổ cứng/ảnh RAM: giải mã trang đầu và so header SQLite,
    đồng thời HMAC của trang phải khớp nên khóa sai gần như không thể lọt.
    """
    if len(page1) < SQLCIPHER_PAGE_SIZE or is_plain_head(page1):
        return False
    try:
        master, mac_key = derive_keys(passphrase, page1[:SQLCIPHER_SALT_SIZE])
        plain = _decrypt_page(page1, 1, master, mac_key)
        _check_header(plain)
    except (SQLCipherError, ValueError):
        return False
    return True


def verify_key(path: str | Path, passphrase: str) -> bool:
    """Kiểm tra nhanh khóa: giải mã trang 1 của tệp và đối chiếu header SQLite."""
    try:
        with open(path, "rb") as f:
            page1 = f.read(SQLCIPHER_PAGE_SIZE)
    except OSError:
        return False
    return verify_page1(page1, passphrase)


def decrypt_file(src: str | Path, dst: str | Path, passphrase: str) -> int:
    """Giải mã toàn bộ `src` sang `dst` (SQLite thường). Trả về số trang đã ghi."""
    src, dst = Path(src), Path(dst)
    size = src.stat().st_size
    if size == 0 or size % SQLCIPHER_PAGE_SIZE:
        raise SQLCipherError(f"Kích thước tệp không phải bội số {SQLCIPHER_PAGE_SIZE}: {size}")
    with open(src, "rb") as fin:
        page1 = fin.read(SQLCIPHER_PAGE_SIZE)
        master, mac_key = derive_keys(passphrase, page1[:SQLCIPHER_SALT_SIZE])
        plain1 = _decrypt_page(page1, 1, master, mac_key)
        _check_header(plain1)
        dst.parent.mkdir(parents=True, exist_ok=True)
        pages = 1
        with open(dst, "wb") as fout:
            fout.write(plain1)
            pgno = 1
            while True:
                page = fin.read(SQLCIPHER_PAGE_SIZE)
                if not page:
                    break
                pgno += 1
                fout.write(_decrypt_page(page, pgno, master, mac_key))
                pages += 1
    return pages


def encrypt_file(src: str | Path, dst: str | Path, passphrase: str) -> int:
    """Mã hóa một CSDL SQLite thường thành SQLCipher 4 (dùng cho kiểm thử và kiểm chứng khóa)."""
    src, dst = Path(src), Path(dst)
    raw = src.read_bytes()
    if len(raw) % SQLCIPHER_PAGE_SIZE:
        raw += b"\x00" * (SQLCIPHER_PAGE_SIZE - len(raw) % SQLCIPHER_PAGE_SIZE)
    salt = os.urandom(SQLCIPHER_SALT_SIZE)
    master, mac_key = derive_keys(passphrase, salt)
    dst.parent.mkdir(parents=True, exist_ok=True)
    with open(dst, "wb") as fout:
        for index in range(0, len(raw), SQLCIPHER_PAGE_SIZE):
            pgno = index // SQLCIPHER_PAGE_SIZE + 1
            fout.write(_encrypt_page(raw[index:index + SQLCIPHER_PAGE_SIZE], pgno, salt, master, mac_key))
    return len(raw) // SQLCIPHER_PAGE_SIZE


def ensure_plain(src: str | Path, dst: str | Path, passphrase: str) -> bool:
    """Ghi bản đọc được sang `dst`: giải mã nếu đang mã hóa, sao chép nếu đã là SQLite thường.

    Trả về True nếu tệp gốc có mã hóa.
    """
    src, dst = Path(src), Path(dst)
    if is_plain_sqlite(src):
        dst.parent.mkdir(parents=True, exist_ok=True)
        dst.write_bytes(src.read_bytes())
        return False
    decrypt_file(src, dst, passphrase)
    return True


@dataclass
class PlainCopy:
    """Bản sao đọc được của một DB hội thoại, kèm WAL/journal đi kèm đã xử lý."""

    path: Path
    encrypted: bool = False
    wal_frames: int = 0
    wal_skipped: int = 0
    journal_pages: int = 0
    journal_skipped: int = 0
    notes: list[str] = field(default_factory=list)


def _file_salt(path: Path) -> bytes:
    with open(path, "rb") as handle:
        salt = handle.read(SQLCIPHER_SALT_SIZE)
    if len(salt) < SQLCIPHER_SALT_SIZE:
        raise SQLCipherError("Tệp quá ngắn để lấy muối")
    return salt


def decrypt_wal(src: str | Path, dst: str | Path, passphrase: str, salt: bytes) -> tuple[int, int]:
    """Giải mã `<db>-wal` của SQLCipher (từng khung trang) thành WAL SQLite thường.

    Trả về (số khung đã ghi, số khung bỏ qua). Khung không qua được HMAC (sai khóa/hỏng) bị bỏ;
    khung CŨ (salt của lần ghi trước) vẫn được giữ nhưng gắn salt khác để SQLite không phát lại,
    trong khi bước phục hồi vẫn quét được phiên bản trang cũ nằm trong đó.
    """
    src, dst = Path(src), Path(dst)
    with open(src, "rb") as handle:
        head = handle.read(WAL_HEADER_SIZE)
        if len(head) < WAL_HEADER_SIZE:
            return 0, 0
        magic, version, page_size, sequence, salt1, salt2, ck1, ck2 = struct.unpack(">8I", head)
        if magic not in (MAGIC_LE, MAGIC_BE) or page_size != SQLCIPHER_PAGE_SIZE:
            raise SQLCipherError("File WAL không thuộc SQLCipher 4 (sai magic hoặc page size)")
        big = magic == MAGIC_BE
        frame_size = WAL_FRAME_HEADER + page_size
        frames = max(0, (src.stat().st_size - WAL_HEADER_SIZE) // frame_size)
        master, mac_key = derive_keys(passphrase, salt)
        chain = wal_checksum(head[:24], 0, 0, big) == (ck1, ck2)
        c0, c1 = ck1, ck2
        # checksum của header mới cũng là hạt giống cho chuỗi checksum các khung
        h0, h1 = wal_checksum(struct.pack(">6I", magic, version, page_size, sequence, salt1, salt2),
                              0, 0, big)
        out = bytearray(WAL_HEADER_SIZE)
        o0, o1 = h0, h1
        written = skipped = 0
        for _ in range(frames):
            blob = handle.read(frame_size)
            if len(blob) < frame_size:
                break
            pgno, commit, frame1, frame2, hc1, hc2 = struct.unpack(">6I", blob[:WAL_FRAME_HEADER])
            valid = chain and (frame1, frame2) == (salt1, salt2)
            if valid:
                n0, n1 = wal_checksum(blob[:8] + blob[WAL_FRAME_HEADER:], c0, c1, big)
                valid = (n0, n1) == (hc1, hc2)
                if valid:
                    c0, c1 = n0, n1
            chain = valid
            try:
                page = _decrypt_page(blob[WAL_FRAME_HEADER:], pgno, master, mac_key)
            except SQLCipherError:
                skipped += 1
                chain = False
                continue
            if valid:
                out_salt = (salt1, salt2)
            else:
                out_salt = (salt1 ^ 0xFFFFFFFF, salt2 ^ 0xFFFFFFFF)
            o0, o1 = wal_checksum(struct.pack(">2I", pgno, commit) + page, o0, o1, big)
            out += struct.pack(">6I", pgno, commit, *out_salt, o0, o1)
            out += page
            written += 1
    if not written:
        return 0, skipped
    out[0:WAL_HEADER_SIZE] = struct.pack(">8I", magic, version, page_size, sequence, salt1, salt2, h0, h1)
    dst.parent.mkdir(parents=True, exist_ok=True)
    dst.write_bytes(bytes(out))
    return written, skipped


def decrypt_journal(src: str | Path, dst: str | Path, passphrase: str, salt: bytes) -> tuple[int, int]:
    """Chuẩn hóa `<db>-journal`: giữ trang vốn đã thường, giải mã trang bị mã hóa.

    Trả về (số bản ghi giữ lại, số bản ghi bỏ). SQLCipher thường ghi journal dạng trang thường
    nên chỉ khi checksum không khớp mới thử giải mã theo số trang.
    """
    src, dst = Path(src), Path(dst)
    journal = JournalFile(src, SQLCIPHER_PAGE_SIZE)
    master, mac_key = derive_keys(passphrase, salt)
    kept: list[tuple[int, bytes]] = []
    dropped = 0
    for page in journal.pages():
        data = page.data
        if not page.checksum_ok:
            try:
                data = _decrypt_page(page.data, page.page_number, master, mac_key)
            except SQLCipherError:
                dropped += 1
                continue
        kept.append((page.page_number, data))
    body = bytearray(journal.sector_size)
    struct.pack_into(">8sIIIII", body, 0, JOURNAL_MAGIC, len(kept), journal.checksum_init,
                     journal.db_pages, journal.sector_size, journal.page_size)
    for number, data in kept:
        body += number.to_bytes(4, "big") + data
        body += page_checksum(data, journal.checksum_init).to_bytes(4, "big")
    dst.parent.mkdir(parents=True, exist_ok=True)
    dst.write_bytes(bytes(body))
    return len(kept), dropped


def _plain_wal_frames(path: Path) -> int:
    try:
        return len(WalFile(path).frames())
    except (WalError, OSError):
        return 0


def prepare_plain(src: str | Path, dst: str | Path, passphrase: str) -> PlainCopy:
    """Ghi bản đọc được sang `dst` và xử lý WAL/journal đi kèm (nếu có).

    WAL được giải mã từng khung rồi tính lại checksum, nên SQLite tự phát lại giao dịch đã commit
    khi mở `dst` (không cần checkpoint thủ công); journal được chuẩn hóa để bước phục hồi đọc được
    các phiên bản trang cũ.
    """
    src, dst = Path(src), Path(dst)
    copy = PlainCopy(path=dst)
    copy.encrypted = ensure_plain(src, dst, passphrase)
    salt = _file_salt(src) if copy.encrypted else b""
    wal = Path(str(src) + "-wal")
    if wal.is_file():
        try:
            if copy.encrypted:
                copy.wal_frames, copy.wal_skipped = decrypt_wal(wal, Path(str(dst) + "-wal"), passphrase, salt)
            else:
                shutil.copyfile(wal, Path(str(dst) + "-wal"))
                copy.wal_frames = _plain_wal_frames(wal)
        except (SQLCipherError, WalError, OSError) as exc:
            copy.notes.append(f"Không đọc được WAL: {exc}")
    journal = Path(str(src) + "-journal")
    if journal.is_file():
        try:
            if copy.encrypted:
                copy.journal_pages, copy.journal_skipped = decrypt_journal(
                    journal, Path(str(dst) + "-journal"), passphrase, salt)
            else:
                shutil.copyfile(journal, Path(str(dst) + "-journal"))
                copy.journal_pages = len(JournalFile(journal, SQLCIPHER_PAGE_SIZE).pages())
        except (SQLCipherError, JournalError, OSError) as exc:
            copy.notes.append(f"Không đọc được journal: {exc}")
    if copy.wal_skipped:
        copy.notes.append(f"{copy.wal_skipped} khung WAL không giải mã được (sai khóa hoặc hỏng)")
    if copy.journal_skipped:
        copy.notes.append(f"{copy.journal_skipped} bản ghi journal không giải mã được")
    return copy

