"""Tăng tốc dò mật khẩu bằng GPU qua hashcat (tùy chọn) và đọc thông số thiết bị.

Module này không gửi dữ liệu ra ngoài. Bản phát hành có kèm hashcat trong tools/hashcat;
ứng dụng ưu tiên bản kèm sẵn, sau đó mới đến hashcat người dùng chọn, HASHCAT_PATH hoặc
PATH. Nếu không có hashcat/GPU, lớp gọi quay lại dò bằng CPU như trước.

Ứng viên đơn giản được ghi ra tệp; không gian mask/charset/PIN để hashcat tự sinh
bằng -a 3, từ điển có thể mở rộng bằng rules và hybrid (từ + hậu tố). Khi truyền
work_dir, potfile/restore được giữ lại để lần chạy sau resume; thư mục tạm dùng
một lần vẫn bị xóa trong finally. Mật khẩu không được ghi log.
"""
from __future__ import annotations

import hashlib
import itertools
import json
import os
import re
import shutil
import string
import subprocess
import sys
import tempfile
import time
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from threading import Event

from .password_search import (
    _MASK_SETS,
    COMMON_PASSWORDS,
    PasswordSearchOptions,
    PasswordSearchResult,
    _word_variants,
    charset_space_size,
    load_wordlist,
    mask_candidates,
    mask_space_size,
    pin_space_size,
)

__all__ = [
    "GpuDevice", "GpuEnvironment", "GpuSnapshot", "GpuSearchError",
    "HashcatSearcher", "detect_gpu_environment", "find_hashcat",
    "is_bundled_hashcat", "min_gpu_candidates", "read_nvidia_metrics",
]

_CREATE_NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)
# Dưới ngưỡng này, thời gian khởi động hashcat lớn hơn lợi ích GPU.
MIN_GPU_CANDIDATES = 10_000
# Mode 14800 (iTunes) dùng PBKDF2 rất chậm: CPU chỉ ~0,2 H/s so với GPU hàng trăm H/s.
_ALWAYS_GPU_MODES = frozenset({14800})
_ENV_CACHE: dict[tuple[str, float], GpuEnvironment] = {}


def min_gpu_candidates(mode: int, configured: int = MIN_GPU_CANDIDATES) -> int:
    """Ngưỡng tối thiểu để dùng GPU, điều chỉnh theo mode hashcat.

    iTunes (14800) luôn có lợi trên GPU nên hạ ngưỡng xuống 1. Các mode khác
    chỉ cần đủ việc để bù thời gian khởi động hashcat; mức trần 1.000 tránh
    việc người dùng đặt ngưỡng quá cao khiến GPU không bao giờ được dùng.
    """
    if int(mode) in _ALWAYS_GPU_MODES:
        return 1
    return max(1, min(int(configured), 1_000))


class GpuSearchError(Exception):
    """hashcat không chạy được hoặc dừng bất thường."""


@dataclass(frozen=True)
class GpuDevice:
    """Một thiết bị GPU do hashcat nhận diện."""

    name: str
    memory_total: int = 0
    driver: str = ""


@dataclass(frozen=True)
class GpuEnvironment:
    """Kết quả dò hashcat + GPU, dùng để quyết định dò GPU hay CPU."""

    hashcat: str | None = None
    devices: tuple[GpuDevice, ...] = ()
    error: str = ""
    supports_profile_dir: bool = True

    @property
    def available(self) -> bool:
        return bool(self.hashcat and self.devices)

    @property
    def device(self) -> GpuDevice | None:
        return self.devices[0] if self.devices else None


@dataclass(frozen=True)
class GpuSnapshot:
    """Thông số GPU tại một thời điểm, để UI hiển thị khi dò mật khẩu."""

    backend: str = "CPU"
    device: str = ""
    utilization: int | None = None
    temperature: int | None = None
    fan: int | None = None
    memory_used: int | None = None
    memory_total: int | None = None
    core_clock: int | None = None
    memory_clock: int | None = None
    power: float | None = None
    speed: float | None = None
    note: str = ""
    active: bool = False


