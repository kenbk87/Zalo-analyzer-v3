"""Dò mật khẩu ảnh sao lưu bằng danh sách ứng viên (brute-force có kiểm soát).

Module này không biết định dạng ảnh sao lưu: nó chỉ sinh ứng viên và gọi một hàm kiểm tra
do lớp Android Backup / iTunes cung cấp. Mật khẩu đang thử không được ghi log, không đưa vào
thông điệp lỗi và không lưu vào case DB. Kết quả chỉ trả về mật khẩu đúng (nếu có) cho tiến
trình đang gọi.

Chiến lược mặc định là có kiểm soát: mật khẩu phổ biến, từ điển riêng, PIN ngắn, mẫu (mask)
hoặc bộ ký tự do người dùng chọn. Không tự ý chạy toàn bộ không gian mật khẩu dài vô hạn.
"""
from __future__ import annotations

import itertools
import string
import time
from collections.abc import Callable, Iterator
from dataclasses import dataclass
from pathlib import Path

# Danh sách ngắn, phổ biến; không phải từ điển đầy đủ. Người dùng có thể nạp từ điển riêng.
COMMON_PASSWORDS = (
    "123456", "123456789", "12345678", "1234567890", "12345", "123123", "111111",
    "000000", "666666", "888888", "999999", "555555", "777777", "121212", "112233",
    "654321", "987654321", "123321", "159753", "147258", "1q2w3e", "1q2w3e4r",
    "1qaz2wsx", "qazwsx", "qwerty", "qwerty123", "abc123", "abcdef", "abcd1234",
    "password", "Password", "passw0rd", "admin", "admin123", "welcome", "login",
    "iloveyou", "monkey", "dragon", "football", "baseball", "letmein", "master",
    "sunshine", "princess", "starwars", "whatever", "trustno1", "zalo", "zalo123",
    "zalo2020", "zalo2021", "zalo2022", "zalo2023", "zalo2024", "zalo2025", "zalo2026",
)

_MASK_SETS = {
    "d": string.digits,
    "l": string.ascii_lowercase,
    "u": string.ascii_uppercase,
    "a": string.ascii_letters + string.digits,
    "s": "!@#$%^&*()-_=+[]{};:,.?/",
    "x": string.hexdigits.lower()[:16],
}
_WORD_SUFFIXES = ("", "1", "12", "123", "1234", "!", "@", "#", "2020", "2021",
                  "2022", "2023", "2024", "2025", "2026")


@dataclass(frozen=True)
class PasswordSearchOptions:
    """Phạm vi dò mật khẩu. Mọi trường đều do người dùng chọn trong hộp thoại."""

    words: tuple[str, ...] = ()
    wordlist_path: str = ""
    use_common: bool = True
    use_pin: bool = True
    pin_min: int = 4
    pin_max: int = 6
    mask: str = ""
    charset: str = ""
    charset_min: int = 1
    charset_max: int = 4
    variants: bool = True
    max_attempts: int = 200_000
    # Tắt mặc định ở lớp core để test/headless không phụ thuộc hashcat; UI bật khi có GPU.
    use_gpu: bool = False
    hashcat_path: str = ""
    gpu_min_candidates: int = 10_000
    # Tệp rules của hashcat chỉ dùng khi dò bằng GPU (mở rộng từ điển); mask hậu tố
    # cho chế độ hybrid (từ + số) dùng được cho cả CPU và GPU. Để trống thì giữ cách cũ.
    rules: str = ""
    suffix_mask: str = ""
    # Thư mục giữ potfile/restore giữa các lần dò; trống = thư mục tạm dùng một lần.
    work_dir: str = ""


