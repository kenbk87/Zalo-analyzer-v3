'''Đo CPU/RAM của một tiến trình, chỉ dùng thư viện chuẩn (không cần psutil).

Vì sao cần: mỗi tác vụ phân tích/xuất chạy trong một tiến trình riêng (core/tasks.py). Giao diện hỏi mỗi
giây để hiện 'thời gian đã chạy, % CPU, RAM' của từng tiến trình, nhờ đó biết tác vụ còn sống hay đang
ngốn hết máy. Máy đích không có psutil nên ở đây tự đọc số đo của hệ điều hành.

Windows: kernel32!GetProcessTimes (thời gian CPU) + psapi!GetProcessMemoryInfo (working set) +
CreateToolhelp32Snapshot (số luồng đang chạy của tiến trình).
Linux: /proc/<pid>/stat, /proc/<pid>/statm và /proc/<pid>/status. Hệ khác: trả None (chỉ ẩn số đo).
'''
from __future__ import annotations

import os
import sys
import time
from pathlib import Path

if sys.platform == 'win32':
    import ctypes
    from ctypes import wintypes

    _QUERY_LIMITED = 0x1000          # PROCESS_QUERY_LIMITED_INFORMATION
    _QUERY_FULL = 0x0400             # PROCESS_QUERY_INFORMATION (Windows cũ không hiểu quyền hạn hẹp)

    class _FileTime(ctypes.Structure):
        _fields_ = [('low', wintypes.DWORD), ('high', wintypes.DWORD)]

    class _MemoryCounters(ctypes.Structure):
        '''PROCESS_MEMORY_COUNTERS - đúng thứ tự và kích thước trường của Windows.'''

        _fields_ = [('cb', wintypes.DWORD), ('PageFaultCount', wintypes.DWORD),
                    ('PeakWorkingSetSize', ctypes.c_size_t), ('WorkingSetSize', ctypes.c_size_t),
                    ('QuotaPeakPagedPoolUsage', ctypes.c_size_t), ('QuotaPagedPoolUsage', ctypes.c_size_t),
                    ('QuotaPeakNonPagedPoolUsage', ctypes.c_size_t), ('QuotaNonPagedPoolUsage', ctypes.c_size_t),
                    ('PagefileUsage', ctypes.c_size_t), ('PeakPagefileUsage', ctypes.c_size_t)]

    class _ThreadEntry(ctypes.Structure):
        '''THREADENTRY32 - một dòng của ảnh chụp danh sách luồng toàn hệ thống.'''

        _fields_ = [('dwSize', wintypes.DWORD), ('cntUsage', wintypes.DWORD), ('th32ThreadID', wintypes.DWORD),
                    ('th32OwnerProcessID', wintypes.DWORD), ('tpBasePri', wintypes.LONG),
                    ('tpDeltaPri', wintypes.LONG), ('dwFlags', wintypes.DWORD)]

    _SNAPTHREAD = 0x00000004                     # TH32CS_SNAPTHREAD
    _k32 = ctypes.WinDLL('kernel32', use_last_error=True)
    _psapi = ctypes.WinDLL('psapi', use_last_error=True)
    _k32.OpenProcess.restype = wintypes.HANDLE
    _k32.OpenProcess.argtypes = (wintypes.DWORD, wintypes.BOOL, wintypes.DWORD)
    _k32.GetProcessTimes.argtypes = (wintypes.HANDLE, ctypes.POINTER(_FileTime), ctypes.POINTER(_FileTime),
                                     ctypes.POINTER(_FileTime), ctypes.POINTER(_FileTime))
    _k32.CloseHandle.argtypes = (wintypes.HANDLE,)
    _k32.CreateToolhelp32Snapshot.restype = wintypes.HANDLE
    _k32.CreateToolhelp32Snapshot.argtypes = (wintypes.DWORD, wintypes.DWORD)
    _k32.Thread32First.argtypes = (wintypes.HANDLE, ctypes.POINTER(_ThreadEntry))
    _k32.Thread32Next.argtypes = (wintypes.HANDLE, ctypes.POINTER(_ThreadEntry))
    _psapi.GetProcessMemoryInfo.argtypes = (wintypes.HANDLE, ctypes.POINTER(_MemoryCounters), wintypes.DWORD)

    def _seconds(ft) -> float:
        return ((ft.high << 32) | ft.low) / 1e7                  # FILETIME: đơn vị 100 ns

    def _thread_count(pid: int) -> int | None:
        '''Số luồng đang chạy của tiến trình (chụp danh sách luồng rồi đếm theo PID).'''
        snap = _k32.CreateToolhelp32Snapshot(_SNAPTHREAD, 0)
        if not snap or int(snap) == 0xFFFFFFFFFFFFFFFF:         # INVALID_HANDLE_VALUE
            return None
        try:
            entry = _ThreadEntry()
            entry.dwSize = ctypes.sizeof(entry)
            count, more = 0, _k32.Thread32First(snap, ctypes.byref(entry))
            while more:
                if entry.th32OwnerProcessID == pid:
                    count += 1
                more = _k32.Thread32Next(snap, ctypes.byref(entry))
            return count
        finally:
            _k32.CloseHandle(snap)

    def _sample_windows(pid: int) -> tuple[float, float, int | None] | None:
        handle = _k32.OpenProcess(_QUERY_LIMITED, False, pid) or _k32.OpenProcess(_QUERY_FULL, False, pid)
        if not handle:                                          # tiến trình đã thoát hoặc không đủ quyền
            return None
        try:
            counters = _MemoryCounters()
            counters.cb = ctypes.sizeof(counters)
            if not _psapi.GetProcessMemoryInfo(handle, ctypes.byref(counters), counters.cb):
                return None
            created, exited, kernel, user = _FileTime(), _FileTime(), _FileTime(), _FileTime()
            if not _k32.GetProcessTimes(handle, ctypes.byref(created), ctypes.byref(exited),
                                        ctypes.byref(kernel), ctypes.byref(user)):
                return None
            return _seconds(kernel) + _seconds(user), float(counters.WorkingSetSize), _thread_count(pid)
        finally:
            _k32.CloseHandle(handle)

