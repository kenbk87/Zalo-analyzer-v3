# 1. Zalo lưu dữ liệu ở đâu

Trước khi viết dòng mã nào, cần trả lời một câu: tin nhắn Zalo nằm ở đâu trên thiết bị. Câu trả lời khác nhau trên từng nền tảng, và sự khác biệt ấy quyết định toàn bộ kiến trúc phần mềm — vì bộ đọc của Android không thể dùng chung với bộ đọc của iOS, nhưng cả hai đều phải đổ về cùng một mô hình dữ liệu.

## 1.1 Ba nền tảng, ba kiểu lưu trữ

| Nền tảng | Nơi lưu chính | Định dạng | Ghi chú |
|---|---|---|---|
| Android | `data/data/com.zing.zalo/databases/<uid>/*.db` | SQLite thường | Mỗi hội thoại một tệp; bảng `ChatContent` |
| iOS | `private/var/mobile/Containers/Data/Application/<sandbox>/Documents/chat_dbs/<uid>/*.db` | SQLite thường | Đường dẫn sandbox thay đổi mỗi lần cài lại |
| Zalo PC | `ZaloData/Database/_production/<UIN>/Core/Message/*.db` | SQLCipher 4 | Mã hóa AES-256, khóa là UIN 32 ký tự |
^ Ba kiểu lưu trữ chính

Ba nơi lưu trữ này không chỉ khác nhau về đường dẫn. Chúng khác nhau về **cách đọc**: SQLite thường mở được bằng thư viện chuẩn của Python; SQLCipher phải giải mã từng trang trước khi đọc; còn trên iOS, đường dẫn tới thư mục dữ liệu của ứng dụng lại nằm trong một cơ sở dữ liệu khác của hệ thống.

### Android

