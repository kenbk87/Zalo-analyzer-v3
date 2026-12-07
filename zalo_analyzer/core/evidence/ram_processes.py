"""Tái dựng danh sách tiến trình từ ảnh RAM Windows (quét pool tag "Proc").

Ảnh RAM không có bảng MFT hay con trỏ tới đối tượng nhân: bộ cấp phát pool của Windows ghi kèm tag
4 byte ("Proc") ngay trước mỗi _EPROCESS, nên phải dò tag rồi đọc ngược cấu trúc. Vị trí các trường
trong _EPROCESS đổi theo từng bản Windows (ImageFileName từ 0x2e0 trên Win7 đến 0x5a8 trên Win11),
vì vậy module TỰ HỌC offset thay vì hard-code một bản: chọn vị trí mà nhiều đối tượng nhất cùng thoả
hình dạng dữ liệu (tên tiến trình ASCII, PID nhỏ và duy nhất, thời điểm tạo là FILETIME hợp lý).

Kết quả chỉ là danh sách tiến trình còn dấu vết trong ảnh (kể cả đối tượng đã giải phóng), không phải
"trạng thái hệ thống tại thời điểm thu ảnh" tuyệt đối: đối tượng đã bị ghi đè thì không dựng lại được.
"""
from __future__ import annotations

import contextlib
import os
import re
import time
from collections import Counter
from collections.abc import Callable, Iterator
from dataclasses import dataclass, field
from pathlib import Path
from typing import BinaryIO

POOL_TAG = b"Proc"
TAG_DELTAS = (12, 8, 4)      # x64 thật: header 16 byte, tag ở +4 -> đối tượng ở tag+12;
                             # 8: biến thể header 16 byte/fixture; 4: x86 header 8 byte
WINDOW = 0xA00               # đủ chứa _EPROCESS tới bản Windows mới nhất
MIN_WINDOW = 0x200
CHUNK = 8 * 1024 * 1024
MAX_CANDIDATES = 8000        # chặn bộ nhớ: mỗi ứng viên giữ một cửa sổ 2.5 KB
FIELD_RANGE = (0x100, 0x900)
PID_LIMIT = 0x100000
FILETIME_EPOCH = 116444736000000000         # 100 ns giữa 1601 và 1970
FILETIME_MIN = 125911584000000000           # 1999-01-01

ZALO_PREFIX = "zalo"          # bộ tiến trình Zalo Desktop: Zalo.exe, ZaloHelper.exe, ZaloUpdater.exe…

_NAME_RE = re.compile(rb"[A-Za-z0-9][A-Za-z0-9._\- ]{2,14}")   # ImageFileName tối đa 15 byte
_NAME_CHARS = frozenset(b"abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789._- ")


@dataclass(frozen=True)
class MemoryProcess:
    """Một tiến trình dựng lại từ _EPROCESS trong ảnh RAM."""

    pid: int
    ppid: int
    name: str
    created_ms: int | None
    offset: int                  # vị trí _EPROCESS trong ảnh (byte)


@dataclass
class ProcessScan:
    """Kết quả quét: danh sách tiến trình + offset tự học + ghi chú cho báo cáo."""

    processes: list[MemoryProcess] = field(default_factory=list)
    offsets: dict[str, int] = field(default_factory=dict)
    tags: int = 0
    candidates: int = 0
    truncated: bool = False
    notes: list[str] = field(default_factory=list)

    def zalo_processes(self) -> list[MemoryProcess]:
        """Các tiến trình thuộc bộ Zalo Desktop — cầu nối giữa ảnh RAM và dữ liệu Zalo trên ổ cứng."""
        return [proc for proc in self.processes if is_zalo_process(proc.name)]

    def zalo_summary(self) -> str:
        """Một dòng mô tả tiến trình Zalo (rỗng nếu ảnh RAM không còn tiến trình Zalo)."""
        procs = self.zalo_processes()
        if not procs:
            return ""
        listed = ", ".join(f"{proc.name} (PID {proc.pid})" for proc in procs[:3])
        more = f" và {len(procs) - 3} tiến trình khác" if len(procs) > 3 else ""
        return f"Zalo: {listed}{more}"

    def describe(self) -> str:
        """Một dòng tóm tắt cho giao diện/báo cáo."""
        if not self.processes:
            return "Không dựng lại được tiến trình nào từ ảnh RAM."
        first = self.processes[0]
        label = first.name or "chưa rõ tên"
        zalo = self.zalo_summary()
        tail = zalo if zalo else "không thấy tiến trình Zalo"
        return (f"{len(self.processes)} tiến trình (PID {first.pid}, {label}, …) "
                f"từ {self.tags} pool tag Proc · {tail}")