@dataclass(frozen=True)
class PasswordSearchResult:
    """Kết quả dò; chỉ có mật khẩu khi `found` là True."""

    password: str = ""
    attempts: int = 0
    elapsed: float = 0.0
    found: bool = False
    stopped: bool = False
    exhausted: bool = False

    @property
    def rate(self) -> float:
        return self.attempts / self.elapsed if self.elapsed > 0 else 0.0

    def __repr__(self) -> str:
        # Không đưa mật khẩu vào repr để tránh lộ khi log/ghi lỗi.
        return (f"PasswordSearchResult(found={self.found}, attempts={self.attempts}, "
                f"elapsed={self.elapsed:.3f}, stopped={self.stopped}, "
                f"exhausted={self.exhausted})")


def _iter_wordlist(path: str | Path, limit: int = 2_000_000) -> Iterator[str]:
    """Sinh từng mục từ điển, bỏ dòng trống/ghi chú và giới hạn số dòng."""
    try:
        with open(path, encoding="utf-8-sig", errors="replace") as fh:
            count = 0
            for line in fh:
                value = line.rstrip("\r\n")
                if not value or value.startswith("#"):
                    continue
                yield value
                count += 1
                if limit > 0 and count >= limit:
                    break
    except OSError as exc:
        raise ValueError("Không đọc được từ điển mật khẩu: " + str(exc)) from exc


def load_wordlist(path: str | Path, limit: int = 2_000_000) -> tuple[str, ...]:
    """Đọc từ điển (mỗi dòng một mật khẩu), bỏ dòng trống/ghi chú và giới hạn bộ nhớ."""
    return tuple(_iter_wordlist(path, limit))


def count_wordlist(path: str | Path, limit: int = 2_000_000) -> int:
    """Đếm số mục hợp lệ của từ điển mà không giữ toàn bộ nội dung trong bộ nhớ."""
    return sum(1 for _ in _iter_wordlist(path, limit))


def _word_variants(word: str) -> Iterator[str]:
    bases = [word]
    for variant in (word.lower(), word.upper(), word.capitalize()):
        if variant not in bases:
            bases.append(variant)
    for base in bases:
        for suffix in _WORD_SUFFIXES:
            yield base + suffix


def _mask_parts(mask: str) -> list[str]:
    parts: list[str] = []
    i = 0
    while i < len(mask):
        ch = mask[i]
        if ch == "?" and i + 1 < len(mask):
            nxt = mask[i + 1]
            if nxt == "?":
                parts.append("?")
                i += 2
                continue
            chars = _MASK_SETS.get(nxt.lower())
            if chars is not None:
                parts.append(chars)
                i += 2
                continue
        parts.append(ch)
        i += 1
    return parts


def mask_candidates(mask: str) -> Iterator[str]:
    """Sinh ứng viên từ mẫu, ví dụ `?u?l?l?l?d?d`."""
    mask = (mask or "").strip()
    if not mask:
        return
    parts = _mask_parts(mask)
    for combo in itertools.product(*parts):
        yield "".join(combo)


def mask_space_size(mask: str) -> int:
    """Số ứng viên lý thuyết của một mẫu; 0 nếu mẫu rỗng."""
    parts = _mask_parts((mask or "").strip())
    if not parts:
        return 0
    total = 1
    for part in parts:
        total *= len(part)
    return total


def charset_space_size(charset: str, min_len: int, max_len: int) -> int:
    """Số tổ hợp của Bộ ký tự trong khoảng độ dài, đúng giới hạn 1–16 của bộ sinh."""
    chars = tuple(dict.fromkeys(charset or ""))
    if not chars:
        return 0
    lo = max(1, min(min_len, max_len))
    hi = min(16, max(min_len, max_len))
    return sum(len(chars) ** length for length in range(lo, hi + 1))


def pin_space_size(min_len: int = 4, max_len: int = 6) -> int:
    """Số PIN số trong khoảng độ dài, đúng giới hạn 1–12 của bộ sinh."""
    lo = max(1, min(min_len, max_len))
    hi = min(12, max(min_len, max_len))
    return sum(10 ** length for length in range(lo, hi + 1))


