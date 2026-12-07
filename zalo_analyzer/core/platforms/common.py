"""Điều phối đọc song song nhiều DB hội thoại, tự giảm luồng khi máy ít RAM."""
from __future__ import annotations

import os
import threading
from concurrent.futures import ThreadPoolExecutor, as_completed
from pathlib import Path

from zalo_analyzer.core.models import Message
from zalo_analyzer.core.platforms.tables import read_chatcontent_db
from zalo_analyzer.core.recovery.coverage import RecoveryCoverage
from zalo_analyzer.core.reporter import Reporter

MAX_WORKERS = 2          # mỗi luồng giữ trọn một DB hội thoại + Message của nó: càng nhiều luồng đỉnh RAM càng cao
RAM_FOR_ONE_WORKER_MB = 2048   # trống dưới ngưỡng này thì chỉ đọc 1 DB tại một thời điểm


def available_ram_mb() -> int | None:
    """RAM còn trống (MB); None nếu không xác định được."""
    try:
        if os.name == "nt":
            import ctypes

            class _MemStatus(ctypes.Structure):
                _fields_ = [("dwLength", ctypes.c_ulong), ("dwMemoryLoad", ctypes.c_ulong),
                            ("ullTotalPhys", ctypes.c_ulonglong), ("ullAvailPhys", ctypes.c_ulonglong),
                            ("ullTotalPageFile", ctypes.c_ulonglong), ("ullAvailPageFile", ctypes.c_ulonglong),
                            ("ullTotalVirtual", ctypes.c_ulonglong), ("ullAvailVirtual", ctypes.c_ulonglong),
                            ("ullAvailExtendedVirtual", ctypes.c_ulonglong)]

            status = _MemStatus()
            status.dwLength = ctypes.sizeof(_MemStatus)
            if not ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(status)):
                return None
            return int(status.ullAvailPhys // (1024 * 1024))
        with open("/proc/meminfo", encoding="ascii", errors="ignore") as fd:
            for line in fd:
                if line.startswith("MemAvailable:"):
                    return int(line.split()[1]) // 1024
    except Exception:  # noqa: BLE001 - chỉ là tối ưu, không được làm hỏng phân tích
        return None
    return None


def worker_count(n_jobs: int) -> int:
    """Số luồng đọc DB: tự giảm khi máy ít RAM để không có nhiều DB lớn cùng chiếm bộ nhớ."""
    avail = available_ram_mb()
    limit = 1 if (avail is not None and avail < RAM_FOR_ONE_WORKER_MB) else MAX_WORKERS
    return max(1, min(limit, os.cpu_count() or 2, n_jobs))


def read_conversation_dbs(jobs: list[tuple[int | None, Path]], root: Path, reporter: Reporter,
                          recover: bool = False, sink=None,
                          coverage: RecoveryCoverage | None = None
                         ) -> tuple[list[Message], int, int]:
    """Đọc song song nhiều DB hội thoại (I/O là chính nên thread phát huy hiệu quả).

    Trả về (tin nhắn, số hội thoại có dữ liệu, số tin đã đọc). Số tin tách riêng vì khi có
    sink danh sách tin nhắn không được giữ lại, mà người gọi vẫn cần biết có tin hay không.
    Kết quả giữ nguyên thứ tự `jobs` để đầu ra ổn định giữa các lần chạy.
    sink(messages): nếu có, mỗi hội thoại được đưa đi ngay (ghi xuống case DB) thay vì giữ trong RAM.
    """
    if not jobs:
        return [], 0, 0
    results: list[list[Message] | None] = [None] * len(jobs)
    has_data = [False] * len(jobs)
    counts = [0] * len(jobs)
    lock, done = threading.Lock(), 0
    workers = worker_count(len(jobs))

    def work(i: int) -> int:
        owner, path = jobs[i]
        msgs = read_chatcontent_db(path, owner, root, reporter, recover, coverage=coverage)
        if msgs is None:
            return i
        has_data[i] = True
        counts[i] = len(msgs)
        if sink is None:
            results[i] = msgs
        else:
            sink(msgs)          # ghi ngay, không giữ lại -> đỉnh RAM chỉ còn một hội thoại
        return i

    with ThreadPoolExecutor(max_workers=workers) as ex:
        for fut in as_completed([ex.submit(work, i) for i in range(len(jobs))]):
            fut.result()
            with lock:
                done += 1
                reporter.emit(round(done / len(jobs) * 100, 2))
                if done == 1 or done % 25 == 0 or done == len(jobs):
                    reporter.status(f"Đọc hội thoại: {done:,}/{len(jobs):,}")

    messages: list[Message] = []
    for r in results:
        if r is not None:
            messages.extend(r)
    return messages, sum(has_data), sum(counts)