def _bundled_hashcat_roots() -> list[Path]:
    """Thư mục hashcat đi kèm ứng dụng, kể cả khi đã đóng gói."""
    roots = [Path(__file__).resolve().parents[3] / "tools" / "hashcat"]
    if getattr(sys, "frozen", False):
        roots.insert(0, Path(sys.executable).resolve().parent / "tools" / "hashcat")
        meipass = getattr(sys, "_MEIPASS", "")
        if meipass:
            roots.insert(0, Path(meipass) / "tools" / "hashcat")
    return roots


def find_hashcat(explicit: str = "") -> str | None:
    """Tìm hashcat: đường dẫn người dùng chọn, HASHCAT_PATH, bản kèm sẵn, rồi PATH."""
    candidates: list[str] = []
    if explicit.strip():
        candidates.append(explicit.strip().strip(chr(34)))
    env_path = os.environ.get("HASHCAT_PATH", "").strip()
    if env_path:
        candidates.append(env_path.strip(chr(34)))
    for root in _bundled_hashcat_roots():
        candidates.extend((str(root / "hashcat.exe"), str(root / "hashcat")))
    for name in ("hashcat", "hashcat.exe"):
        found = shutil.which(name)
        if found:
            candidates.append(found)
    roots = [
        Path.home() / "hashcat",
        Path(sys.executable).resolve().parent / "hashcat",
        Path(sys.executable).resolve().parent / "tools" / "hashcat",
    ]
    local = os.environ.get("LOCALAPPDATA", "")
    if local:
        roots.append(Path(local) / "hashcat")
    roots.extend((Path("C:/hashcat"), Path("C:/Program Files/hashcat")))
    for root in roots:
        candidates.extend((str(root / "hashcat.exe"), str(root / "hashcat")))
    for candidate in candidates:
        try:
            path = Path(candidate)
            if path.is_file():
                return str(path.resolve())
        except OSError:
            continue
    return None


def is_bundled_hashcat(path: str) -> bool:
    """True nếu đường dẫn nằm trong thư mục hashcat kèm sẵn của ứng dụng."""
    if not path:
        return False
    try:
        target = Path(path).resolve()
    except OSError:
        return False
    for root in _bundled_hashcat_roots():
        try:
            target.relative_to(root.resolve())
            return True
        except (OSError, ValueError):
            continue
    return False


def _run_hidden(args: list[str], timeout: float) -> subprocess.CompletedProcess:
    return subprocess.run(
        args, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT, text=True, encoding="utf-8", errors="replace",
        timeout=timeout, creationflags=_CREATE_NO_WINDOW, check=False)


def _parse_devices(text: str) -> tuple[GpuDevice, ...]:
    """Đọc phần OpenCL Info của `hashcat -I`, chỉ giữ thiết bị GPU."""
    devices: list[GpuDevice] = []
    current: dict[str, str] = {}
    for raw in text.splitlines():
        line = raw.strip()
        if line.startswith("Backend Device ID"):
            if current:
                _append_device(devices, current)
            current = {}
            continue
        for key, attr in (("Type", "kind"), ("Name", "name"),
                          ("Memory.Total", "memory"), ("Driver.Version", "driver")):
            match = re.match(r"^" + re.escape(key) + r"\.+\s*:\s*(.+)$", line)
            if match:
                current[attr] = match.group(1).strip()
                break
    if current:
        _append_device(devices, current)
    return tuple(devices)


def _append_device(devices: list[GpuDevice], current: dict[str, str]) -> None:
    if current.get("kind", "").upper() != "GPU":
        return
    name = current.get("name", "").strip()
    if not name:
        return
    memory = 0
    match = re.search(r"(\d+)", current.get("memory", ""))
    if match:
        memory = int(match.group(1))
    devices.append(GpuDevice(name=name, memory_total=memory,
                            driver=current.get("driver", "")))


