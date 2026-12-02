"""Lớp giao diện PySide6 + QSS cho Zalo Analyzer.

Kiến trúc 4 tầng:
- domain         : thực thể, giao thức (Protocol) — không phụ thuộc Qt
- infrastructure : adapter gọi vào zalo_analyzer.core (engine cũ)
- application    : use case nghiệp vụ
- presentation   : widget, trang, dialog, theme, QSS

Engine trích xuất / phục hồi cũ vẫn nằm ở zalo_analyzer.core và được dùng nguyên
bản qua tầng infrastructure — UI mới không thay đổi core.
"""
