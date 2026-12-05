"""Tăng tốc dò mật khẩu bằng GPU qua hashcat (tùy chọn) và đọc thông số thiết bị.

Module này không gửi dữ liệu ra ngoài. Bản phát hành có kèm hashcat trong tools/hashcat;
ứng dụng ưu tiên bản kèm sẵn, sau đó mới đến hashcat người dùng chọn, HASHCAT_PATH hoặc
PATH. Nếu không có hashcat/GPU, lớp gọi quay lại dò bằng CPU như trước.

Ứng viên được ghi vào thư mục tạm, hashcat đọc từ đó và trả mật khẩu qua outfile tạm.
Thư mục tạm (kể cả potfile) bị xóa trong finally; mật khẩu không được ghi log.
"""
from __future__ import annotations

import json
import os
import re
import secrets
import shutil
import subprocess
import sys
import tempfile
import time
from dataclasses import dataclass
from pathlib import Path
from threading import Event
from typing import Callable

from .password_search import PasswordSearchOptions, PasswordSearchResult, iter_candidates

__all__ = [
    "GpuDevice", "GpuEnvironment", "GpuSnapshot", "GpuSearchError",
    "HashcatSearcher", "detect_gpu_environment", "find_hashcat",
    "is_bundled_hashcat", "read_nvidia_metrics",
]

_CREATE_NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)
# Dưới ngưỡng này, thời gian khởi động hashcat lớn hơn lợi ích GPU.
MIN_GPU_CANDIDATES = 10_000
_ENV_CACHE: dict[tuple[str, float], "GpuEnvironment"] = {}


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
        if proc.returncode != 0:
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


class HashcatSearcher:
    """Dò một hash Android/iOS bằng hashcat trên GPU với danh sách ứng viên có sẵn."""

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
               ) -> PasswordSearchResult | None:
        """Trả kết quả, hoặc None khi danh sách quá nhỏ để GPU có lợi.

        `None` không phải lỗi: lớp gọi sẽ tiếp tục dò bằng CPU. Lỗi hashcat
        thật sự được báo bằng GpuSearchError để lớp gọi quyết định fallback.
        """
        if stop is not None and stop.is_set():
            return PasswordSearchResult(stopped=True)
        if on_status is not None:
            on_status(GpuSnapshot(backend="GPU", device=device_name or "GPU",
                                  memory_total=memory_total or None,
                                  note="Đang khởi tạo GPU…", active=True))
        started = time.monotonic()
        with tempfile.TemporaryDirectory(prefix="zalo_gpu_") as tmp:
            root = Path(tmp)
            hash_file = root / "target.txt"
            words_file = root / "candidates.txt"
            potfile = root / "hashcat.potfile"
            outfile = root / "recovered.txt"
            profile = root / "profile"
            profile.mkdir(exist_ok=True)
            hash_file.write_text(self.hash_line + "\n", encoding="ascii")
            count = 0
            try:
                with open(words_file, "w", encoding="utf-8", newline="\n") as fh:
                    for candidate in iter_candidates(options):
                        if stop is not None and stop.is_set():
                            break
                        if count >= options.max_attempts:
                            break
                        fh.write(candidate + "\n")
                        count += 1
            except OSError as exc:
                raise GpuSearchError("Không tạo được danh sách ứng viên tạm") from exc
            if count == 0:
                return PasswordSearchResult(exhausted=True,
                                            elapsed=time.monotonic() - started)
            if count < min_candidates:
                return None
            if stop is not None and stop.is_set():
                return PasswordSearchResult(stopped=True,
                                            elapsed=time.monotonic() - started)
            args = [
                self.hashcat, "-m", str(self.mode), "-a", "0",
                str(hash_file), str(words_file),
                "--status", "--status-json", "--status-timer", "1",
                "--potfile-path", str(potfile),
                "--outfile", str(outfile), "--outfile-format", "2",
                "--restore-disable", "--session",
                "zalo-" + secrets.token_hex(4),
                "-D", "2", "--quiet",
            ]
            if self.supports_profile_dir:
                args.extend(["--profile-dir", str(profile)])
            attempts = 0
            stopped = False
            proc = None
            try:
                proc = subprocess.Popen(
                    args, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                    stderr=subprocess.STDOUT, text=True, encoding="utf-8",
                    errors="replace", bufsize=1, cwd=str(root),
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
                    attempts = max(attempts,
                                   _attempts_from_status(payload, elapsed, count))
                    if on_progress is not None:
                        on_progress(attempts, elapsed)
                    if on_status is not None:
                        on_status(_snapshot_from_status(payload, device_name, memory_total))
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
                # Vị trí trong danh sách chính xác hơn ước tính từ tốc độ.
                index = _candidate_index(words_file, password)
                if index:
                    attempts = index
                return PasswordSearchResult(password=password, attempts=max(attempts, 1),
                                            elapsed=elapsed, found=True)
            if stopped:
                return PasswordSearchResult(attempts=attempts, elapsed=elapsed,
                                            stopped=True)
            if code not in (0, 1):
                raise GpuSearchError("hashcat dừng với mã " + str(code))
            return PasswordSearchResult(attempts=max(attempts, count), elapsed=elapsed,
                                        exhausted=True)
