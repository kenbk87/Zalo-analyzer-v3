# 9. Trích xuất từ ảnh: một lượt, chọn lọc, có kiểm soát

Ảnh dùng làm ví dụ trong cuốn sách nặng 73.569.651.712 byte và chứa 301.739 mục. Giải nén toàn bộ là một việc làm vừa tốn thời gian, vừa tốn đĩa, vừa tạo ra một bản sao thứ hai của dữ liệu riêng tư mà không ai cần. Nguyên tắc của phần mềm: **quét ảnh đúng một lượt, chỉ ghi ra những tệp có thể chứa dữ liệu Zalo**.

## 9.1 Vì sao phải một lượt

Với tệp tar, đọc là duyệt tuần tự: muốn tới mục thứ 200.000, phải đi qua 199.999 mục trước đó. Với tệp tar.gz càng chặt hơn: luồng nén phải giải nén từ đầu. Vì thế mỗi lượt quét là một lần đọc toàn bộ 73,5 GB từ đĩa. Hai lượt = hai lần đọc = khoảng 15 phút cho một ảnh cỡ này (đo thực tế: khoảng 118 MB/s).

Và một chi tiết đo được, rất đáng ghi lại: khi bước băm SHA-256 chạy *đồng thời* với bước quét, việc liệt kê ảnh mất khoảng 11 phút thay vì 15 giây. Hai luồng cùng giành đĩa, và luồng đọc tuần tự thắng. Vì vậy phần mềm **trì hoãn băm** cho tới khi trích xuất xong (chương 18).

## 9.2 Vị từ chọn tệp

Trái tim của bước trích xuất là một hàm nhận đường dẫn và trả về đúng/sai. Hàm này quyết định tất cả:

```py zalo_analyzer/core/evidence/selection.py 55-76
^ is_zalo_relevant: một hàm, ba nền tảng

Đọc hàm này theo từng nhánh sẽ thấy nó là bản tóm tắt của cả phần II:

| Nhánh | Chọn gì | Vì sao |
|---|---|---|
| `_production/` | `*.db` dưới `Database/_production/<UID>/` | Zalo PC |
| `com.zing.zalo` | DB, `.bin` danh bạ, `zalo`, LevelDB | Android: ba nhóm dữ liệu |
| `_FRONTBOARD` + `applicationState.db` | đúng một tệp | Để định vị sandbox iOS |
| `_IOS_TOP_DBS` | `chat.sqlite`, `chatgroup.sqlite`, `profile.sqlite` | Danh mục các DB quan trọng |
| `/documents/` + `_IOS_DOC_DBS` | thêm DB nằm trong Documents | Bản iOS khác đặt tên khác |
| `/chat_dbs/` | mọi `.db` | Mỗi hội thoại một tệp |
| còn lại | `_is_leveldb_evidence` | Kho LevelDB (chương 8) |
^ Từng nhánh của vị từ chọn tệp

Dòng `k = "/" + key` ở đầu không phải chi tiết vụn: nó bảo đảm `/data/data/com.zing.zalo` không khớp với một thư mục tên `xyzdata/data/com.zing.zalo`, bằng cách buộc mọi so khớp phải tính từ dấu `/` đầu chuỗi.

## 9.3 Sidecar phải đi cùng DB

Một hệ quả trực tiếp từ chương 1: vị từ phải chọn cả `-wal`, `-shm`, `-journal`. Trong mã, điều này được xử lý bằng cách lấy tên *lõi* trước rồi so khớp:

```py zalo_analyzer/core/evidence/selection.py 35-53
^ `_core` bỏ đuôi sidecar trước khi so khớp

Vì `_core` biến `abc.db-wal` thành `abc.db`, mọi nhánh dùng `core` đều tự động chọn cả sidecar. Một dòng mã nhỏ, hậu quả lớn: thiếu nó, mọi tin nhắn mới nhất sẽ vắng mặt.

## 9.4 Cơ chế quét: hàm mở trì hoãn

