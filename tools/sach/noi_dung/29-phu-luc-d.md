# Phụ lục D — Sự cố thường gặp

Mỗi mục gồm: hiện tượng, nguyên nhân thường gặp, cách xử lý. Đây là các trường hợp đã gặp thật trong quá trình phát triển và sử dụng phần mềm.

## D.1 Phân tích rất chậm, lâu hơn mười lần bình thường

**Hiện tượng.** Ảnh lớn, bước "liệt kê" treo hàng chục phút thay vì vài giây.

**Nguyên nhân.** Một tiến trình khác đang đọc tuần tự cùng ổ đĩa. Đo thực tế trên cùng ảnh: 15,1 giây khi đĩa rảnh, khoảng 11 phút khi luồng băm chạy cùng.

**Cách xử lý.** Đóng các chương trình đang quét/duyệt ổ (chống vi-rút, sao lưu tự động). Phần mềm đã trì hoãn băm để tránh tự tranh đĩa với chính nó, nhưng không kiểm soát được tiến trình bên ngoài.

## D.2 Máy hết RAM, tiến trình bị Windows đóng

**Hiện tượng.** Ứng dụng biến mất khi đang phân tích dữ liệu lớn; không có thông báo lỗi trong nhật ký.

**Nguyên nhân.** Từng xảy ra với cách cũ (gom toàn bộ tin nhắn vào danh sách rồi mới ghi). Hiện đã sửa: tin nhắn được ghi xuống bảng tạm trên đĩa ngay khi đọc xong từng hội thoại.

**Cách xử lý.** Kiểm tra phiên bản. Nếu vẫn lặp lại, kiểm tra dung lượng trống của ổ làm việc (cần dùng cho `_stage` và sắp xếp tạm) và số luồng đọc (giảm còn 1 khi máy dưới 2 GB RAM trống).

## D.3 Hồ sơ mở ra không có tin nhắn nào

**Hiện tượng.** Số hội thoại bằng 0 hoặc rất thấp so với thực tế.

**Nguyên nhân.** Một trong ba: (a) trích xuất chọn lọc không chọn đúng thư mục do đường dẫn trên thiết bị khác dự kiến; (b) dữ liệu thuộc tài khoản không có thư mục `zalo` theo tên dự kiến; (c) CSDL bị mã hóa (Zalo PC) mà chưa giải mã.

**Cách xử lý.** Đọc cột `origin`/`note` trong bản kê coverage: phần mềm ghi rõ nguồn nào bị "bỏ qua" và vì sao. Thử trích xuất toàn bộ (full extract) với một nhóm hội thoại nhỏ để kiểm tra giả thuyết.

## D.4 Báo "không có bảng ChatContent"

**Hiện tượng.** Một hội thoại bị bỏ qua, còn các hội thoại khác vẫn đọc bình thường.

**Nguyên nhân.** Tệp không phải DB hội thoại (ví dụ DB danh bạ `zalo_chat_dbs` bị nhận nhầm), hoặc ứng dụng đã đổi lược đồ và bảng đã bị `DROP`.

**Cách xử lý.** Nếu là trường hợp sau, bật phục hồi: phần mềm sẽ dựng lại định nghĩa bảng cũ từ `sqlite_master` và phục hồi các dòng còn dấu (chương 14). Thử trước trên một vụ việc nhỏ.

## D.5 Bản ghi phục hồi có vẻ sai

**Hiện tượng.** Có dòng mang `status = deleted` nhưng nội dung vô lý, hoặc nội dung lặp lại của tin nhắn khác.

**Nguyên nhân.** Ứng viên phổ biến nhất là **rowid đã bị cấp lại**: một dòng mới dùng lại rowid của dòng đã xóa, nên dữ liệu cũ trong vùng trống không còn thuộc về rowid đó.

**Cách xử lý.** Xem cột `note`: phần mềm ghi rõ nguồn và có ghi chú khi không phân định được. Không trích dẫn một dòng phục hồi duy nhất; luôn kèm bản kê và giới hạn.

## D.6 Phục hồi tin nhắn đã thu hồi trên Zalo PC không được

**Nguyên nhân.** Zalo PC dùng SQLCipher cấu hình `secure_delete`; khi tin nhắn bị thu hồi, dữ liệu bị **ghi đè bằng số 0** ngay lập tức. Không có gì để phục hồi — và đó là sự thật cần nói ra, không phải một khiếm khuyết của phần mềm.

## D.7 Dò khóa Zalo PC rất lâu

**Nguyên nhân.** Phạm vi dò khóa thật sự lớn: `MAX_VERIFY = 200.000` ứng viên, tối đa 12 luồng, mỗi lần thử là một phép HMAC trên 4.096 byte.

**Cách xử lý.** Chỉ dò khi không có cách khác; ưu tiên lấy khóa từ nguồn đã biết. Dò khóa là bước tốn kém nhất trong toàn bộ phần mềm, và nó chỉ là điều kiện để *bắt đầu* đọc.

## D.8 Thiếu `docxtpl` hoặc `pandas`

**Hiện tượng.** Xuất báo cáo `.docx` báo lỗi phụ thuộc.

**Nguyên nhân.** Máy chạy Python hệ thống chỉ có `PySide6`, thiếu thư viện phụ.

**Cách xử lý.** Phần xuất XLSX được viết bằng thư viện chuẩn (zipfile + XML) đúng vì lý do này. Với `.docx`, dùng môi trường ảo đi kèm (`myenv`) thay vì Python hệ thống.

## D.9 "Không ghi được" thư mục dữ liệu

**Hiện tượng.** Không mở được hồ sơ, hoặc ứng dụng báo không lưu được.

**Nguyên nhân.** `%LOCALAPPDATA%\ZaloAnalyzer` bị chặn quyền (profile mạng, chính sách nhóm).

**Cách xử lý.** Đặt biến môi trường `ZALO_ANALYZER_DATA` trỏ tới thư mục ghi được. Nếu không, phần mềm tự lùi về `~/.zalo_analyzer` rồi thư mục tạm.