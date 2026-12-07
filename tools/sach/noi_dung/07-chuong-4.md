# 4. Zalo Android: cấu trúc dữ liệu

Android là nền tảng dễ đọc nhất: dữ liệu là SQLite thường, không mã hóa. Nhưng nó cũng là nền tảng nhiều *biến thể* nhất, vì Zalo trên Android đã thay đổi cách lưu tin nhắn ít nhất hai lần, và mỗi đời máy lại để ảnh ở một chỗ khác nhau.

## 4.1 Hai biến thể schema

| Biến thể | Tin nhắn nằm ở | Dấu hiệu nhận biết |
|---|---|---|
| per_conversation_db | `databases/<owner_id>/*.db`, mỗi hội thoại một tệp, bảng `ChatContent` | Có thư mục con toàn số trong `databases/` |
| single_db | bảng `chat_content` trong `databases/zalo` | DB `zalo` có bảng `chat_content` |
^ Hai cách lưu tin nhắn trên Android

> Có những ảnh chứa **cả hai** biến thể: một số bản Zalo vẫn ghi `chat_content` vào DB chính trong lúc đã tạo DB riêng cho hội thoại. Nếu đọc cả hai, mọi tin nhắn sẽ bị nhân đôi. Vì thế bộ đọc chỉ chuyển sang biến thể thứ hai khi biến thể thứ nhất không cho tin nhắn nào — và nó kiểm tra bằng số tin đã đọc, không bằng `message_count` của kết quả, vì khi ghi thẳng xuống case DB thì `message_count` luôn bằng 0.

```py zalo_analyzer/core/platforms/android.py 71-121
^ Trình tự đọc của bộ đọc Android: danh bạ, rồi tin nhắn, rồi tệp đính kèm

Đoạn `parse` này là hình mẫu cho cả ba nền tảng, và đọc nó theo bốn bước sẽ rõ ràng hơn:

1. **Danh bạ trước** (khối `with rp.stage("Đọc danh bạ Zalo", 0, 10)`). Cần danh bạ trước vì khi dựng `Message`, tên người gửi phải được tra ra ngay. Tham số `0, 10` là khoảng phần trăm tiến độ của bước này.
2. **Tin nhắn** (bước `10 → 92`). Thử biến thể theo-hội-thoại trước, rồi mới tới DB chính.
3. **Tệp đính kèm** (bước `92 → 100`). Chỉ ghi *thư mục*, không chép tệp — việc đối chiếu tệp với tin nhắn làm sau.
4. `result.recovery = coverage.to_meta()` — ghi lại đã quét những tệp nào, tệp nào bị bỏ qua và vì sao. Phần này là đầu vào cho bản kê phục hồi ở chương 14.

## 4.2 Tệp nào là DB chính

```py zalo_analyzer/core/platforms/android.py 124-132
^ Tìm DB chính: thử bốn tên, ưu tiên thư mục databases, chỉ nhận tệp đúng định dạng SQLite

Ba lớp phòng vệ trong sáu dòng: thử nhiều tên (vì ROM và bản sao lưu đổi tên thành `zalo.db`, `zalo.sqlite`), kiểm tra `is_sqlite_file`, và sắp xếp để tệp trong `databases/` được chọn trước. Nếu không tìm được gì, hàm ném `ParserError` với thông điệp nói rõ đã tìm cái gì — loại thông báo này là thứ người dùng cần khi dữ liệu không như mong đợi.

## 4.3 Bảng `ChatContent` — trái tim của dữ liệu tin nhắn

| Cột | Kiểu | Ý nghĩa | Ví dụ |
|---|---|---|---|
| `senderId` / `SenderId` | số nguyên | UID người gửi (số dương, không có 0) | 1234567890123 |
| `TimeStamp` | số nguyên | Mili-giây kể từ 1970-01-01 UTC | 1715238000123 |
| `MsgContent` | chuỗi | Nội dung văn bản (rỗng với tin chỉ có ảnh/tệp) | "Chào anh" |
| `LocalPath` | chuỗi | Đường dẫn tệp đính kèm trong máy | ".../files/x.jpg" |
| `BinNet` | blob | Siêu dữ liệu loại tin, được mã hóa nhị phân | xem chương 7 |
^ Các cột phần mềm đọc từ ChatContent

Lưu ý hai kiểu viết tên cột. SQLite **không** phân biệt hoa thường trong tên cột, nên `ChatContent` và `chat_content`, `SenderId` và `senderid` đều như nhau. Phần mềm lưu danh sách cột dạng chuẩn (`SenderId`, `TimeStamp`, ...) rồi đối chiếu không phân biệt hoa thường vào schema thật của từng tệp — nhờ đó một DB có tên cột viết khác vẫn đọc được.

```py zalo_analyzer/core/platforms/tables.py 125-167
^ Đọc một DB hội thoại: kiểm tra bảng, chọn chiến lược đọc theo chế độ phục hồi

Điểm đáng chú ý nhất: **mặc định** đọc theo lô (`read_table_messages`), bảng thô không bao giờ nằm trọn trong RAM. Chỉ khi bật phục hồi mới nạp cả bảng, vì phục hồi cần đối chiếu mọi dòng đã phục hồi với toàn bộ dòng hiện hành để biết một dòng là "đã xóa" hay "đã sửa".

Và ở nhánh `if not has_chat:` — trường hợp tệp không còn bảng `ChatContent`. Chế độ thường thì bỏ qua; chế độ phục hồi thì dựng lại lược đồ từ dấu vết `sqlite_master` cũ và đọc các dòng còn sót (chương 14).

## 4.4 Mỗi hội thoại một tệp: tên tệp chính là ID hội thoại

Trong biến thể thứ nhất, tên tệp mang nghĩa. Quy ước: `<id>.db` cho chat 1-1, `group_<id>.db` hoặc `g<id>.db` cho chat nhóm. Hàm `conversation_id_from_filename` đọc ID từ tên, nên phần mềm **không** phải mở tệp để biết nó thuộc hội thoại nào — thông tin có trước khi đọc.

```py zalo_analyzer/core/platforms/android.py 156-176
^ Thư mục tài khoản (tên là số) và DB hội thoại "rời" nằm ngay trong databases/

