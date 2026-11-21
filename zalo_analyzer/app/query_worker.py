"""Luồng truy vấn riêng cho case DB: giao diện chỉ gửi yêu cầu và nhận kết quả, không bao giờ chờ SQL.

* Một luồng duy nhất sở hữu kết nối SQLite (sqlite3 không chia sẻ kết nối giữa các luồng).
* "Mới nhất thắng": nếu người dùng gõ/đổi trang liên tục, các yêu cầu cũ chưa chạy sẽ bị bỏ qua.
* sqlite3 nhả GIL khi thực thi nên luồng giao diện vẫn mượt trong lúc truy vấn lớn chạy.
"""
from __future__ import annotations

import queue
import threading
from pathlib import Path
from typing import Callable

from zalo_analyzer.core.store.case_store import CaseStore


class QueryWorker:
    def __init__(self) -> None:
        self._jobs: "queue.Queue[tuple[int, Callable[[CaseStore], object]] | None]" = queue.Queue()
        self._results: "queue.Queue[tuple[int, object, str | None]]" = queue.Queue()
        self._path: Path | None = None
        self._lock = threading.Lock()
        self._thread = threading.Thread(target=self._run, daemon=True)
        self._thread.start()

    def set_path(self, path: str | Path | None) -> None:
        with self._lock:
            self._path = Path(path) if path else None

    def submit(self, token: int, fn: Callable[[CaseStore], object]) -> None:
        self._jobs.put((token, fn))

    def poll(self, limit: int = 20) -> list[tuple[int, object, str | None]]:
        out = []
        while len(out) < limit:
            try:
                out.append(self._results.get_nowait())
            except queue.Empty:
                break
        return out

    def close(self) -> None:
        self._jobs.put(None)

    def _run(self) -> None:
        store: CaseStore | None = None
        opened: Path | None = None
        while True:
            item = self._jobs.get()
            if item is None:
                break
            while True:                                   # bỏ qua các yêu cầu cũ đã bị yêu cầu mới thay thế
                try:
                    nxt = self._jobs.get_nowait()
                except queue.Empty:
                    break
                if nxt is None:
                    item = None
                    break
                item = nxt
            if item is None:
                break
            token, fn = item
            try:
                with self._lock:
                    path = self._path
                if path != opened:
                    if store is not None:
                        store.close()
                        store = None
                    store = CaseStore(path) if path else None
                    opened = path
                if store is None:
                    raise RuntimeError("Chưa mở kết quả")
                self._results.put((token, fn(store), None))
            except Exception as exc:  # noqa: BLE001 - lỗi truy vấn hiển thị cho người dùng, không làm chết luồng
                self._results.put((token, None, f"{type(exc).__name__}: {exc}"))
        if store is not None:
            store.close()
