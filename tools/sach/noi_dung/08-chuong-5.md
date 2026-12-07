# 5. Zalo iOS: sandbox, applicationState.db và chat_dbs

Trên iOS, dữ liệu Zalo cũng là SQLite thường — nhưng câu hỏi đầu tiên không phải "đọc bảng nào" mà là "thư mục dữ liệu của Zalo nằm ở đâu". iOS cấp cho mỗi ứng dụng một thư mục riêng có tên ngẫu nhiên (UUID), và tên đó thay đổi mỗi lần cài lại ứng dụng. Không có cách nào đoán ra.

## 5.1 Vì sao không thể đoán đường dẫn

```txt
private/var/mobile/Containers/Data/Application/
  0B1C2D3E-4F56-7890-ABCD-EF1234567890/   <- Zalo (lần cài này)
  A1B2C3D4-E5F6-7890-1234-56789ABCDEF0/   <- một ứng dụng khác
^ Tên thư mục sandbox là UUID ngẫu nhiên

Nếu quét mọi thư mục sandbox để tìm dấu vết Zalo, mỗi ảnh có thể có hàng trăm thư mục và việc quét sẽ đọc hàng nghìn tệp trong ảnh — đúng điều cần tránh với ảnh 70 GB. Vì vậy bộ đọc đi đúng đường mà iOS đi: tra bảng ánh xạ của hệ thống.

## 5.2 `applicationState.db` — bảng ánh xạ bundle id → sandbox

iOS lưu trong `private/var/mobile/Library/FrontBoard/applicationState.db` hai bảng có ích:

| Bảng | Cột | Nội dung |
|---|---|---|
| `application_identifier_tab` | `id`, `application_identifier` | Danh sách bundle id (ví dụ `vn.com.vng.zingalo`) |
| `kvs` | `application_identifier`, `key`, `value` | Siêu dữ liệu ứng dụng; `key = 1` chứa blob nhị phân |
^ Hai bảng cần đọc trong applicationState.db

Blob ở `kvs.value` là một **binary plist** (định dạng `bplist00` của Apple). Giải mã nó ra một từ điển có khóa `sandboxPath` — chính là đường dẫn tuyệt đối của thư mục dữ liệu. Bộ đọc plist nằm ở `zalo_analyzer/core/parsers/bplist.py` (tự viết, không cần thư viện ngoài, để đọc được cả trong môi trường đóng gói).

```py zalo_analyzer/core/platforms/ios.py 86-142
^ Định vị thư mục ứng dụng: tra bundle id, đọc plist, kiểm tra thư mục có thật trong ảnh

Đoạn này có một dòng tinh tế: `image_root = self.base_dir.parents[4]`. `base_dir` là đuôi `private/var/mobile/Library/FrontBoard`, nên cha thứ tư là gốc của ảnh — nơi `sandboxPath` (tuyệt đối) được giải tương đối vào. Với ảnh Full File System của một máy, gốc ấy thường là `private/var/mobile/...` hoặc gốc phân vùng dữ liệu.

Và ba lớp dự phòng, theo đúng thứ tự:

1. Tra đúng `vn.com.vng.zingalo`.
2. Không thấy thì tìm mọi bundle id có chứa chữ `zalo` — vì mã gói đã đổi giữa các bản Zalo.
3. `sandboxPath` có nhưng thư mục không tồn tại trong ảnh (ảnh không trọn) thì ghi log rồi thử ứng viên khác.

Nếu vẫn thất bại, phần mềm mới dùng phương án cuối: đoán theo chính dữ liệu Zalo (`_guess_app_dir`), và nếu không được nữa thì báo lỗi kèm **danh sách thư mục gốc của ảnh** để người dùng tự thấy ảnh có gì. Thông điệp lỗi ở dòng 137–142 liệt kê ba thứ: số tệp `applicationState.db` tìm được, các `sandboxPath` đọc được, và danh sách thư mục cấp một. Đây là kiểu thông báo lỗi được thiết kế để *chẩn đoán*, không chỉ để báo sai.

## 5.3 Hai biến thể dữ liệu tin nhắn