def detect_gpu_environment(hashcat_path: str = "", refresh: bool = False) -> GpuEnvironment:
    """Chạy `hashcat -I` một lần và lưu kết quả; lỗi được mô tả ngắn gọn."""
    exe = find_hashcat(hashcat_path)
    if not exe:
        return GpuEnvironment(error="Chưa tìm thấy hashcat")
    try:
        stamp = Path(exe).stat().st_mtime
    except OSError:
        stamp = 0.0
    key = (exe, stamp)
    if not refresh and key in _ENV_CACHE:
        return _ENV_CACHE[key]
    profiles = True
    proc = None
    try:
        with tempfile.TemporaryDirectory(prefix="zalo_gpu_info_") as tmp:
            proc = _run_hidden([exe, "-I", "--profile-dir", tmp], 20.0)
    except (OSError, subprocess.SubprocessError):
        profiles = False
    devices = _parse_devices(((proc.stdout or "") + "\n" + (proc.stderr or ""))
                             if proc is not None else "")
    if not devices and (proc is None or proc.returncode != 0):
        # hashcat cũ không có --profile-dir; thử lại kiểu truyền thống.
        profiles = False
        try:
            proc = _run_hidden([exe, "-I"], 20.0)
        except (OSError, subprocess.SubprocessError) as exc:
            env = GpuEnvironment(hashcat=exe,
                                 error="Không chạy được hashcat: " + type(exc).__name__)
            _ENV_CACHE[key] = env
            return env
        devices = _parse_devices((proc.stdout or "") + "\n" + (proc.stderr or ""))
    if not devices:
        if proc is None or proc.returncode != 0:
            env = GpuEnvironment(hashcat=exe, error="hashcat không nhận diện được GPU")
        else:
            env = GpuEnvironment(hashcat=exe, error="hashcat không thấy thiết bị GPU")
    else:
        env = GpuEnvironment(hashcat=exe, devices=devices,
                             supports_profile_dir=profiles)
    _ENV_CACHE[key] = env
    return env


def _parse_nvidia_line(
        line: str) -> tuple[int | None, int | None, int | None, float | None, int | None]:
    parts = [p.strip() for p in line.split(",")]
    if len(parts) < 6:
        return (None, None, None, None, None)

    def integer(value: str) -> int | None:
        try:
            return int(float(value))
        except (TypeError, ValueError):
            return None

    def number(value: str) -> float | None:
        try:
            return float(value)
        except (TypeError, ValueError):
            return None

    return (integer(parts[0]), integer(parts[1]), integer(parts[2]),
            number(parts[4]), integer(parts[5]))


def read_nvidia_metrics() -> tuple[int | None, int | None, int | None, float | None, int | None] | None:
    """Đọc (sử dụng %, VRAM dùng MB, VRAM tổng MB, công suất W, quạt %) từ nvidia-smi."""
    exe = shutil.which("nvidia-smi")
    if not exe:
        return None
    try:
        proc = _run_hidden([
            exe, "--query-gpu=utilization.gpu,memory.used,memory.total,"
            "temperature.gpu,power.draw,fan.speed",
            "--format=csv,noheader,nounits",
        ], 3.0)
    except (OSError, subprocess.SubprocessError):
        return None
    if proc.returncode != 0 or not (proc.stdout or "").strip():
        return None
    values = _parse_nvidia_line(proc.stdout.splitlines()[0])
    if all(value is None for value in values):
        return None
    return values


def _snapshot_from_status(payload: dict, device_name: str,
                          memory_total: int) -> GpuSnapshot:
    devices = payload.get("devices") or []
    dev = devices[0] if isinstance(devices, list) and devices else {}
    if not isinstance(dev, dict):
        dev = {}

    def as_int(value) -> int | None:
        try:
            number = int(value)
            return number if number >= 0 else None
        except (TypeError, ValueError):
            return None

    def as_float(value) -> float | None:
        try:
            number = float(value)
            return number if number >= 0 else None
        except (TypeError, ValueError):
            return None

    nvidia = read_nvidia_metrics()
    mem_used = nvidia[1] if nvidia else None
    mem_total = (nvidia[2] if nvidia else None) or memory_total or None
    power = nvidia[3] if nvidia else None
    if power is None:
        power = as_float(dev.get("power"))
    util = as_int(dev.get("util"))
    if util is None and nvidia:
        util = nvidia[0]
    return GpuSnapshot(
        backend="GPU",
        device=str(dev.get("device_name") or device_name or "GPU"),
        utilization=util,
        temperature=as_int(dev.get("temp")),
        fan=as_int(dev.get("fanspeed")),
        memory_used=mem_used,
        memory_total=mem_total,
        core_clock=as_int(dev.get("corespeed")),
        memory_clock=as_int(dev.get("memoryspeed")),
        power=power,
        speed=as_float(dev.get("speed")),
        active=True)