```txt
/data/data/com.zing.zalo/
  databases/
    zalo                 <- DB chính: danh bạ, nhóm, và với bản Zalo cũ: cả tin nhắn (chat_content)
    <uid_tài_khoản>/     <- mỗi tài khoản Zalo một thư mục
      *.db               <- mỗi hội thoại một DB, bảng ChatContent
    phone_contact_list_server_version.bin   <- danh bạ máy dạng JSON
  files/                 <- ảnh, tệp gửi trong chat
/sdcard/Pictures/Zalo/   <- ảnh nhận (có thể nằm ở nhiều vị trí khác nhau)
^ Cây thư mục Zalo trên Android

Android còn có một điểm dễ gây nhầm lẫn: đường dẫn có hai dạng ngang nhau — `/data/data/com.zing.zalo` và `/data/user/0/com.zing.zalo` — tùy theo ROM và cách ảnh được tạo. Phần mềm khớp cả hai.

### iOS

```txt
private/var/mobile/Containers/Data/Application/<UUID>/
  Documents/
    chat_dbs/<uid>/*.db     <- mỗi hội thoại một DB (bản Zalo mới)
    chat.sqlite             <- hoặc một DB chứa mọi hội thoại (bản Zalo cũ)
    chatgroup.sqlite        <- thông tin nhóm chat
    profile.sqlite          <- danh bạ Zalo: BuddyEntity, ProfileEntity
    kvchat/, kvwork/, kvs/  <- kho LevelDB phụ
^ Cây thư mục Zalo trong sandbox ứng dụng trên iOS

`<UUID>` là định danh sandbox do iOS sinh ra ngẫu nhiên khi cài ứng dụng, nên trong một ảnh Full File System không thể đoán trước. Muốn biết đường dẫn thật, phải tra trong `private/var/mobile/Library/FrontBoard/applicationState.db` — cơ sở dữ liệu mà iOS dùng để lưu ánh xạ *bundle id → sandbox*. Chương 5 đi vào chi tiết.

### Zalo PC

```txt
ZaloData/
  Database/_production/<UIN>/
    Core/Message/<id_hội_thoại>.db   <- mỗi hội thoại một DB mã hóa (nhóm: g<id>.db)
    Index.db                         <- danh bạ, thông tin nhóm (cùng khóa SQLCipher)
^ Cây thư mục ZaloData của Zalo PC

Zalo PC khác hai nền tảng kia ở chỗ toàn bộ tệp `.db` đều được mã hóa bằng SQLCipher 4 với khóa là chuỗi UIN 32 ký tự. Không có khóa thì không đọc được gì, kể cả tên bảng. Thêm một chi tiết nữa: cột nội dung tin nhắn lại bị nhân bản XOR với chính UIN, nên sau khi giải mã DB vẫn phải làm thêm một bước. Chương 6 và chương 11 mô tả đầy đủ.

## 1.2 Những tệp đi kèm còn quan trọng hơn tệp dữ liệu

Một cơ sở dữ liệu SQLite đang được ứng dụng dùng chạy luôn có thể có thêm hai hoặc ba tệp cùng tên khác đuôi: `-wal`, `-shm`, `-journal`. Người mới thường chỉ chép tệp `.db`, và mất đúng phần dữ liệu **mới nhất**.

| Tệp phụ | Chứa gì | Mất đi thì sao |
|---|---|---|
| `<tên>-wal` | Các trang mới nhất chưa được gộp vào DB chính | Mất tin nhắn, trạng thái vừa thay đổi |
| `<tên>-shm` | Bộ nhớ chia sẻ để đọc WAL nhanh | Không mất dữ liệu, nhưng mất tín hiệu WAL đang sống |
| `<tên>-journal` | Bản CŨ của trang trước khi bị sửa/xóa | Mất cơ hội phục hồi nội dung đã xóa |
^ Sidecar của SQLite và ý nghĩa khi trích xuất

Đây là lý do bước chọn tệp trong phần mềm luôn kéo theo sidecar: quy tắc nhận diện một tệp Zalo phải xét cả ba đuôi phụ. Chương 9 trình bày quy tắc ấy, và chương 12 dùng chính những tệp này để phục hồi.

## 1.3 Cùng một tin nhắn, ba cách lưu

Điều an ủi: dù lưu khác nhau, cả ba nền tảng đều giữ được cùng một lượng thông tin cốt lõi cho mỗi tin nhắn. Bảng dưới đây là bản đối chiếu mà phần mềm dùng để chuẩn hóa — nó là cơ sở của mô hình `Message` ở chương 2.

| Thông tin | Android `ChatContent` | iOS `ChatEntity` (chat.sqlite) | Zalo PC |
|---|---|---|---|
| Người gửi | `SenderId` | `fuid` | cột `fromUid`/`senderId` |
| Người nhận | suy ra từ hội thoại | `tuid` | cột người nhận |
| Thời gian | `TimeStamp` (mili-giây) | `ts` | `sendDttm`/`localDttm` |
| Nội dung | `MsgContent` | `message` | `message` (bị XOR) |
| Tệp đính kèm | `LocalPath` | — | cột đường dẫn |
| Siêu dữ liệu loại tin | `BinNet` | `metadata` | `BinNet` |
^ Đối chiếu cột giữa ba nền tảng

> Chú ý: trên iOS, DB hội thoại trong `chat_dbs/` dùng **cùng** lược đồ `ChatContent` với Android (cùng tên cột), nên phần mềm đọc chúng bằng chung một hàm. Chỉ biến thể một-tệp `chat.sqlite` mới dùng `ChatEntity` với các cột `fuid`, `tuid`, `message`, `ts`, `metadata`. Chương 5 trình bày cả hai.

Nhìn bảng trên có thể thấy vì sao phần mềm phải chuẩn hóa: cùng một khái niệm "nội dung tin nhắn" mang bốn tên khác nhau ở bốn lược đồ. Mọi khác biệt đó được xử lý ở một chỗ duy nhất — mô hình `Message` (chương 2, mục 2.6).

Tên cột trên Zalo PC không ổn định giữa các phiên bản, nên bộ đọc không tìm đúng một tên mà thử một danh sách tên ứng viên, so khớp sau khi bỏ mọi ký tự không phải chữ và số. Chương 6 giải thích cách làm đó.

## 1.4 Những con số nhận diện được viết ở một chỗ

Mọi đường dẫn, tên tệp, tên hằng số nhận diện đều nằm trong một tệp duy nhất: `zalo_analyzer/config/constants.py`. Đây là quyết định thiết kế có chủ đích — khi Zalo đổi tên tệp, người sửa chỉ cần đổi một chỗ.

```py zalo_analyzer/config/constants.py 23-54
^ Hằng số nhận diện của Android và iOS

Đoạn mã trên có ba điều đáng chú ý với người mới:

- Dòng đầu tiên là một bộ (tuple) gồm hai chuỗi: hai đường dẫn **ngang nhau** của cùng một thư mục ứng dụng Android. Bộ đọc sẽ khớp một trong hai.
- Dấu `#` bắt đầu chú thích. Chú thích ở đây không nhắc lại mã mà giải thích **vì sao**, ví dụ vì sao danh sách thư mục media lại dài đến thế: mỗi bản Zalo đời khác nhau để ảnh ở một nơi khác nhau.
- Cấu trúc `(("Pictures/Zalo", "pictures/zalo"), ...)` là một bộ (tuple) chứa các bộ đôi: nhãn hiển thị và phần đuôi đường dẫn dùng để so khớp. Thứ tự quan trọng, và chú thích nói rõ: cụ thể trước, tổng quát sau.

## 1.5 Đọc dữ liệu Zalo theo trình tự nào

Với một ảnh thiết bị trên tay, đường đi luôn giống nhau:

1. **Xác định nền tảng.** Tìm dấu vết của `com.zing.zalo` (Android), `applicationState.db` (iOS) hay `ZaloData` (PC).
2. **Chọn tệp cần thiết.** Không giải nén cả ảnh, chỉ lấy những tệp có thể chứa dữ liệu Zalo, kèm sidecar.
3. **Đọc SQLite.** Mở bản sao, đọc các bảng tin nhắn và danh bạ theo lô.
4. **Chuẩn hóa.** Đổ về `Message`, tra tên người từ danh bạ, giải mã BinNet.
5. **Ghi hồ sơ.** Ghi dần xuống case DB ngay khi đọc xong từng hội thoại, không gom hết vào RAM.
6. **Phục hồi (tùy chọn).** Quét WAL, journal, vùng trống của trang để tìm bản ghi đã xóa.

Đó cũng chính là trật tự các phần của cuốn sách: phần II nói về bước 1 và 3, phần III về bước 2, phần IV về bước 6, phần V về cách 5 và 6 được tổ chức thành một phần mềm.