| Biến thể | Tệp | Bảng | Cột |
|---|---|---|---|
| per_conversation_db | `Documents/chat_dbs/<uid>/*.db` | `ChatContent` | `SenderId`, `TimeStamp`, `MsgContent`, `LocalPath`, `BinNet` |
| single_db | `Documents/chat.sqlite` + `chatgroup.sqlite` | `ChatEntity`, `ChatGroupEntity` | `fuid`, `tuid`, `message`, `ts`, `metadata` |
^ Hai lược đồ tin nhắn trên iOS

Điều thú vị: biến thể `chat_dbs` dùng **đúng** lược đồ `ChatContent` của Android. Vì thế một hàm duy nhất (`read_chatcontent_db`) đọc được hội thoại của cả hai nền tảng — chương 4 đã giới thiệu hàm này.

Với biến thể `chat.sqlite`, phần mềm đọc hai bảng có ý nghĩa khác nhau:

```py zalo_analyzer/core/platforms/ios.py 284-331
^ Đọc chat.sqlite (chat 1-1) và chatgroup.sqlite (chat nhóm)

Chú ý cách tính hội thoại trong `make`:

- Với chat nhóm (`is_group`), hội thoại là `tuid` (người nhận — thực chất là ID nhóm).
- Với chat 1-1, nếu người gửi là chủ tài khoản thì hội thoại là người nhận, ngược lại là người gửi.

Đây là logic chỉ có thể viết ra sau khi nhìn dữ liệu thật: một bảng duy nhất chứa cả hai chiều, và "hội thoại" phải suy ra từ cặp (người gửi, người nhận, chủ tài khoản).

## 5.4 Danh bạ trên iOS: ba bảng của `profile.sqlite`

Tên liên hệ nằm trong `Documents/profile.sqlite`, và SQL lấy tên có thứ tự ưu tiên rõ ràng:

```py zalo_analyzer/core/platforms/ios.py 33-38
^ Ưu tiên hồ sơ đầy đủ, rồi bạn bè, rồi lời mời kết bạn

Ba bảng trên tương ứng ba mức độ "biết" về một người: `ProfileEntity` (hồ sơ đầy đủ, có `userid`), `BuddyEntity` (bạn bè, có `zaloid`), `ExtFriendRequestEntity` (lời mời kết bạn — người ta có thể chưa là bạn nhưng đã nhắn tin). Dùng `NOT IN` để không lặp một người ba lần.

Tên nhóm nằm ở `chatgroup.sqlite`, bảng `GroupEntity` (`groupid`, `name`).

```py zalo_analyzer/core/platforms/ios.py 202-244
^ Đọc danh bạ iOS: profile.sqlite, số điện thoại, rồi DB danh bạ phụ

Dòng `if rows: break` khi đọc `GroupEntity` là một tiểu tiết thực dụng: nếu ảnh có nhiều bản `chatgroup.sqlite` (ví dụ bản sao lưu của hai lần cài), đọc bản đầu tiên có dữ liệu là đủ; đọc tiếp chỉ tốn thời gian.

## 5.5 LevelDB trên iOS

Ngoài SQLite, Zalo trên iOS để một số dữ liệu trong các thư mục LevelDB (`kvchat`, `kvwork`, `kvs`). Đây là dữ liệu *phụ trợ* (bộ nhớ đệm giao diện, trạng thái), không phải nguồn tin nhắn chính. Phần mềm vẫn thu chúng và đọc được, nhưng luôn trình bày là thông tin tham khảo — chương 8 giải thích lý do và cách đọc.

## 5.6 Tóm tắt chương

- Đường dẫn sandbox thay đổi theo lần cài; chỉ `applicationState.db` trả lời chắc chắn, với ba lớp dự phòng.
- `chat_dbs/` dùng lược đồ `ChatContent` (giống Android); `chat.sqlite` dùng `ChatEntity` với `fuid`/`tuid`/`ts`.
- Danh bạ: `profile.sqlite` (ba bảng, ưu tiên hồ sơ) + `chatgroup.sqlite` (`GroupEntity`).
- Kho LevelDB là dữ liệu phụ trợ, không thay thế tin nhắn.