def _attempts_from_status(payload: dict, elapsed: float, total: int) -> int:
    """Số ứng viên đã thử theo hashcat.

    Hashcat 8.1 báo progress = [0, tổng] trong phần lớn thời gian chạy và
    chỉ cập nhật khi kết thúc, nên nếu chưa có progress thật thì ước tính từ
    tốc độ và thời gian chạy. Nhờ vậy thanh tiến trình không đứng ở 0.
    """
    progress = payload.get("progress")
    if isinstance(progress, (list, tuple)) and progress:
        try:
            done = int(progress[0])
        except (TypeError, ValueError):
            done = 0
        if done > 0:
            return min(done, total) if total > 0 else done

    speed = 0.0
    devices = payload.get("devices")
    if isinstance(devices, list):
        for device in devices:
            if not isinstance(device, dict):
                continue
            kind = str(device.get("device_type") or "").upper()
            if kind and kind != "GPU":
                continue
            try:
                speed += max(0.0, float(device.get("speed") or 0))
            except (TypeError, ValueError):
                continue
    if speed <= 0:
        return 0

    runtime = payload.get("time_running")
    try:
        seconds = float(runtime) if runtime is not None else elapsed
    except (TypeError, ValueError):
        seconds = elapsed
    estimate = int(speed * max(0.0, seconds))
    return min(estimate, total) if total > 0 else estimate


def _candidate_index(path: Path, password: str) -> int:
    """Vị trí 1-based của mật khẩu trong danh sách ứng viên, 0 nếu không thấy."""
    if not password:
        return 0
    try:
        with path.open("r", encoding="utf-8", errors="replace", newline="") as fh:
            for index, line in enumerate(fh, 1):
                if line.rstrip("\r\n") == password:
                    return index
    except OSError:
        return 0
    return 0


def _cracked_from_files(outfile: Path, potfile: Path) -> str:
    """Đọc mật khẩu đã crack từ outfile (ưu tiên) hoặc potfile."""
    for path in (outfile, potfile):
        try:
            text = path.read_text(encoding="utf-8", errors="replace")
        except OSError:
            continue
        for raw in text.splitlines():
            line = raw.rstrip("\r")
            if not line:
                continue
            if path == outfile:
                return line
            # Potfile dạng "<hash>:<mật khẩu>"; hash không chứa dấu hai chấm.
            if ":" in line:
                return line.split(":", 1)[1]
    return ""


# --------------------------------------------------------------------------- #
# Kế hoạch tấn công: ứng viên đơn giản ghi ra tệp, không gian lớn để hashcat tự sinh.
# --------------------------------------------------------------------------- #
_RULE_ESTIMATE = 66          # best66.rule có 66 quy tắc
_MAX_CHARSET_LENGTH = 16
_MAX_PIN_LENGTH = 12


@dataclass(frozen=True)
class _Stage:
    """Một lượt hashcat: tham số trước/sau tệp hash và số ứng viên dự kiến."""

    label: str
    pre: tuple[str, ...]
    post: tuple[str, ...]
    count: int
    wordlist: Path | None = None


def _charset_argument(chars: str) -> str:
    """Bộ ký tự sang cú pháp hashcat (dấu ? phải nhân đôi)."""
    return "".join("??" if ch == "?" else ch for ch in chars)


