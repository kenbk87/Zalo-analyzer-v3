"""Chạy tác vụ nặng trong TIẾN TRÌNH riêng để giao diện không bao giờ bị treo.

Vì sao không dùng thread: phân tích là Python thuần (CPU-bound), các thread nền tranh GIL với luồng
giao diện nên giao diện vẫn đứng/giật. Tiến trình riêng có GIL riêng. Tiến trình nền chỉ gửi về
các thông điệp nhỏ (log, tiến độ, kết quả tóm tắt); dữ liệu lớn đi qua file case DB.

Module này không phụ thuộc Tkinter. Mọi callback hoàn tất được đưa vào `post` (hàng đợi của luồng UI).
"""
from __future__ import annotations

import importlib
import multiprocessing as mp
import queue
import threading
import time
import traceback
from dataclasses import dataclass, field
from typing import Any, Callable

from zalo_analyzer.core.reporter import Reporter


def _child_main(module: str, func: str, params: dict, q) -> None:
    """Điểm vào của tiến trình con."""
    last = [0.0, -1]

    def log(message: str) -> None:
        q.put(("log", message))

    def progress(pct: float) -> None:
        now = time.monotonic()
        if pct >= 100 or (now - last[0] >= 0.05 and int(pct) != last[1]):   # giới hạn tần suất gửi
            last[0], last[1] = now, int(pct)
            q.put(("progress", float(pct)))

    def status(text: str) -> None:
        q.put(("status", str(text)))        # bước đang chạy: giao diện hiện thay cho "Đang xử lý…"

    try:
        fn = getattr(importlib.import_module(module), func)
        q.put(("done", fn(Reporter(log=log, progress=progress, status=status), params)))
    except BaseException:  # noqa: BLE001 - mọi lỗi phải được báo về tiến trình cha
        q.put(("error", traceback.format_exc()))


@dataclass
class Task:
    id: int
    kind: str                      # 'analyze' | 'export' | 'report'
    label: str
    process: Any = None
    cancelled: bool = False
    started: float = field(default_factory=time.monotonic)

    @property
    def pid(self) -> int | None:
        """PID của tiến trình nền: giao diện dùng để đọc CPU/RAM (None khi đã kết thúc)."""
        return getattr(self.process, "pid", None)


class TaskRunner:
    def __init__(self, post: Callable[[Callable[[], None]], None]):
        self._ctx = mp.get_context("spawn")      # spawn: an toàn với Tkinter/threads, chạy được cả khi đóng gói .exe
        self._post = post
        self._lock = threading.Lock()
        self._next = 1
        self.tasks: dict[int, Task] = {}

    def start(self, kind: str, label: str, module: str, func: str, params: dict,
              on_log: Callable[[str], None], on_progress: Callable[[float], None],
              on_finish: Callable[[Task, str, Any], None],
              on_status: Callable[[str], None] | None = None) -> Task:
        """on_log/on_progress/on_status được gọi từ luồng đọc (phải rất nhẹ); on_finish chạy trên luồng UI
        qua `post`: on_finish(task, 'done'|'error'|'cancelled', payload)."""
        q = self._ctx.Queue()
        proc = self._ctx.Process(target=_child_main, args=(module, func, params, q), daemon=True)
        with self._lock:
            task = Task(self._next, kind, label, proc)
            self._next += 1
            self.tasks[task.id] = task
        proc.start()
        threading.Thread(target=self._pump, args=(task, q, on_log, on_progress, on_finish, on_status),
                         daemon=True).start()
        return task

    @staticmethod
    def _abrupt(task: Task) -> tuple[str, "str | None"]:
        """Kết thúc bất thường: tiến trình con chết / đường ống đóng mà không gửi 'done' hay 'error'."""
        if task.cancelled:
            return "cancelled", None
        code = task.process.exitcode
        return "error", ("Tiến trình nền bị dừng đột ngột (mã thoát %s)" % code if code is not None
                         else "Tiến trình nền đã đóng đường ống kết quả mà không báo kết quả")

    def _pump(self, task: Task, q, on_log, on_progress, on_finish, on_status=None) -> None:
        result, payload = "error", "Tiến trình nền kết thúc bất thường"
        try:
            while True:
                try:
                    kind, data = q.get(timeout=0.2)
                except queue.Empty:
                    if task.process.is_alive():
                        continue
                    try:                               # tiến trình đã thoát: lấy nốt thông điệp còn trong ống
                        kind, data = q.get(timeout=0.5)
                    except (queue.Empty, EOFError, OSError):
                        result, payload = self._abrupt(task)
                        break
                except (EOFError, OSError):
                    # Windows: tiến trình con bị kill / hết bộ nhớ làm đường ống đóng -> q.get() ném EOFError.
                    # Trước đây lỗi này chỉ thoát khỏi vòng lặp trong im lặng nên giao diện treo mãi ở 100%.
                    result, payload = self._abrupt(task)
                    break
                if kind == "log":
                    on_log(data)
                elif kind == "progress":
                    on_progress(data)
                elif kind == "status":
                    if on_status is not None:
                        on_status(data)
                elif kind in ("done", "error"):
                    result, payload = kind, data
                    break
        except Exception as exc:  # noqa: BLE001 - luôn phải có sự kiện kết thúc, nếu không giao diện treo
            result, payload = "error", f"Lỗi khi nhận kết quả từ tiến trình nền: {exc!r}"
        finally:
            task.process.join(timeout=5)
            with self._lock:
                self.tasks.pop(task.id, None)
            final = "cancelled" if task.cancelled else result
            try:
                self._post(lambda: on_finish(task, final, payload))
            except Exception:  # noqa: BLE001 - ứng dụng đã đóng
                pass

    def cancel(self, task: Task) -> None:
        task.cancelled = True
        if task.process.is_alive():
            task.process.terminate()

    def cancel_all(self) -> None:
        for t in list(self.tasks.values()):
            self.cancel(t)

    def running(self, kind: str | None = None) -> list[Task]:
        with self._lock:
            return [t for t in self.tasks.values() if kind is None or t.kind == kind]