def is_zalo_process(name: str) -> bool:
    """Tên tiến trình thuộc bộ Zalo Desktop (so khớp không phân biệt hoa thường)."""
    return name.strip().lower().startswith(ZALO_PREFIX)


def filetime_to_ms(value: int) -> int | None:
    """FILETIME (100 ns từ 1601) -> mili giây Unix; None nếu ngoài khoảng hợp lý."""
    if value < FILETIME_MIN or value > _now_filetime():
        return None
    return value // 10_000 - FILETIME_EPOCH // 10_000


def _now_filetime() -> int:
    return int(time.time()) * 10_000_000 + FILETIME_EPOCH


def scan_processes(source: str | Path | BinaryIO, *, stream: BinaryIO | None = None,
                   max_candidates: int = MAX_CANDIDATES,
                   on_progress: Callable[[int, int], None] | None = None,
                   stop: Callable[[], bool] | None = None) -> ProcessScan:
    """Dò `_EPROCESS` trong ảnh RAM (ố cứng thô hoặc luồng đọc có seek).

    `stream` cho phép quét ảnh E01/ảnh đã giải nén mà không cần tạo bản raw trên đĩa.
    """
    scan = ProcessScan()
    with _Source(source, stream) as src:
        if src.size <= MIN_WINDOW:
            scan.notes.append("Ảnh quá nhỏ (< 512 byte): không đủ dữ liệu để dò cấu trúc tiến trình")
            return scan
        windows, truncated, stop_early = _collect(src, max_candidates, on_progress, stop)
        scan.tags, scan.truncated = src.tags, truncated
        if stop_early:
            scan.notes.append("Dừng quét theo yêu cầu: danh sách có thể còn thiếu")
        if not any(windows.values()):
            scan.notes.append("Không thấy pool tag \'Proc\' nào: ảnh có thể không phải RAM Windows, đã bị nén "
                              "hoặc dữ liệu đã bị ghi đè")
            return scan
        best = _best_delta(windows)
        if best is None:
            scan.notes.append(
                f"Đã thấy {scan.tags} pool tag Proc nhưng không học được vị trí trường "
                "UniqueProcessId/ImageFileName: cần ít nhất 3 đối tượng còn nguyên cấu trúc")
            return scan
        delta, pool, bufs, offsets = best
        scan.candidates = len(pool)
        scan.offsets = offsets
        layout = {12: "header x64 16 byte", 8: "header 16 byte", 4: "header x86 8 byte"}.get(delta, "?")
        scan.notes.append(f"Bố cục pool: tag Proc cách _EPROCESS {delta} byte ({layout})")
        scan.processes = _build(pool, offsets, scan)
        if "ImageFileName" not in offsets:
            scan.notes.append("Không học được vị trí ImageFileName (tên bị ghi đè hoặc bản Windows lạ): "
                              "bảng chỉ có PID, PID cha và thời điểm")
        scan.notes.append("Offset tự học từ hình dạng dữ liệu: " + ", ".join(
            f"{name} 0x{value:x}" for name, value in offsets.items()))
        zalo = scan.zalo_processes()
        if zalo:
            scan.notes.append(
                "Tiến trình Zalo còn sống khi chụp RAM: "
                + ", ".join(f"{proc.name} (PID {proc.pid})" for proc in zalo)
                + ". Khóa UIN/khóa phiên của tài khoản đang đăng nhập có thể còn trong vùng nhớ của tiến trình — "
                "bấm 'Dò khóa từ ảnh RAM' rồi đối chiếu với DB Zalo trên ổ cứng.")
        else:
            scan.notes.append(
                "Không thấy tiến trình Zalo nào trong ảnh RAM: nếu DB trên ổ cứng vẫn cần khóa UIN thì ảnh RAM này "
                "khó cung cấp khóa (Zalo đã thoát trước khi chụp) — nên tìm pagefile.sys/hiberfil.sys hoặc ảnh RAM "
                "chụp lúc Zalo đang chạy.")
    return scan



