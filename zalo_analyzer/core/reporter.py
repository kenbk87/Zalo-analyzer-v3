"""Kênh báo tiến độ/log trung lập với giao diện (core không import Qt)."""
from __future__ import annotations

from collections.abc import Callable, Iterator
from contextlib import contextmanager
from dataclasses import dataclass


@dataclass
class Reporter:
    """Ba kênh: log (dòng nhật ký), progress (0..100 của tác vụ), status (đang làm gì).

    Vì sao có thêm stage: một vụ phân tích gồm nhiều bước (trích xuất, đọc tin nhắn, sắp xếp, lập chỉ
    mục) và mỗi bước tự báo 0..100. Nếu báo thẳng thì thanh tiến độ chạm 100 % ngay từ bước đầu rồi quay
    về 0 ở bước sau - đúng hiện tượng 100 % mà máy vẫn chạy. stage(label, lo, hi) chia thanh tiến độ
    thành các đoạn: bên trong đoạn, mọi số 0..100 được ánh xạ vào [lo, hi] của đoạn đó. Các stage lồng
    nhau được nhân dồn nên vẫn đúng thứ tự.
    """

    log: Callable[[str], None] = lambda msg: None
    progress: Callable[[float], None] = lambda pct: None
    status: Callable[[str], None] = lambda text: None
    _span: tuple[float, float] = (0.0, 100.0)
    _last: float = -1.0                 # mốc cao nhất đã báo: thanh tiến độ không bao giờ đi lùi

    def emit(self, pct: float) -> None:
        """Báo tiến độ 0..100 của bước hiện tại, đã ánh xạ vào đoạn [lo, hi] đang mở."""
        lo, hi = self._span
        try:
            value = float(pct)
        except (TypeError, ValueError):
            return
        value = max(0.0, min(100.0, value))
        mapped = lo + (hi - lo) * value / 100.0
        if mapped < self._last:          # bước sau báo thấp hơn bước trước: giữ nguyên, không giật lùi
            return
        self._last = mapped
        self.progress(round(mapped, 2))

    @contextmanager
    def stage(self, label: str, lo: float = 0.0, hi: float = 100.0) -> Iterator[Reporter]:
        """Mở một bước có tên: tiến độ phía trong được ánh xạ vào đoạn [lo, hi] của stage cha."""
        prev = self._span
        base_lo, base_hi = prev
        self._span = (base_lo + (base_hi - base_lo) * lo / 100.0,
                      base_lo + (base_hi - base_lo) * hi / 100.0)
        if label:
            self.status(label)
        try:
            yield self
        finally:
            self._span = prev


NULL_REPORTER = Reporter()