def _hashcat_mask(mask: str) -> tuple[str, list[tuple[str, str]]]:
    """Đổi mask kiểu Python (?d ?l ?u ?a ?s ?x) sang mask hashcat.

    Trả về (mask, danh sách (số hiệu charset, bộ ký tự)). ?d/?l/?u/?x dùng
    builtin tương ứng; ?a và ?s dùng charset tùy chỉnh vì nội dung khác
    builtin cùng tên của hashcat.
    """
    text = (mask or "").strip()
    custom: dict[str, str] = {}
    flags: list[tuple[str, str]] = []
    out: list[str] = []
    i = 0
    while i < len(text):
        ch = text[i]
        if ch == "?" and i + 1 < len(text):
            nxt = text[i + 1]
            if nxt == "?":
                out.append("??")
                i += 2
                continue
            low = nxt.lower()
            chars = _MASK_SETS.get(low)
            if chars is not None:
                if low in ("d", "l", "u"):
                    out.append("?" + low)
                elif low == "x":
                    out.append("?h")
                else:
                    if low not in custom:
                        symbol = str(len(custom) + 1)
                        custom[low] = symbol
                        flags.append((symbol, _charset_argument(chars)))
                    out.append("?" + custom[low])
                i += 2
                continue
        out.append("??" if ch == "?" else ch)
        i += 1
    return "".join(out), flags


def _iter_words(words: list[str], variants: bool):
    """Ứng viên từ danh sách từ, kèm biến thể hoa/thường/hậu tố nếu bật."""
    for word in words:
        if variants:
            yield from _word_variants(word)
        else:
            yield word


def _iter_hybrid(words: list[str], mask: str):
    """Ứng viên hybrid (từ + hậu tố) khi không đủ chỗ cho hashcat -a 6."""
    for word in words:
        for suffix in mask_candidates(mask):
            yield word + suffix


def _iter_charset(chars: tuple[str, ...], low: int, high: int):
    for length in range(low, high + 1):
        for combo in itertools.product(chars, repeat=length):
            yield "".join(combo)


def _iter_pin(low: int, high: int):
    for length in range(low, high + 1):
        for combo in itertools.product(string.digits, repeat=length):
            yield "".join(combo)


_STALE_SECONDS = 7 * 24 * 60 * 60


def _sweep_stale(root: Path, target: str) -> None:
    """Dọn session/restore cũ (>7 ngày) của cùng hash để thư mục không phình ra."""
    now = time.time()
    for path in root.glob("zalo-" + target + "*"):
        try:
            if now - path.stat().st_mtime <= _STALE_SECONDS:
                continue
            if path.is_dir():
                shutil.rmtree(path, ignore_errors=True)
            else:
                path.unlink(missing_ok=True)
        except OSError:
            continue


