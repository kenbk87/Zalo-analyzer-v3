"""Lớp giao diện PySide6 + QSS cho Zalo Analyzer.

Cấu trúc gói (mỗi tầng chỉ phụ thuộc tầng bên trong):

- domain         thực thể, giao thức (Protocol) — không phụ thuộc Qt
- infrastructure adapter gọi zalo_analyzer.core (engine cũ) + Firebase auth
- application    use case nghiệp vụ, không biết widget
- presentation   widget, trang, dialog, theme, QSS
- context.py     composition root: nối các tầng, không chứa widget
- bootstrap      dựng QApplication + MainWindow và chạy vòng lặp sự kiện

Engine trích xuất / phục hồi cũ vẫn nằm ở zalo_analyzer.core và được dùng
nguyên bản qua tầng infrastructure — UI mới không thay đổi core.
"""
