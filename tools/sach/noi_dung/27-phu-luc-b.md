# Phụ lục B — Checklist quy trình

Danh sách này dùng cho một vụ việc thật, theo đúng thứ tự thực hiện. Cột phải ghi cái gì cần kiểm tra trước khi đi tiếp — bỏ qua một bước ở giữa thường phải làm lại từ đầu.

## B.1 Trước khi mở bằng chứng

| # | Việc | Kiểm tra |
|---|---|---|
| 1 | Ghi nguồn gốc vật chứng (ai giao, khi nào, niêm phong) | Có trong hồ sơ giấy |
| 2 | Băm SHA-256 bản gốc **trước** khi làm bất cứ điều gì | Lưu giá trị băm ra ngoài phần mềm |
| 3 | Chỉ làm việc trên bản sao; bản gốc cất riêng, chỉ đọc | Đường dẫn bản gốc không nằm trong thư mục làm việc |
| 4 | Ghi lại phiên bản phần mềm và hệ điều hành | Số phiên bản trong màn hình Giới thiệu |
^ Bốn bước trước khi phần mềm được phép đọc dữ liệu

> Bước 2 quan trọng hơn cả: nếu băm sau khi phân tích, không ai chứng minh được ảnh chưa bị đổi trong lúc phân tích. Phần mềm có sẵn chức năng băm, nhưng giá trị băm phải được ghi lại **bên ngoài** hồ sơ, ở nơi không sửa được.

## B.2 Nhận dạng nguồn

| # | Việc | Kiểm tra |
|---|---|---|
| 5 | Chọn đúng loại nguồn (tar/zip, Android Backup, iTunes, ảnh ổ, thư mục) | Thông báo nhận dạng khớp với thực tế |
| 6 | Nếu là ảnh sao lưu mã hóa: xác định có cần mật khẩu | `password_required()` trả về `True` |
| 7 | Nếu là Zalo PC: xác định có khóa SQLCipher, không phải mật khẩu | Có UIN hoặc dò được khóa |
| 8 | Kiểm tra dung lượng trống của ổ làm việc | Lớn hơn dung lượng dữ liệu cần trích xuất |
^ Bốn bước nhận dạng và chuẩn bị

## B.3 Phân tích

| # | Việc | Kiểm tra |
|---|---|---|
| 9 | Chạy trích xuất chọn lọc (mặc định), **không** trích xuất toàn bộ trừ khi cần | Số tệp chọn được nhỏ hơn nhiều tổng số mục |
| 10 | Bật phục hồi nếu cần kết luận về dữ liệu đã xóa | Bản kê phục hồi có số liệu theo nguồn |
| 11 | Theo dõi nhật ký: có dòng "Bỏ qua" bất thường không | Không có hội thoại nào bị bỏ qua mà không rõ lý do |
| 12 | Kiểm tra số hội thoại/liên hệ/tin nhắn có hợp lý với thiết bị | So sánh với giao diện Zalo trên máy thật |
^ Bốn bước trong lúc phân tích

## B.4 Sau khi phân tích

| # | Việc | Kiểm tra |
|---|---|---|
| 13 | Đối chiếu SHA-256 của ảnh với giá trị đã ghi ở bước 2 | Khớp tuyệt đối |
| 14 | Kiểm tra tính toàn vẹn của hồ sơ | Chức năng kiểm tra báo hợp lệ |
| 15 | Xem bản kê phục hồi: bao nhiêu `deleted`, bao nhiêu `modified`, từ nguồn nào | Mỗi con số trích dẫn được về nguồn |
| 16 | Xuất dữ liệu kèm cột `status`/`origin`/`note` | Bản xuất có đủ ba cột |
| 17 | Đóng hồ sơ (khóa sửa) khi đã hoàn tất | Nhật ký ghi lại thao tác đóng |
^ Năm bước hoàn tất và bàn giao

> Đừng bao giờ trả lời "có bao nhiêu tin nhắn bị xóa" chỉ bằng một con số. Câu trả lời đúng luôn kèm theo: bao nhiêu bản ghi ở mỗi trạng thái, đến từ nguồn nào, và phần nào **không** phục hồi được vì dữ liệu đã bị ghi đè.

## B.5 Những điều tuyệt đối không làm

- Không mở CSDL vật chứng bằng phần mềm có thể ghi (trình duyệt SQLite, công cụ quản lý DB).
- Không chạy câu SQL đọc được từ vật chứng.
- Không ghi khóa SQLCipher, UIN hay mật khẩu vào nhật ký, ảnh chụp màn hình, hoặc case DB.
- Không sửa tệp kết quả bằng tay; nếu cần sửa, phân tích lại.
- Không kết luận "không có dữ liệu" khi công cụ báo bỏ qua — phải đọc lý do bỏ qua.