def _plan_stages(root: Path, options: PasswordSearchOptions,
                 stop: Event | None = None) -> list[_Stage]:
    """Chia phạm vi dò thành các lượt hashcat, ưu tiên không gian sinh tự nhiên.

    Mỗi lượt bị giới hạn bởi ngân sách còn lại (`max_attempts`). Không gian
    mask/charset/PIN vừa ngân sách được hashcat sinh bằng -a 3; phần còn lại
    ghi ra tệp như trước để giữ đúng giới hạn lượt thử.
    """
    budget = max(0, int(options.max_attempts))
    stages: list[_Stage] = []
    pending: list = []
    seen: set[str] = set()

    def flush() -> None:
        nonlocal budget
        if not pending or budget <= 0:
            pending.clear()
            return
        limit = budget
        path = root / ("candidates%d.txt" % len(stages))
        written = 0
        try:
            with open(path, "w", encoding="utf-8", newline="\n") as fh:
                for source in pending:
                    for candidate in source:
                        if written >= limit:
                            break
                        if stop is not None and stop.is_set():
                            break
                        text = str(candidate)
                        if not text or text in seen:
                            continue
                        seen.add(text)
                        fh.write(text + "\n")
                        written += 1
                    if written >= limit or (stop is not None and stop.is_set()):
                        break
        except OSError as exc:
            raise GpuSearchError("Không tạo được danh sách ứng viên tạm") from exc
        pending.clear()
        if written:
            budget = limit - written
            stages.append(_Stage("danh sách", ("-a", "0"), (str(path),), written, path))

    words = [str(word) for word in options.words if str(word)]
    if options.wordlist_path:
        words.extend(load_wordlist(options.wordlist_path))

    if words:
        suffix = options.suffix_mask.strip()
        # hashcat -a 6 áp rules SAU khi ghép mask, nên rules + hậu tố phải chạy thành
        # hai lượt riêng để tập ứng viên đúng như người dùng mong đợi (và rẻ hơn).
        rules_done = False
        if options.rules:
            count = len(words) * _RULE_ESTIMATE
            if count <= budget:
                flush()
                path = root / "words.txt"
                path.write_text("\n".join(dict.fromkeys(words)) + "\n", encoding="utf-8")
                stages.append(_Stage("từ điển + rules",
                                     ("-a", "0", "-r", options.rules), (str(path),), count))
                budget -= count
                rules_done = True
        if suffix:
            space = mask_space_size(suffix)
            count = len(words) * space
            if space and count <= budget:
                flush()
                path = root / "words.txt"
                path.write_text("\n".join(dict.fromkeys(words)) + "\n", encoding="utf-8")
                mask, flags = _hashcat_mask(suffix)
                pre = ["-a", "6"]
                for symbol, value in flags:
                    pre += ["-" + symbol, value]
                stages.append(_Stage("hybrid", tuple(pre), (str(path), mask), count))
                budget -= count
            else:
                pending.append(_iter_hybrid(words, suffix))
        elif not rules_done:
            pending.append(_iter_words(words, options.variants))

    mask = options.mask.strip()
    if mask:
        space = mask_space_size(mask)
        if space and space <= budget:
            flush()
            converted, flags = _hashcat_mask(mask)
            pre = ["-a", "3"]
            for symbol, value in flags:
                pre += ["-" + symbol, value]
            stages.append(_Stage("mask", tuple(pre), (converted,), space))
            budget -= space
        else:
            pending.append(mask_candidates(mask))

    chars = tuple(dict.fromkeys(options.charset or ""))
    if chars:
        low = max(1, min(options.charset_min, options.charset_max))
        high = min(_MAX_CHARSET_LENGTH, max(options.charset_min, options.charset_max))
        space = charset_space_size(options.charset, low, high)
        if space and space <= budget:
            flush()
            pre = ["-a", "3", "-1", _charset_argument("".join(chars)),
                   "--increment", "--increment-min", str(low),
                   "--increment-max", str(high)]
            stages.append(_Stage("bộ ký tự", tuple(pre), ("?1" * high,), space))
            budget -= space
        else:
            pending.append(_iter_charset(chars, low, high))

    if options.use_common:
        pending.append(iter(COMMON_PASSWORDS))

    if options.use_pin:
        low = max(1, min(options.pin_min, options.pin_max))
        high = min(_MAX_PIN_LENGTH, max(options.pin_min, options.pin_max))
        space = pin_space_size(low, high)
        if space and space <= budget:
            flush()
            pre = ["-a", "3", "--increment", "--increment-min", str(low),
                   "--increment-max", str(high)]
            stages.append(_Stage("PIN", tuple(pre), ("?d" * high,), space))
            budget -= space
        else:
            pending.append(_iter_pin(low, high))

    flush()
    return stages