else:
    _CLK_TCK = getattr(os, 'sysconf', lambda _n: 100)('SC_CLK_TCK') or 100
    _PAGE_SIZE = getattr(os, 'sysconf', lambda _n: 4096)('SC_PAGE_SIZE') or 4096

    def _thread_count(pid: int) -> int | None:
        '''Số luồng đang chạy của tiến trình: dòng 'Threads:' trong /proc/<pid>/status.'''
        try:
            for line in Path(f'/proc/{pid}/status').read_text().splitlines():
                if line.startswith('Threads:'):
                    return int(line.split()[1])
        except (OSError, IndexError, ValueError):
            return None
        return None

    def _sample_procfs(pid: int) -> tuple[float, float, int | None] | None:
        try:
            stat = Path(f'/proc/{pid}/stat').read_text()
            pages = int(Path(f'/proc/{pid}/statm').read_text().split()[1])
        except (OSError, IndexError, ValueError):
            return None
        tail = stat[stat.rindex(')') + 2:].split()      # tên tiến trình có thể chứa dấu cách/ngoặc
        ticks = int(tail[11]) + int(tail[12])           # utime + stime
        return ticks / _CLK_TCK, pages * _PAGE_SIZE, _thread_count(pid)


def sample(pid: int) -> tuple[float, float, int | None] | None:
    '''(tổng giây CPU đã dùng, RAM đang chiếm tính bằng byte, số luồng) hoặc None nếu không đọc được.'''
    try:
        if sys.platform == 'win32':
            return _sample_windows(int(pid))
        if sys.platform.startswith('linux'):
            return _sample_procfs(int(pid))
    except Exception:                     # số đo chỉ để hiển thị: lỗi lạ thì coi như không đọc được
        return None
    return None


# Số nhân logic của máy: 100 % nghĩa là dùng HẾT toàn bộ CPU của máy (giống Task Manager), nên một
# tiến trình chạy một nhân trên máy 8 nhân chỉ hiện ~12,5 % và chỉ số không bao giờ vượt 100 %.
LOGICAL_CPUS = max(1, os.cpu_count() or 1)


class UsageMeter:
    '''Đổi số đo luỹ kế thành % CPU trong khoảng giữa hai lần đọc (100 % = toàn bộ máy).'''

    def __init__(self, cpus: int | None = None) -> None:
        self.cpus = max(1, int(cpus or LOGICAL_CPUS))
        self._last: dict[int, tuple[float, float]] = {}    # pid -> (lúc đọc, giây CPU)

    def read(self, pid: int | None) -> dict | None:
        '''{cpu_pct, rss_mb, threads} hoặc None khi tiến trình đã thoát.'''
        if not pid:
            return None
        raw = sample(int(pid))
        now = time.monotonic()
        if raw is None:
            self._last.pop(int(pid), None)
            return None
        if len(self._last) > 32:                          # tiến trình cũ không còn được hỏi: bỏ lịch sử
            self._last.clear()
        prev = self._last.get(int(pid))
        self._last[int(pid)] = (now, raw[0])
        pct = 0.0
        if prev is not None and now - prev[0] > 0.05:
            # giây CPU / giây thực tế = số nhân đang bận; chia cho số nhân của máy -> % toàn máy
            busy = (raw[0] - prev[1]) / (now - prev[0])
            pct = min(100.0, max(0.0, busy * 100.0 / self.cpus))
        return {'cpu_pct': pct, 'rss_mb': raw[1] / (1024 * 1024), 'threads': raw[2]}


def hhmmss(seconds: float) -> str:
    '''00:42 hoặc 1:02:03 - thời gian đã chạy.'''
    total = int(max(0.0, seconds))
    hours, rest = divmod(total, 3600)
    minutes, secs = divmod(rest, 60)
    return f'{hours}:{minutes:02d}:{secs:02d}' if hours else f'{minutes:02d}:{secs:02d}'