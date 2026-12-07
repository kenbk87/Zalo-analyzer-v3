# 14. Bảng đã bị DROP: phục hồi thứ không còn được nhìn thấy

Đây là kịch bản khó nhất trong phần IV. Ứng dụng Zalo đổi định dạng lưu trữ; khi nâng cấp, nó tạo bảng mới, chuyển dữ liệu, rồi `DROP TABLE` bảng cũ. Khi mở CSDL, chỉ thấy bảng mới — bảng cũ đã biến mất khỏi lược đồ, và mọi công cụ đọc thông thường sẽ báo "không có dữ liệu".

## 14.1 Định nghĩa bảng không bị xóa ngay

```py zalo_analyzer/core/recovery/schema.py 1-9
^ Sau DROP TABLE, dòng sqlite_master vẫn còn trong vùng chưa bị ghi đè

`DROP TABLE` chỉ xóa bảng *không còn hiện hành*; nó đánh dấu các trang giải phóng như một lần xóa thường. Dòng `sqlite_master` mô tả bảng (tên, `rootpage`, câu `CREATE TABLE`) vì vậy vẫn nằm trong vùng trống của trang 1, trong khung WAL cũ hoặc trong journal.

## 14.2 Đọc `sqlite_master` ở mọi phiên bản trang

```py zalo_analyzer/core/recovery/schema.py 24-27
^ Bảng sqlite_master được mô tả như một bảng thường: 5 cột, khóa là rootpage

Cách làm rất gọn: `sqlite_master` là một bảng bình thường có 5 cột (`type`, `name`, `tbl_name`, `rootpage`, `sql`), nên có thể dùng lại toàn bộ bộ đọc trang đã có — chỉ cần một `TableSpec` thích hợp. Chú thích trong mã giải thích lựa chọn `key_index=3`: `rootpage` vừa là khóa dương (thỏa `plausible`) vừa tự loại trigger/view (có `rootpage = 0`).

```py zalo_analyzer/core/recovery/schema.py 284-291
^ Bảng "đã xóa": có định nghĩa cũ nhưng không còn trong sqlite_master hiện hành

Hàm `discover_schema_objects` (dòng 153 trở đi) quét: trang 1 hiện hành, các khung WAL (kể cả khung cũ), journal, trang freelist và vùng trống trong trang. Mỗi dòng đọc được có `origin` ghi rõ nó đến từ đâu.

## 14.3 Dựng lại lược đồ mà **không chạy** SQL của vật chứng

Đây là quyết định bảo mật quan trọng nhất trong chương này, và nó được ghi ngay thành tiêu đề mục:

```py zalo_analyzer/core/recovery/schema.py 294-300
^ Tiêu đề nói rõ: dựng lại table_info từ CREATE TABLE, không chạy SQL của chứng cứ

Vì sao không chạy? Vì câu `CREATE TABLE` đó là **dữ liệu do chủ thiết bị kiểm soát**. Một kẻ có thể sửa CSDL để chèn trigger hoặc câu lệnh độc hại; nếu phần mềm chạy nó, vật chứng biến thành véc-tơ tấn công. Vì vậy phần mềm tự viết một bộ phân tích SQL nhỏ (`table_info_from_sql`), xử lý dấu nháy, chú thích, ràng buộc (`CONSTRAINT`, `PRIMARY KEY`, `CHECK`...), để lấy ra danh sách cột — và chỉ thế.

> Cùng nguyên tắc này áp dụng cho mọi nơi khác trong phần mềm: tên bảng, tên cột đọc từ vật chứng luôn được kiểm tra trước khi đưa vào câu SQL, và CSDL vật chứng chỉ được mở ở chế độ chỉ đọc.

## 14.4 Chọn cột thời gian, cột khóa