class _Source:
    """Đọc ảnh RAM theo khối: tệp thô hoặc luồng đã giải nén (E01). Không dùng mmap: `mmap.find`
    crash trên một số bản Python/Windows khi ảnh lớn, nên chỉ đọc tuần tự theo khối."""

    def __init__(self, source: str | Path | BinaryIO, stream: BinaryIO | None) -> None:
        self.tags = 0
        self.aligned = 0
        self._buf = b''
        self._buf_start = 0
        self._stack = contextlib.ExitStack()
        if stream is None:
            if not isinstance(source, (str, Path)):
                raise TypeError('source phải là đường dẫn ảnh RAM khi không truyền stream')
            handle = self._stack.enter_context(open(Path(source), "rb"))   # noqa: SIM115 - đóng ở close()
            self._reader: BinaryIO = handle
            self.size = os.fstat(handle.fileno()).st_size
        else:
            self._reader = stream
            self.size = _stream_size(stream)

    def __enter__(self) -> _Source:
        return self

    def __exit__(self, *exc: object) -> None:
        self.close()

    def close(self) -> None:
        self._stack.close()

    def read_at(self, offset: int, length: int) -> bytes:
        if offset < 0 or offset >= self.size:
            return b''
        if not (self._buf_start <= offset and offset + length <= self._buf_start + len(self._buf)):
            self._reader.seek(offset)
            self._buf = self._reader.read(max(length, CHUNK))
            self._buf_start = offset
        start = offset - self._buf_start
        return self._buf[start:start + length]

    def iter_chunks(self) -> Iterator[tuple[int, bytes]]:
        """Đọc tuần tự từng khối kèm phần đuôi 3 byte để không bỏ sót tag nằm vắt qua hai khối."""
        pos = 0
        tail = b''
        while pos < self.size:
            self._reader.seek(pos)
            data = self._reader.read(CHUNK)
            if not data:
                return
            buf = tail + data
            yield pos - len(tail), buf
            tail = buf[-(len(POOL_TAG) - 1):]
            pos += len(data)

def _stream_size(stream: BinaryIO) -> int:
    position = stream.tell()
    stream.seek(0, os.SEEK_END)
    size = stream.tell()
    stream.seek(position)
    return size


def _collect(src: _Source, limit: int, on_progress: Callable[[int, int], None] | None,
             stop: Callable[[], bool] | None) -> tuple[dict[int, list[tuple[int, bytes]]], bool, bool]:
    windows: dict[int, list[tuple[int, bytes]]] = {delta: [] for delta in TAG_DELTAS}
    truncated = False
    for base, buf in src.iter_chunks():
        if stop is not None and stop():
            return windows, truncated, True
        start = 0
        while True:
            start = buf.find(POOL_TAG, start)
            if start < 0:
                break
            src.tags += 1
            tag = base + start
            # Pool header luôn được cấp phát theo bội số 4 byte, còn chuỗi "Proc" trong mã/dữ liệu
            # thì nằm ở mọi vị trí: chỉ giữ ứng viên căn 4 để loại phần lớn dương tính giả.
            if tag % 4 == 0:
                src.aligned += 1
                for delta in TAG_DELTAS:
                    window = src.read_at(tag + delta, WINDOW)
                    if len(window) >= MIN_WINDOW:
                        windows[delta].append((tag + delta, window))
            start += 1
        if on_progress is not None:
            on_progress(min(base + len(buf), src.size), src.size)
        if src.aligned >= max(1, limit):
            truncated = True
            break
    return windows, truncated, False

