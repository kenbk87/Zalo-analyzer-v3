Đặt theme Forest (rdbende) vào đây HOẶC ở thư mục gốc của project (cạnh main.py), một trong hai:

  themes/forest-dark.tcl     themes/forest-light.tcl     (hoặc để .tcl ở thư mục gốc)
  forest-dark/*.png          forest-light/*.png          (thư mục ảnh: cạnh file .tcl HOẶC ở thư mục gốc)

Ứng dụng tự dò các vị trí sau (theo thứ tự): thư mục chọn trong Trợ giúp > Chọn thư mục theme, biến môi trường
ZALO_ANALYZER_THEME_DIR, themes/, thư mục gốc project, thư mục đang chạy, thư mục chứa main.py, gói PyInstaller.
.tcl và thư mục ảnh có thể ở hai nơi khác nhau: ứng dụng tự vá đường dẫn ảnh.

Nếu không nạp được, ứng dụng dùng giao diện TÍCH HỢP (không cần file nào) và ghi lý do cụ thể tại
Trợ giúp > Chẩn đoán giao diện (theme) và tab Nhật ký.

Khi đóng gói .exe bằng PyInstaller, thêm: --add-data "themes;themes" --add-data "forest-dark;forest-dark"
--add-data "forest-light;forest-light" (Windows dùng dấu ';', Linux/macOS dùng ':').
