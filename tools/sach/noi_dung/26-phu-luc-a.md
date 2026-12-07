# Phụ lục A — Thuật ngữ

| Thuật ngữ | Nghĩa |
|---|---|
| Ảnh (image) | Bản sao bit-đối-bit của một thiết bị hoặc thư mục, dùng làm vật chứng |
| Bản ghi (record) | Một dòng trong bảng SQLite, gồm header kiểu và các giá trị |
| BinNet | Cột BLOB của Zalo chứa siêu dữ liệu tin nhắn, định dạng TLV |
| B-tree | Cấu trúc cây SQLite dùng để lưu bảng và chỉ mục |
| Case DB | CSDL SQLite chứa kết quả phân tích, mở lại được nhiều lần |
| Cell / ô | Một bản ghi nằm trong trang của B-tree |
| Checkpoint | Bước SQLite chuyển nội dung WAL vào tệp DB chính |
| Composed / composition root | Nơi duy nhất trong mã biết mọi lớp cài đặt |
| EWF / E01 | Định dạng ảnh ổ cứng của EnCase |
| Freeblock | Vùng trong trang đã giải phóng nhưng chưa bị ghi đè |
| Freelist | Danh sách các trang SQLite đã trả về (không dùng nữa) nhưng còn dữ liệu |
| Golden corpus | Bộ dữ liệu mẫu đã chốt, dùng để phát hiện thay đổi hành vi |
| GIL | Khóa toàn cục của Python: chỉ một luồng chạy mã Python tại mỗi thời điểm |
| HMAC | Mã xác thực thông điệp: kiểm tra dữ liệu có bị sửa và khóa có đúng |
| Hot journal | Journal còn lại sau khi ứng dụng bị tắt giữa giao dịch |
| Journal rollback | Tệp ghi bản CŨ của trang trước khi sửa, để hoàn tác |
| LevelDB | Kho khóa–giá trị dạng LSM mà Chromium/WebView dùng |
| MFT | Bảng chính của NTFS, mỗi tệp là một bản ghi |
| Page / trang | Đơn vị ghi của SQLite, thường 4096 byte |
| PBKDF2 | Hàm sinh khóa từ mật khẩu, chậm có chủ đích |
| Recon / correlation | Đối chiếu dữ liệu phụ (LevelDB, RAM) với bằng chứng chính |
| Rowid | Số định danh ngầm của mỗi dòng SQLite (có thể bị cấp lại) |
| Serial type | Mã kiểu của mỗi giá trị trong bản ghi SQLite |
| Sidecar | Tệp đi kèm DB: `-wal`, `-shm`, `-journal` |
| SSTable | Tệp dữ liệu bất biến của LevelDB (đuôi `.ldb`/`.sst`) |
| SQLCipher | Bản SQLite có mã hóa, được Zalo PC dùng |
| TLV | Cách mã hóa tag–length–value (BinNet) |
| UIN | Chuỗi 32 ký tự hex dùng làm khóa giải mã DB Zalo PC |
| VACUUM | Thao tác dựng lại toàn bộ CSDL SQLite |
| WAL | Write-ahead log: nhật ký ghi trước của SQLite |
^ Thuật ngữ dùng trong cuốn sách