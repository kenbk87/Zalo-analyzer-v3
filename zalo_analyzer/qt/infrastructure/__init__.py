"""Infrastructure layer: adapter gọi vào zalo_analyzer.core.

Các module ở đây là cầu nối duy nhất giữa tầng application/presentation với
engine cũ. Nếu cần thay thế core bằng engine khác, chỉ cần đổi các lớp trong
tầng này — application/presentation không bị ảnh hưởng.
"""