def _numeric_pins(min_len: int, max_len: int) -> Iterator[str]:
    for length in range(min_len, max_len + 1):
        for combo in itertools.product(string.digits, repeat=length):
            yield "".join(combo)


def iter_candidates(options: PasswordSearchOptions) -> Iterator[str]:
    """Sinh ứng viên theo thứ tự ưu tiên; hạn chế lặp lại trong từ điển/biến thể."""
    if options.max_attempts < 1:
        raise ValueError("Số lần thử tối đa phải lớn hơn 0")
    words = list(options.words)
    if options.wordlist_path:
        words.extend(load_wordlist(options.wordlist_path))
    seen: set[str] = set()

    def fresh(candidate: str) -> Iterator[str]:
        if candidate and candidate not in seen:
            seen.add(candidate)
            yield candidate

    suffix = options.suffix_mask.strip()
    for word in words:
        word = str(word)
        if not word:
            continue
        if suffix:
            # Hybrid: từ gốc + hậu tố, dùng chung cho cả CPU lẫn hashcat -a 6.
            for tail in mask_candidates(suffix):
                yield from fresh(word + tail)
        if options.variants:
            for candidate in _word_variants(word):
                yield from fresh(candidate)
        else:
            yield from fresh(word)

    # Mẫu/bộ ký tự người dùng chỉ định được ưu tiên hơn không gian PIN mặc định.
    if options.mask.strip():
        # Các không gian sinh tự nhiên không lặp; không cần giữ set hàng triệu phần tử.
        yield from mask_candidates(options.mask)

    if options.charset:
        lo = max(1, min(options.charset_min, options.charset_max))
        hi = min(16, max(options.charset_min, options.charset_max))
        chars = tuple(dict.fromkeys(options.charset))
        for length in range(lo, hi + 1):
            for combo in itertools.product(chars, repeat=length):
                yield "".join(combo)

    if options.use_common:
        for candidate in COMMON_PASSWORDS:
            yield from fresh(candidate)

    if options.use_pin:
        lo = max(1, min(options.pin_min, options.pin_max))
        hi = min(12, max(options.pin_min, options.pin_max))
        yield from _numeric_pins(lo, hi)


def search_password(checker: Callable[[str], bool], options: PasswordSearchOptions,
                    on_progress: Callable[[int, float], None] | None = None,
                    stop: object | None = None) -> PasswordSearchResult:
    """Thử ứng viên cho tới khi đúng, hết phạm vi, đạt giới hạn hoặc bị dừng.

    `stop` chỉ cần có phương thức `is_set()` (thường là threading.Event). Hàm kiểm tra
    phải trả về True/False và tự bảo đảm không ghi mật khẩu vào log. Callback tiến độ chỉ
    nhận số lần thử và thời gian, không nhận mật khẩu.
    """
    started = time.monotonic()
    attempts = 0
    last_report = started
    for candidate in iter_candidates(options):
        if stop is not None and getattr(stop, "is_set", lambda: False)():
            return PasswordSearchResult(attempts=attempts, elapsed=time.monotonic() - started,
                                        stopped=True)
        if attempts >= options.max_attempts:
            return PasswordSearchResult(attempts=attempts, elapsed=time.monotonic() - started,
                                        exhausted=True)
        attempts += 1
        if checker(candidate):
            elapsed = time.monotonic() - started
            if on_progress is not None:
                on_progress(attempts, elapsed)
            return PasswordSearchResult(candidate, attempts, elapsed, found=True)
        now = time.monotonic()
        if on_progress is not None and (attempts % 100 == 0 or now - last_report >= 0.2):
            on_progress(attempts, now - started)
            last_report = now
    if on_progress is not None:
        on_progress(attempts, time.monotonic() - started)
    return PasswordSearchResult(attempts=attempts, elapsed=time.monotonic() - started,
                                exhausted=True)