class HashcatSearcher:
    """Dò một hash Android/iOS bằng hashcat trên GPU.

    Ứng viên đơn giản (từ điển, biến thể) ghi ra tệp; không gian mask/charset/PIN
    để hashcat tự sinh bằng -a 3; từ điển lớn có thể mở rộng bằng -r rules và
    từ + hậu tố số dùng -a 6. Potfile và restore nằm trong `work_dir` để lần dò
    sau không làm lại việc đã xong. Potfile chứa mật khẩu đã tìm (dạng thô), nên
    thư mục này cần được bảo vệ và có thể xóa khi không cần dò lại.
    """

    def __init__(self, hashcat: str, mode: int, hash_line: str,
                 supports_profile_dir: bool = True) -> None:
        self.hashcat = hashcat
        self.mode = int(mode)
        self.hash_line = hash_line
        self.supports_profile_dir = supports_profile_dir

    def search(self, options: PasswordSearchOptions,
               on_progress: Callable[[int, float], None] | None = None,
               stop: Event | None = None,
               on_status: Callable[[GpuSnapshot], None] | None = None,
               device_name: str = "", memory_total: int = 0,
               min_candidates: int = MIN_GPU_CANDIDATES,
               work_dir: str | Path | None = None,
               ) -> PasswordSearchResult | None:
        """Trả kết quả, hoặc None khi danh sách quá nhỏ để GPU có lợi.

        `None` không phải lỗi: lớp gọi sẽ tiếp tục dò bằng CPU. Lỗi hashcat
        thật sự được báo bằng GpuSearchError để lớp gọi quyết định fallback.
        `work_dir` giữ potfile/restore giữa các lần chạy; bỏ trống thì dùng
        thư mục tạm và không resume được.
        """
        if options.max_attempts < 1:
            raise ValueError("Số lần thử tối đa phải lớn hơn 0")
        if stop is not None and stop.is_set():
            return PasswordSearchResult(stopped=True)
        if on_status is not None:
            on_status(GpuSnapshot(backend="GPU", device=device_name or "GPU",
                                  memory_total=memory_total or None,
                                  note="Đang khởi tạo GPU…", active=True))
        started = time.monotonic()
        temp: tempfile.TemporaryDirectory | None = None
        if work_dir:
            root = Path(work_dir)
            try:
                root.mkdir(parents=True, exist_ok=True)
            except OSError:
                # Không ghi được thư mục lâu dài (quyền/ổ đầy): vẫn dò được bằng thư mục tạm.
                temp = tempfile.TemporaryDirectory(prefix="zalo_gpu_")
                root = Path(temp.name)
        else:
            temp = tempfile.TemporaryDirectory(prefix="zalo_gpu_")
            root = Path(temp.name)
        try:
            return self._search_in(root, options, started, on_progress, stop,
                                   on_status, device_name, memory_total, min_candidates)
        finally:
            if temp is not None:
                temp.cleanup()

    def _search_in(self, root: Path, options: PasswordSearchOptions, started: float,
                   on_progress: Callable[[int, float], None] | None, stop: Event | None,
                   on_status: Callable[[GpuSnapshot], None] | None, device_name: str,
                   memory_total: int, min_candidates: int) -> PasswordSearchResult | None:
        target = hashlib.sha256(
            (str(self.mode) + "|" + self.hash_line).encode("utf-8")).hexdigest()[:16]
        fingerprint = repr(options)
        if options.wordlist_path:
            try:
                stat = Path(options.wordlist_path).stat()
                fingerprint += f"|{stat.st_size}|{stat.st_mtime_ns}"
            except OSError:
                pass
        key = hashlib.sha256(fingerprint.encode("utf-8")).hexdigest()[:12]
        _sweep_stale(root, target)
        session = "zalo-" + target + "-" + key
        session_dir = root / session
        session_dir.mkdir(parents=True, exist_ok=True)
        hash_file = session_dir / "target.txt"
        hash_file.write_text(self.hash_line + "\n", encoding="ascii")
        outfile = session_dir / "recovered.txt"
        potfile = root / ("target-" + target + ".potfile")
        profile = session_dir / "profile"
        profile.mkdir(exist_ok=True)

        stages = _plan_stages(session_dir, options, stop)
        planned = sum(stage.count for stage in stages)
        if stop is not None and stop.is_set():
            return PasswordSearchResult(attempts=0, elapsed=time.monotonic() - started,
                                        stopped=True)
        if planned == 0:
            shutil.rmtree(session_dir, ignore_errors=True)
            return PasswordSearchResult(exhausted=True, elapsed=time.monotonic() - started)
        if planned < min_candidates:
            shutil.rmtree(session_dir, ignore_errors=True)
            return None

        sessions = [session + "-" + str(index) for index in range(len(stages))]
        restores = [root / (name + ".restore") for name in sessions]

        def finish() -> None:
            if stop is not None and stop.is_set():
                return
            for path in restores:
                path.unlink(missing_ok=True)
            shutil.rmtree(session_dir, ignore_errors=True)

        attempts_total = 0
        for index, stage in enumerate(stages):
            if stop is not None and stop.is_set():
                return PasswordSearchResult(attempts=attempts_total,
                                            elapsed=time.monotonic() - started, stopped=True)
            if attempts_total >= options.max_attempts:
                break
            marker = session_dir / ("stage%d.done" % index)
            if marker.exists():
                attempts_total += stage.count
                continue
            outfile.unlink(missing_ok=True)
            run_attempts = 0
            stopped = False
            args = [self.hashcat, "-m", str(self.mode), *stage.pre, str(hash_file),
                    *stage.post, "--status", "--status-json", "--status-timer", "1",
                    "--potfile-path", str(potfile), "--outfile", str(outfile),
                    "--outfile-format", "2", "--session", sessions[index],
                    "--restore-file-path", str(restores[index]),
                    "-D", "2", "--quiet"]
            if self.supports_profile_dir:
                args.extend(["--profile-dir", str(profile)])
            proc = None
            try:
                proc = subprocess.Popen(
                    args, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                    stderr=subprocess.STDOUT, text=True, encoding="utf-8",
                    errors="replace", bufsize=1, cwd=str(session_dir),
                    creationflags=_CREATE_NO_WINDOW)
                if proc.stdout is None:
                    raise GpuSearchError("Không đọc được đầu ra của hashcat")
                for raw in proc.stdout:
                    if stop is not None and stop.is_set() and not stopped:
                        stopped = True
                        proc.terminate()
                    line = raw.strip()
                    start = line.find("{")
                    if start < 0:
                        continue
                    try:
                        payload = json.loads(line[start:])
                    except (TypeError, ValueError):
                        continue
                    if not isinstance(payload, dict) or "progress" not in payload:
                        continue
                    elapsed = time.monotonic() - started
                    reported = _attempts_from_status(payload, elapsed, stage.count)
                    if reported > run_attempts:
                        run_attempts = reported
                    if on_progress is not None:
                        on_progress(min(attempts_total + run_attempts,
                                        options.max_attempts), elapsed)
                    if on_status is not None:
                        on_status(_snapshot_from_status(payload, device_name,
                                                        memory_total))
                code = proc.wait()
            except (OSError, subprocess.SubprocessError) as exc:
                if proc is not None and proc.poll() is None:
                    proc.terminate()
                raise GpuSearchError("Không chạy được hashcat trên GPU") from exc
            finally:
                if proc is not None:
                    if proc.stdout is not None:
                        proc.stdout.close()
                    if proc.poll() is None:
                        proc.terminate()
                        try:
                            proc.wait(timeout=3)
                        except subprocess.TimeoutExpired:
                            proc.kill()
            if stop is not None and stop.is_set():
                stopped = True
            password = _cracked_from_files(outfile, potfile)
            elapsed = time.monotonic() - started
            if password:
                if stage.wordlist is not None:
                    found_at = _candidate_index(stage.wordlist, password)
                    if found_at:
                        run_attempts = found_at
                finish()
                return PasswordSearchResult(
                    password=password,
                    attempts=max(1, attempts_total + run_attempts),
                    elapsed=elapsed, found=True)
            if stopped:
                return PasswordSearchResult(attempts=attempts_total + run_attempts,
                                            elapsed=elapsed, stopped=True)
            if code not in (0, 1):
                raise GpuSearchError("hashcat dừng với mã " + str(code))
            marker.write_text("done", encoding="ascii")
            attempts_total += stage.count

        finish()
        return PasswordSearchResult(
            attempts=min(attempts_total, options.max_attempts),
            elapsed=time.monotonic() - started, exhausted=True)