```py zalo_analyzer/core/recovery/schema.py 487-506
^ Hai hàm chọn cột: ưu tiên tên đã biết, sau đó đoán theo chữ "time"/"date"

Hai hàm nhỏ này là ví dụ về "kiến thức miền" được mã hóa tường minh: bảng Zalo qua các phiên bản đã dùng `TimeStamp`, `sendTime`, `msgTime`... nên danh sách ưu tiên được viết ra, chứ không ẩn trong một biểu thức chính quy khó đọc.

## 14.5 Phục hồi bảng đã xóa

```py zalo_analyzer/core/recovery/schema.py 509-528
^ Phục hồi từng dòng của bảng đã xóa, kèm ghi chú nguồn gốc

Ba điểm đáng chú ý:

1. `live_rows or []` — bảng đã xóa thì **không có** dòng hiện hành, nên mọi dòng tìm được đều là `deleted`. Điều này khớp đúng nghĩa pháp y: không có bảng hiện hành để đối chiếu, và mỗi dòng là một bản ghi đã mất.
2. Mỗi dòng được ghi thêm nguồn gốc: `"Bảng đã bị xóa 'ChatContent' (DB gốc, trang 12, vùng giải phóng); ..."`. Người đọc luôn biết dòng này đến từ đâu.
3. Khi không dựng được lược đồ (không có cột thời gian lẫn cột khóa), phần mềm ghi chú và **trả về rỗng** thay vì đoán. Đây là "từ chối đưa ra kết luận" — lựa chọn đúng.

## 14.6 Kết nối vào luồng đọc thường

Phần hay nhất về kỹ thuật là chỗ bảng đã xóa được đưa vào cùng một luồng với bảng bình thường:

```py zalo_analyzer/core/platforms/tables.py 174-193
^ Không có bảng ChatContent: dựng lại lược đồ cũ rồi phục hồi, tin nhắn vẫn ra cùng định dạng

Tin nhắn phục hồi từ bảng đã xóa đi qua đúng hàm `make()` như tin nhắn thường, nên báo cáo không cần một định dạng thứ hai. Khác biệt duy nhất: `status`, `origin`, `note` được điền, và bảng hiện hành được đặt tên `"ChatContent (đã bị xóa)"` để trình bày nói rõ nguồn.

## 14.7 Số liệu thật

Trong một lần chạy phân tích trên ảnh Android 73,5 GB: 110 hội thoại, 871 tin nhắn, 278 liên hệ, 122 cuộc gọi, và **125 bản ghi phục hồi**. Con số đó đến từ các nguồn đã mô tả: khung WAL (cả cũ và chưa commit), journal, vùng giải phóng và vùng trống trong trang, trang freelist, và bảng đã bị xóa.

> Con số 125 không phải "số tin nhắn bị xóa". Bản kê phục hồi chia nhỏ nó theo trạng thái (`deleted` / `modified`) và theo nguồn; đó mới là số liệu nên trích dẫn trong báo cáo.

## 14.8 Giới hạn cần nêu rõ

- Bảng đã DROP chỉ phục hồi được khi định nghĩa còn trong vùng **chưa bị ghi đè**. Càng nhiều ghi mới, khả năng càng thấp.
- Phục hồi theo `rootpage` cũ chỉ đúng nếu trang chưa bị tái sử dụng cho dữ liệu khác; `plausible()` lọc phần lớn trường hợp sai nhưng không loại hết.
- Phần mềm **không** phục hồi dòng của bảng đã xóa nếu bảng đó không có cột thời gian lẫn cột khóa — im lặng tốt hơn sai.

## 14.9 Tóm tắt chương

- `DROP TABLE` để lại định nghĩa bảng trong `sqlite_master` ở các phiên bản trang cũ.
- Định nghĩa được dựng lại bằng bộ phân tích SQL nội bộ, **không** chạy SQL của vật chứng.
- Cột thời gian/khóa được chọn theo danh sách ưu tiên đã biết tên bảng Zalo.
- Tin nhắn phục hồi dùng chung đường ống với tin nhắn thường; chỉ khác ở `status`/`origin`/`note`.