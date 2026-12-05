"""Entry point giao diện PySide6 (Zalo Analyzer v3).

`python main_qt.py`   → chạy kèm console nếu được gọi từ terminal.
`pythonw main_qt.pyw` → không kèm cửa sổ console, phù hợp để ghim/launcher.

Engine nằm trong zalo_analyzer/core, giao diện trong zalo_analyzer/qt.
"""
from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from zalo_analyzer.qt.bootstrap import run  # noqa: E402


def _process_name(pid: int) -> str:
    """Tên tệp .exe của một tiến trình Windows (rỗng nếu không đọc được)."""
    import ctypes
    from ctypes import wintypes

    kernel32 = ctypes.windll.kernel32
    kernel32.OpenProcess.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
    kernel32.OpenProcess.restype = wintypes.HANDLE
    kernel32.QueryFullProcessImageNameW.argtypes = [
        wintypes.HANDLE, wintypes.DWORD, wintypes.LPWSTR,
        ctypes.POINTER(wintypes.DWORD)]
    kernel32.QueryFullProcessImageNameW.restype = wintypes.BOOL
    kernel32.CloseHandle.argtypes = [wintypes.HANDLE]
    handle = kernel32.OpenProcess(0x1000, False, pid)  # QUERY_LIMITED_INFORMATION
    if not handle:
        return ""
    try:
        size = wintypes.DWORD(1024)
        buffer = ctypes.create_unicode_buffer(size.value)
        if not kernel32.QueryFullProcessImageNameW(handle, 0, buffer, ctypes.byref(size)):
            return ""
        return Path(buffer.value).name.lower()
    finally:
        kernel32.CloseHandle(handle)


def _hide_own_console() -> None:
    """Ẩn console chỉ khi nó không thuộc về một terminal của người dùng.

    Khi chạy từ PowerShell/CMD, console có thêm tiến trình shell nên không bị
    ẩn. Khi chạy trực tiếp bằng python.exe (double-click hoặc Start-Process),
    console chỉ có Python/Python launcher — ẩn đi để không còn cửa sổ đen phía sau.
    """
    if sys.platform != "win32":
        return
    try:
        import ctypes
        from ctypes import wintypes

        kernel32 = ctypes.windll.kernel32
        hwnd = kernel32.GetConsoleWindow()
        if not hwnd:
            return
        pids = (wintypes.DWORD * 16)()
        count = kernel32.GetConsoleProcessList(pids, 16)
        if count < 1 or count > len(pids):
            return
        # Chỉ ẩn khi mọi tiến trình trong console đều là Python (kể cả launcher
        # python.exe của virtualenv). Có shell/terminal thì giữ nguyên.
        for pid in pids[:min(count, 16)]:
            name = _process_name(int(pid))
            if not name or not (name.startswith("python") or name == "py.exe"):
                return
        ctypes.windll.user32.ShowWindow(hwnd, 0)  # SW_HIDE
    except Exception:  # noqa: BLE001 - thiếu console/API không chặn giao diện
        pass


def main() -> int:
    _hide_own_console()
    return run(sys.argv)


if __name__ == "__main__":
    raise SystemExit(main())