def _looks_like_name(value: str) -> bool:
    """Tên tiến trình Windows: 3..15 ký tự, ít nhất hai chữ cái, không phải chuỗi số."""
    if not 3 <= len(value) <= 15:
        return False
    return sum(1 for char in value if char.isalpha()) >= 2


def _name_ok(buf: bytes, start: int, end: int) -> bool:
    """Chuỗi tại start..end có thể là ImageFileName: không dính thêm ký tự tên ở cuối.

    Không kiểm tra byte trước start: trường đứng sau một trường khác của _EPROCESS nên byte đó
    có thể là chữ cái (nhất là với ảnh RAM thật), kiểm tra sẽ loại nhầm tên hợp lệ.
    """
    # Trường là mảng 15 byte: tên đúng 15 ký tự không có NUL, byte kế tiếp là trường khác.
    return (end - start) >= 15 or end >= len(buf) or buf[end] not in _NAME_CHARS


def _name_at(buf: bytes, offset: int) -> str:
    """Đọc ImageFileName tại offset (rỗng nếu dữ liệu không giống tên tiến trình)."""
    if offset < 0 or offset >= len(buf) or not _NAME_RE.match(buf, offset):
        return ""
    match = _NAME_RE.match(buf, offset)
    if match is None or not _name_ok(buf, match.start(), match.end()):
        return ""
    value = match.group(0).decode("ascii", "replace").strip()
    return value if _looks_like_name(value) else ""


SAMPLE = 400                 # số cửa sổ đem ra học offset (trải đều toàn ảnh)
MIN_VOTES = 5                # số đối tượng tối thiểu cùng khớp một vị trí trường


def _sample(items: list[tuple[int, bytes]], size: int = SAMPLE) -> list[bytes]:
    """Chọn mẫu trải đều toàn ảnh: tag thật nằm rải rác, lấy 400 cửa sổ đầu dễ toàn dương tính giả."""
    if len(items) <= size:
        return [buf for _base, buf in items]
    step = len(items) / size
    return [items[int(index * step)][1] for index in range(size)]