```py zalo_analyzer/core/evidence/archive.py 74-99
^ Duyệt mục trong ảnh; mỗi mục kèm một *hàm mở* chứ không mở ngay

Chi tiết quan trọng nhất: `_iter` trả về `(tên, kích thước, hàm mở, tiến độ)` — **không** đọc nội dung. Hàm mở chỉ được gọi khi mục thực sự được chọn. Với tar, điều này bắt buộc; với ZIP, nó cho phép truy cập ngẫu nhiên vào central directory mà không đọc dữ liệu.

Còn `_forget_members` (dòng 50–58) xử lý một cái bẫy thật của thư viện `tarfile`: nó giữ danh sách mọi mục đã đọc trong bộ nhớ. Với 301.739 mục, danh sách đó chiếm hàng trăm MB RAM vô ích. Xóa nó sau mỗi mục giữ bộ nhớ phẳng.

## 9.5 Vòng lặp quét

```py zalo_analyzer/core/evidence/archive.py 101-126
^ Vòng lặp quét: đếm, chọn, ghi, cập nhật tiến độ — tất cả trong một lượt

Năm việc diễn ra trong cùng một lượt duyệt: đếm mục, chuẩn hóa đường dẫn, ghi nếu được chọn, cập nhật phần trăm tiến độ, và ghi trạng thái mỗi 20.000 mục. Việc cuối cùng không phải trang trí: với ảnh lớn, giao diện phải chứng minh là nó *vẫn đang chạy*, nếu không người dùng sẽ tưởng phần mềm treo.

Dòng `if rel.rsplit("/", 1)[-1].lower() == "manifest.db": stats.saw_manifest = True` ghi nhận sự có mặt của `Manifest.db` — dấu hiệu ảnh là sao lưu iTunes. Nhờ đó việc nhận dạng ảnh iTunes không cần một lượt quét riêng (chương 10).

## 9.6 Tệp đính kèm: chỉ xuất thư mục có tệp được nhắc tới

Vị từ chọn DB, nhưng ảnh đính kèm cần cách chọn khác: không thể chọn *mọi* ảnh trong `Pictures/Zalo` (có thể hàng nghìn tệp của người khác), chỉ nên chọn những tệp mà tin nhắn thực sự nhắc tới qua `LocalPath`. Lớp `AttachmentCollector` làm việc này — nó nhận từng tên tệp trong lượt quét, ghi nhận tên nào thuộc một thư mục media đã biết, và xếp hạng thư mục theo độ ưu tiên trong `ANDROID_MEDIA_ROOTS`.

```py zalo_analyzer/core/evidence/selection.py 79-118
^ AttachmentCollector: ghi nhận tên tệp và xếp hạng thư mục media theo thứ tự ưu tiên

Kết quả: khi cùng một tên tệp xuất hiện ở hai thư mục (bản gốc và bản sao), thư mục đứng trước trong danh sách được dùng — và chỉ thư mục có tệp được nhắc tới mới được xuất.

## 9.7 Số liệu thật của một lần trích xuất

| Chỉ số | Giá trị |
|---|---|
| Mục trong ảnh | 301.739 |
| Tệp được chọn | 365 |
| Dung lượng được chọn | 36,0 MB |
| Dung lượng ảnh | 73.569.651.712 byte |
| Thời gian liệt kê khi đĩa rảnh | 15,1 giây |
^ Kết quả trích xuất trên ảnh tar 73,5 GB

Tỉ lệ chọn khoảng 0,12 % số mục và 0,05 % dung lượng. Đó là lý do người ta không giải nén cả ảnh.

## 9.8 An toàn đường dẫn khi ghi ra đĩa

Hai phòng vệ bắt buộc với ảnh làm từ hệ điều hành khác:

- `safe_relative` từ chối mọi đường dẫn có `..` hoặc tuyệt đối — chặn kỹ thuật "path traversal" khi ảnh chứa tên độc hại. Trên Windows, nó còn thay các ký tự cấm (`* ? : " < > |`) bằng `_`, vì tên tệp hợp lệ trên Linux có thể không hợp lệ trên Windows.
- `to_long_path` thêm tiền tố `\\?\` khi đường dẫn vượt giới hạn 260 ký tự của Windows. Tên tệp trong ảnh di động thường rất dài (UUID lồng nhiều cấp); không xử lý, bước ghi sẽ thất bại giữa chừng.

## 9.9 Tóm tắt chương

- Trích xuất chỉ quét ảnh một lượt; việc chọn lọc giảm từ 301.739 mục xuống 365 tệp.
- Vị từ `is_zalo_relevant` là bản đồ ba nền tảng; `_core` bảo đảm sidecar đi cùng DB.
- Hàm mở trì hoãn và `_forget_members` giữ bộ nhớ và thời gian ở mức hợp lý.
- Tên tệp đính kèm chỉ được chọn khi tin nhắn nhắc tới; đường dẫn được làm sạch trước khi ghi.