# 18. Hiệu năng: 73 GB, một máy, vài GB RAM

Cuốn sách lấy một ảnh 73,5 GB làm ví dụ. Đó không phải con số phóng đại; với một chiếc điện thoại 256 GB đầy dữ liệu, ảnh Full File System dễ dàng vượt 100 GB. Chương này nói về việc phần mềm đọc được ảnh đó trên một máy văn phòng bình thường.

> Mọi con số trong chương này là **đo thực tế** trên ảnh tar 73.569.651.712 byte, không phải ước lượng. Chúng chỉ đúng cho máy và ảnh đã đo, nhưng tỉ lệ giữa các con số thì mang tính quy luật.

## 18.1 Số liệu nền

| Phép đo | Kết quả |
|---|---|
| Dung lượng ảnh | 73,5 GB (301.739 mục) |
| Dữ liệu đọc từ đĩa (một lượt) | 73,93 GB |
| Liệt kê ảnh, đĩa rảnh | 15,1 giây |
| Liệt kê ảnh, có luồng băm chạy cùng | khoảng 11 phút |
| Quét toàn bộ (full scan) | 21,0 giây |
| Tốc độ băm SHA-256 | khoảng 118 MB/s |
| RAM đỉnh (peak RSS) | 666 MB |
| Toàn bộ một lần phân tích | 599 giây (khoảng 10 phút) |
^ Số liệu đo trên ảnh tar 73,5 GB

Hai dòng đáng chú ý nhất là cặp 15,1 giây / 11 phút. Cùng một phép liệt kê, chênh nhau **44 lần**, chỉ vì có một luồng khác đang đọc đĩa tuần tự cùng lúc.

## 18.2 Nguyên tắc 1: đừng tranh đĩa

Ổ đĩa chỉ có một. Khi luồng băm đọc tuần tự cả 73,5 GB trong khi luồng quét cần đọc ngẫu nhiên từng mục ở khắp tệp, kết quả tệ cho cả hai. Con số 11 phút là hậu quả trực tiếp của `seek` liên tục trên ổ cứng đang bận.

Ba biện pháp được áp dụng, theo đúng thứ tự đã học được:

1. **Băm trì hoãn** tới sau khi trích xuất (chương 16).
2. **Quét đúng một lượt** thay vì nhiều lượt (chương 9).
3. **Băm chạy song song với bước sắp xếp** — bước này dùng CPU và SQLite tạm, không đọc ảnh.

## 18.3 Nguyên tắc 2: số luồng biết tự giảm

```py zalo_analyzer/core/platforms/common.py 14-49
^ Số luồng quyết định bởi RAM còn trống, số CPU và số hội thoại

Đoạn mã này chứa một quyết định ngược với trực giác thông thường: `MAX_WORKERS = 2`. Trên máy 16 nhân, hai luồng nghe có vẻ lãng phí — nhưng chú thích giải thích: *"mỗi luồng giữ trọn một DB hội thoại + Message của nó: càng nhiều luồng đỉnh RAM càng cao"*. Với DB hội thoại lớn, thêm luồng nghĩa là nhân đôi lượng RAM giữ tin nhắn.

`RAM_FOR_ONE_WORKER_MB = 2048` khóa cứng ngưỡng: dưới 2 GB RAM trống thì chỉ đọc một DB một lúc. Trên Windows, RAM trống được hỏi bằng `GlobalMemoryStatusEx`; trên Linux đọc `/proc/meminfo`.

Câu `except Exception: # noqa: BLE001 - chỉ là tối ưu, không được làm hỏng phân tích` là một mẫu thiết kế đáng nhớ: **bước tối ưu không bao giờ được phép làm hỏng bước chính**. Nếu không đọc được RAM, cứ dùng mặc định và đi tiếp.

## 18.4 Nguyên tắc 3: dữ liệu không nằm trong RAM

Bốn cơ chế độc lập, cùng một mục đích:

| Nơi | Cơ chế | Giới hạn đỉnh |
|---|---|---|
| Tin nhắn | Ghi xuống `_stage` trên đĩa ngay khi đọc xong | 1 hội thoại |
| Sắp xếp | `PRAGMA temp_store=FILE` | trang tạm |
| Đối chiếu phục hồi | `_LiveIndex` (SQLite tạm) khi > 50.000 dòng | 50.000 dòng |
| Quét trang DB | đọc theo lô 256 trang | 1 MB |
^ Bốn cơ chế giữ bộ nhớ phẳng

Kết quả: peak RSS 666 MB cho ảnh 73,5 GB. Con số đó gần như **không phụ thuộc** kích thước ảnh — đó là mục đích của cả bốn cơ chế.

## 18.5 Nguyên tắc 4: khi nào dùng luồng, khi nào không

Python có GIL, và điều đó định hình toàn bộ cách thiết kế song song trong dự án này:

| Việc | Luồng có ích? | Vì sao |
|---|---|---|
| Đọc SQLite | Có (giới hạn 2) | SQLite nhả GIL, nhưng RAM là nút thắt |
| Giải nén / băm | Có | zlib, hashlib nhả GIL |
| Dò khóa PBKDF2 | Có (tới 12) | PBKDF2 nhả GIL, chi phí CPU là chính |
| Phân tích BinNet | Không | Toán học/chuỗi thuần Python |
| Cập nhật giao diện | Không — phải về luồng chính | Quy tắc của Qt |
^ Khi nào thêm luồng giúp, khi nào không

Đây là chỗ nhiều dự án Python sai: họ thêm luồng ở chỗ thuần CPU (như phân tích BinNet) và không thấy nhanh hơn, rồi kết luận "Python chậm". Sự thật là GIL chỉ nhả khi phần lớn thời gian nằm trong mã C.

## 18.6 Nguyên tắc 5: tiến độ phải chứng minh mình còn sống

Một chi tiết nhỏ nhưng ảnh hưởng tới cách người dùng đánh giá phần mềm: khi quét 301.739 mục, tiến độ được báo theo phần trăm, và cứ mỗi 20.000 mục lại cập nhật trạng thái (chương 9). Mười phút không có thông báo gì thì người dùng sẽ bấm nút Hủy — và một lần hủy giữa bước trích xuất là mười phút mất đi.

## 18.7 Tóm tắt chương

- Mọi phép đo trên ảnh 73,5 GB: 15,1 giây liệt kê (rảnh) / 11 phút (đang băm), 599 giây toàn bộ, 666 MB RAM đỉnh.
- Không tranh đĩa: băm trì hoãn, quét một lượt, băm song song với sắp xếp.
- Số luồng giảm theo RAM trống; mỗi luồng đọc giữ một DB hội thoại.
- Dữ liệu không nằm trong RAM: ghi theo lô, sắp xếp trên đĩa, chỉ mục tạm, đọc trang theo lô.
- Luồng chỉ có ích khi phần lớn thời gian nằm trong mã C (SQLite, zlib, hashlib, PBKDF2).