def _need(sample: list[bytes]) -> int:
    """Số phiếu tối thiểu để coi một vị trí là trường thật (tránh dương tính giả của dữ liệu rác)."""
    return max(3, min(12, len(sample) // 20))


def _learn_name(bufs: list[bytes]) -> int | None:
    """Vị trí ImageFileName: vị trí có nhiều đối tượng nhất cùng chứa một tên tiến trình hợp lệ."""
    hist: Counter[int] = Counter()
    for buf in bufs:
        end = min(len(buf), FIELD_RANGE[1])
        for match in _NAME_RE.finditer(buf, FIELD_RANGE[0], end):
            if match.start() % 4:          # trường của _EPROCESS luôn căn 4 byte
                continue
            if not _name_ok(buf, match.start(), match.end()):
                continue
            value = match.group(0).decode("ascii", "replace").strip()
            if _looks_like_name(value):
                hist[match.start()] += 1
    if not hist:
        return None
    ranked = hist.most_common(2)
    offset, count = ranked[0]
    runner = ranked[1][1] if len(ranked) > 1 else 0
    need = _need(bufs)
    # Vị trí thật phải trội hơn hẳn vị trí thứ hai; nếu chỉ ngang nhau thì đó là chuỗi rác trùng
    # ngẫu nhiên trong vùng không phải _EPROCESS.
    if count < need:
        return None
    return offset if count - runner >= need or count >= runner * 2 else None


def _learn_int(bufs: list[bytes], avoid: list[int]) -> int | None:
    """Vị trí PID: vị trí có nhiều giá trị nhỏ, đa dạng nhất (mỗi tiến trình một PID)."""
    end = min(len(buf) for buf in bufs) - 4
    need = _need(bufs)
    best: tuple[int, int, int] | None = None
    for offset in range(FIELD_RANGE[0], end, 4):
        if any(abs(offset - other) < 4 for other in avoid):
            continue
        values = [_u32(buf, offset) for buf in bufs]
        plausible = [value for value in values if 1 <= value <= PID_LIMIT]
        if len(plausible) < need:
            continue
        score = (len(plausible), len(set(plausible)), -offset)
        if best is None or score > best:
            best = score
    return None if best is None else -best[2]


def _learn_ppid(bufs: list[bytes], pid_offset: int, avoid: list[int]) -> int | None:
    """Vị trí PPID: giá trị phải là PID của một đối tượng khác (hoặc 0), nằm gần PID trong cấu trúc."""
    end = min(len(buf) for buf in bufs) - 4
    need = _need(bufs)
    pids = {_u32(buf, pid_offset) for buf in bufs}
    best: tuple[int, int] | None = None
    chosen = -1
    # Trong _EPROCESS, InheritedFromUniqueProcessId luôn nằm sau UniqueProcessId.
    floor = pid_offset + 4
    for offset in range(max(FIELD_RANGE[0], floor), end, 4):
        if any(abs(offset - other) < 4 for other in avoid):
            continue
        values = [_u32(buf, offset) for buf in bufs]
        hits = sum(1 for value in values if value == 0 or value in pids)
        # PPID có thể trỏ tới tiến trình cha đã thoát nên không nhất thiết có mặt trong mẫu.
        if hits < max(2, need // 2):
            continue
        score = (hits, -abs(offset - pid_offset))
        if best is None or score > best:
            best = score
            chosen = offset
    return None if best is None else chosen


def _learn_time(bufs: list[bytes], avoid: list[int]) -> int | None:
    """Vị trí CreateTime: vị trí có nhiều giá trị FILETIME nằm trong khoảng 1999..nay nhất."""
    end = min(len(buf) for buf in bufs) - 8
    need = _need(bufs)
    limit = _now_filetime()
    best: tuple[int, int] | None = None
    for offset in range(FIELD_RANGE[0], end, 8):
        if any(abs(offset - other) < 8 for other in avoid):
            continue
        good = sum(1 for buf in bufs
                   if FILETIME_MIN <= int.from_bytes(buf[offset:offset + 8], "little") <= limit)
        if good < need:
            continue
        if best is None or good > best[0]:
            best = (good, offset)
    return None if best is None else best[1]


def _u32(buf: bytes, offset: int) -> int:
    return int.from_bytes(buf[offset:offset + 4], "little")


def _learn(bufs: list[bytes]) -> dict[str, int]:
    """Học offset các trường từ một mẫu đối tượng; PID là bắt buộc, các trường khác có thể thiếu."""
    offsets: dict[str, int] = {}
    name = _learn_name(bufs)
    if name is not None:
        offsets["ImageFileName"] = name
    avoid = [name] if name is not None else []
    pid = _learn_int(bufs, avoid)
    if pid is None:
        return {}
    offsets["UniqueProcessId"] = pid
    ppid = _learn_ppid(bufs, pid, [*avoid, pid])
    if ppid is not None:
        offsets["InheritedFromUniqueProcessId"] = ppid
    created = _learn_time(bufs, [*avoid, pid, *([ppid] if ppid is not None else [])])
    if created is not None:
        offsets["CreateTime"] = created
    return offsets


def _coverage(bufs: list[bytes], offsets: dict[str, int]) -> int:
    pid = offsets["UniqueProcessId"]
    name = offsets.get("ImageFileName")
    total = 0
    for buf in bufs:
        if not 0 < _u32(buf, pid) <= PID_LIMIT:
            continue
        if name is not None and not _name_at(buf, name):
            continue
        total += 1
    return total


def _alignment(items: list[tuple[int, bytes]], mask: int) -> int:
    """Tỉ lệ đối tượng có địa chỉ tuyệt đối căn `mask` byte (pool cấp phát theo 16/8 byte)."""
    if not items:
        return 0
    good = sum(1 for base, _buf in items if base % mask == 0)
    return good * 1000 // len(items)


def _pool_for(items: list[tuple[int, bytes]], delta: int) -> list[tuple[int, bytes]]:
    """Lọc đối tượng theo căn địa chỉ của kiến trúc; ảnh chuyển khối (LiME…) thì dùng toàn bộ."""
    mask = 8 if delta == 4 else 16
    aligned = [item for item in items if item[0] % mask == 0]
    return aligned if len(aligned) >= 50 else items


def _best_delta(windows: dict[int, list[tuple[int, bytes]]]
                ) -> tuple[int, list[tuple[int, bytes]], list[bytes], dict[str, int]] | None:
    """Chọn kiến trúc (tag cách đối tượng 12/8/4 byte) khớp dữ liệu hơn."""
    best: tuple[tuple[int, int, int, int, int, int], int,
                 list[tuple[int, bytes]], list[bytes], dict[str, int]] | None = None
    for delta, items in windows.items():
        if len(items) < 3:
            continue
        pool = _pool_for(items, delta)
        sample = _sample(pool)
        if len(sample) < 3:
            continue
        offsets = _learn(sample)
        if "UniqueProcessId" not in offsets:
            continue
        # Ưu tiên kiến trúc học được tên (dấu hiệu chắc chắn nhất), rồi nhiều trường, rồi độ phủ,
        # rồi căn địa chỉ tuyệt đối 16/8 byte (sai delta thì địa chỉ lệch 4/8 byte).
        name = offsets.get("ImageFileName")
        score = (1 if name is not None else 0, len(offsets), _coverage(sample, offsets),
                 _alignment(items, 16), _alignment(items, 8), -delta)
        if best is None or score > best[0]:
            best = (score, delta, pool, sample, offsets)
    return None if best is None else (best[1], best[2], best[3], best[4])


def _build(items: list[tuple[int, bytes]], offsets: dict[str, int], scan: ProcessScan) -> list[MemoryProcess]:
    name_offset = offsets.get("ImageFileName")
    pid_offset = offsets["UniqueProcessId"]
    ppid_offset = offsets.get("InheritedFromUniqueProcessId")
    time_offset = offsets.get("CreateTime")
    seen: dict[int, MemoryProcess] = {}
    duplicates = 0
    for base, buf in items:
        pid = _u32(buf, pid_offset)
        if pid > PID_LIMIT:
            continue
        name = _name_at(buf, name_offset) if name_offset is not None else ""
        if not name and pid == 0:
            continue
        ppid = _u32(buf, ppid_offset) if ppid_offset is not None and ppid_offset + 4 <= len(buf) else -1
        created = None
        if time_offset is not None and time_offset + 8 <= len(buf):
            created = filetime_to_ms(int.from_bytes(buf[time_offset:time_offset + 8], "little"))
        proc = MemoryProcess(pid=pid, ppid=ppid, name=name, created_ms=created, offset=base)
        old = seen.get(pid)
        if old is None:
            seen[pid] = proc
            continue
        duplicates += 1
        if _score(proc) > _score(old):
            seen[pid] = proc
    if duplicates:
        scan.notes.append(f"Bỏ qua {duplicates} bản ghi trùng PID (đối tượng cũ còn trong pool tự do)")
    return sorted(seen.values(), key=lambda proc: proc.pid)


def _score(proc: MemoryProcess) -> int:
    return ((2 if proc.created_ms is not None else 0) + (1 if proc.ppid >= 0 else 0)
            + (1 if proc.name else 0))