Có ba chỗ tin nhắn có thể nằm, và phần mềm tìm cả ba: trong `databases/<uid>/`, ngay trong `databases/` (DB rời — không thuộc thư mục tài khoản nào), và trong bảng `chat_content` của DB chính. Dòng `if path.parent != databases: continue` trong `_loose_conversation_dbs` bảo đảm chỉ xét tệp *trực tiếp* trong `databases/`, không quét lại toàn bộ cây con.

## 4.5 Danh bạ: `.bin` JSON, DB chính và DB phụ

Tên liên hệ là thứ quyết định giá trị của dữ liệu — một tin nhắn "ừ" từ UID 1234567 mà không có tên thì gần như vô nghĩa. Trên Android, tên đến từ bốn nguồn, theo thứ tự ưu tiên:

| Nguồn | Dạng | Ghi chú |
|---|---|---|
| `phone_contact_list_server_version.bin` | JSON | Danh bạ máy đã đồng bộ lên Zalo, có `zaloUid` và `displayName` |
| `contact_profile_5`, `contact_profile_zalo` | SQLite | Hồ sơ bạn bè trong DB chính |
| `chat_content` | SQLite | `senderName` đi kèm từng tin — nguồn "miễn phí" luôn có sẵn |
| `group_info_v6` | SQLite | Tên nhóm |
^ Bốn nguồn tên liên hệ trên Android

```py zalo_analyzer/core/platforms/android.py 197-266
^ Gộp danh bạ từ bốn nguồn, ưu tiên không ghi đè tên đã có

Ba kỹ thuật đáng học trong đoạn này:

1. **Quy tắc gộp `add`**: `if uid not in contacts or (not contacts[uid] and name)`. Nghĩa là: chỉ ghi tên mới khi UID chưa có tên, hoặc khi giá trị đang giữ là chuỗi rỗng. Chính sách "giữ cái đầu tiên, chỉ thay bằng cái tốt hơn" cho kết quả ổn định giữa các lần chạy.
2. **Hàm lồng** (`def add(...)` bên trong `_load_contacts`): hàm con dùng được biến của hàm cha mà không cần truyền tham số. Người mới hay thắc mắc vì sao `contacts` không có trong danh sách tham số — nó là biến bao đóng (closure).
3. **Ghi khi gặp lỗi, không dừng**: mỗi tệp `.bin` hỏng chỉ tạo một dòng log, vòng lặp đi tiếp. Một tệp hỏng không được phép làm mất toàn bộ danh bạ.

## 4.6 Ảnh và tệp đính kèm nằm ở đâu

Đây là phần thay đổi nhiều nhất giữa các đời Zalo. Nhóm phát triển đã gặp đủ các trường hợp sau:

- `/sdcard/Pictures/Zalo/` — vị trí phổ biến của bản Zalo cũ.
- `/sdcard/Android/media/com.zing.zalo/Pictures/Zalo/` — vị trí của bản mới (Android 11 trở lên chặn `/sdcard/Android/data`).
- `/sdcard/Zalo/Pictures/`, `/sdcard/Zalo/Files/`, `/sdcard/Zalo/Voice/` — một số bản ROM đổi cách sắp xếp.
- `/data/data/com.zing.zalo/files/` — ảnh gửi trong chat, nằm trong vùng riêng của ứng dụng.
^ Các vị trí ảnh đã gặp trên Android

Danh sách này được mã hóa trong `ANDROID_MEDIA_ROOTS` (chương 1) và phần mềm dò **tất cả** các vị trí có trong ảnh, không đoán một chỗ duy nhất:

```py zalo_analyzer/core/platforms/android.py 178-194
^ Dò mọi thư mục media, đặt nhãn duy nhất cho từng thư mục tìm thấy

Phần `while name.lower() in labels` xử lý trường hợp hai đường dẫn khác nhau cùng ra một nhãn (ví dụ hai `Pictures/Zalo` ở hai phân vùng): nhãn thứ hai thành `Pictures/Zalo (2)` để không ghi đè trong thư mục xuất.

## 4.7 Khi nào đọc thêm tệp `.bin` khác

Tên tệp danh bạ không cố định giữa các ROM. Vì vậy bộ đọc nhận thêm mọi `.bin` có chữ `phone` hoặc `contact` trong tên (`android.py`, dòng 90–91). Đây là biện pháp phòng ngừa có định hướng: không quét mọi `.bin` (có thể có hàng trăm tệp cache), chỉ những tên gợi ý nó là danh bạ.

## 4.8 Tóm tắt chương

- Android lưu tin nhắn ở hai biến thể; đọc đúng biến thể tránh nhân đôi dữ liệu.
- Tên tệp `<id>.db` mang thông tin hội thoại, đọc trước khi mở tệp.
- Danh bạ đến từ bốn nguồn và được gộp theo chính sách "giữ tên đầu tiên"; liên hệ đã xóa còn có thể tìm thấy trong WAL (chương 12).
- Ảnh đính kèm nằm ở nhiều vị trí; phần mềm dò tất cả thay vì đoán một.