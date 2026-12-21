"""Bản đồ điều hướng: mục sidebar và tiêu đề của từng trang.

Tách khỏi MainWindow để việc thêm/bớt trang chỉ sửa một chỗ, và test kiểm
tra danh sách mục mà không cần dựng cửa sổ.
"""
from __future__ import annotations

from .components.sidebar import SidebarItem

NAV_ITEMS = [
    SidebarItem("dashboard", "Tổng quan", "dashboard", "Tổng quan"),
    SidebarItem("cases", "Hồ sơ vụ việc", "cases", "Tổng quan"),
    SidebarItem("evidence", "Bằng chứng", "evidence", "Tổng quan"),
    SidebarItem("analyze", "Phân tích ảnh", "analyze", "Thu thập"),
    SidebarItem("desktop", "Zalo Desktop", "desktop", "Thu thập"),
    SidebarItem("data", "Dữ liệu vụ việc", "file", "Phân tích"),
    SidebarItem("recovery", "Phục hồi dữ liệu", "recovery", "Phân tích"),
    SidebarItem("web_storage", "Lưu trữ web", "storage", "Phân tích"),
    SidebarItem("reports", "Báo cáo", "reports", "Hệ thống"),
    SidebarItem("messages", "Tin nhắn", "bell", "Hệ thống"),
    SidebarItem("accounts", "Tài khoản", "user", "Hệ thống"),
    SidebarItem("settings", "Cài đặt", "settings", "Hệ thống"),
]

PAGE_META = {
    "dashboard": ("Tổng quan", "Theo dõi hồ sơ, dữ liệu và hoạt động gần đây."),
    "cases": ("Hồ sơ vụ việc", "Danh sách các hồ sơ đã phân tích và trạng thái."),
    "evidence": ("Bằng chứng", "Sổ đăng ký vật chứng gốc: băm SHA-256 rồi chuyển sang phân tích."),
    "analyze": ("Phân tích ảnh", "Quét SQLite, phục hồi bản ghi và tạo case DB."),
    "desktop": ("Zalo Desktop", "Dò dữ liệu Zalo trong ảnh ổ cứng (kể cả E01) và ảnh RAM, dò khóa UIN, tái dựng "
                                "tiến trình rồi phân tích Zalo PC."),
    "data": ("Dữ liệu vụ việc", "Tra cứu tin nhắn, danh bạ, cuộc gọi."),
    "recovery": ("Phục hồi dữ liệu", "Các bản ghi đã xóa / sửa / thu hồi."),
    "web_storage": ("Lưu trữ web & KV",
                    "Kho LevelDB của Zalo: Local Storage, IndexedDB và KV ứng dụng (token, cấu hình, "
                    "bản ghi đã bị ghi đè)."),
    "reports": ("Báo cáo", "Sinh báo cáo .docx từ metadata vụ việc."),
    "messages": ("Tin nhắn",
                 "Nhắn tin giữa quản trị viên và các tài khoản người dùng."),
    "accounts": ("Tài khoản & phân quyền",
                 "Quản lý tài khoản đăng nhập và vai trò (chỉ quản trị viên)."),
    "settings": ("Cài đặt", "Giao diện, múi giờ và vị trí dữ liệu."),
}


def page_meta(key: str) -> tuple[str, str]:
    """Trả về (tiêu đề, phụ đề) của trang; lùi về tên key nếu chưa khai báo."""
    return PAGE_META.get(key, (key, ""))
