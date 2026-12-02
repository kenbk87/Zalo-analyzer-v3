"""Cầu nối tác vụ nền -> giao diện Qt.

JobRunner gọi listener từ một luồng Python (Thread), không phải luồng GUI.
Cập nhật widget trực tiếp từ luồng khác sẽ làm Qt crash ngẫu nhiên, nên mọi
sự kiện được phát qua một Signal: Qt tự xếp hàng vào event loop của luồng
GUI (queued connection) và slot chạy an toàn trên luồng chính.
"""
from __future__ import annotations

from PySide6.QtCore import QObject, Signal


class QtJobListener(QObject):
    """Listener(event, payload) an toàn đa luồng cho JobRunner."""

    event = Signal(str, object)

    def __init__(self, parent: QObject | None = None) -> None:
        super().__init__(parent)

    def __call__(self, event: str, payload: object = None) -> None:
        # emit() an toàn từ luồng worker; slot được gọi ở luồng GUI.
        self.event.emit(str(event), payload)

