# 11. Mã hóa của Zalo PC: SQLCipher và khóa UIN

Chương 6 nói về dữ liệu Zalo PC sau khi đã giải mã. Chương này nói về chính việc giải mã — phần khó nhất về mặt mật mã, và cũng là phần cần thận trọng nhất về mặt pháp lý.

## 11.1 Tham số của SQLCipher 4

```py zalo_analyzer/core/evidence/sqlcipher.py 1-15
^ Bốn đặc điểm của định dạng SQLCipher mà Zalo PC dùng

Bốn thông số đó là toàn bộ công thức giải mã, và cả bốn đều cần đúng:

| Thông số | Giá trị | Nằm ở đâu |
|---|---|---|
| KDF | PBKDF2-HMAC-SHA512 | 256.000 vòng |
| Muối | 16 byte | 16 byte đầu của trang 1 |
| Mã hóa thân trang | AES-256-CBC | IV 16 byte, cuối trang |
| Toàn vẹn | HMAC-SHA512, 64 byte | cuối trang |
^ Tham số SQLCipher 4 dùng cho mọi DB hội thoại Zalo PC

Mỗi trang 4096 byte vì vậy được chia thành: `[thân trang mã hóa][IV 16][HMAC 64]` = 4096, với 80 byte dự phòng (`SQLCIPHER_RESERVE`). Tổng dự phòng 80 byte = 16 + 64.

## 11.2 Sinh khóa từ UIN

```py zalo_analyzer/core/evidence/sqlcipher.py 68-77
^ Hai khóa: khóa AES từ passphrase, và khóa HMAC từ khóa AES

Ba chi tiết quan trọng ở đây:

1. `mac_salt = bytes(b ^ 0x3A for b in salt)` — khóa HMAC **không** dùng cùng muối với khóa mã hóa, mà dùng muối đã XOR với `0x3A`. Đây là quy ước của SQLCipher 4; dùng lẫn muối sẽ ra khóa sai và mọi trang bị báo hỏng.
2. Khóa HMAC được sinh từ *khóa AES* (không phải từ passphrase), với chỉ 2 vòng PBKDF2.
3. `dklen=32` — khóa AES 256 bit.

> PBKDF2 với 256.000 vòng mất khoảng 0,2 giây mỗi lần thử. Điều này có ảnh hưởng trực tiếp tới chiến lược dò khóa ở mục 11.4.

## 11.3 Giải mã một trang

```py zalo_analyzer/core/evidence/sqlcipher.py 93-105
^ Giải mã một trang: kiểm HMAC trước, chỉ giải mã khi toàn vẹn

Thứ tự quan trọng: **kiểm HMAC trước, giải mã sau**. Hai lợi ích cùng lúc: một, không bao giờ trả về dữ liệu đã bị hỏng mà không ai biết; hai, HMAC trở thành **phép thử khóa** — khóa sai thì HMAC không khớp và hàm ném lỗi ngay, không cần đoán.

Trang 1 đặc biệt: nó chứa muối ở 16 byte đầu của tệp, nên khi giải mã phải bỏ 16 byte đó đi, và sau khi giải mã phải **ghép lại** header SQLite chuẩn `"SQLite format 3\x00"`. Kết quả: một tệp SQLite bình thường mà mọi công cụ khác đọc được.

```py zalo_analyzer/core/evidence/sqlcipher.py 120-125
^ Kiểm tra header sau giải mã: sai khóa, sai trang, hoặc sai kích thước trang

## 11.4 UIN — khóa nằm ở đâu, và tìm thế nào

```py zalo_analyzer/core/evidence/desktop_key.py 1-13
^ Dò khóa UIN: câu trả lời ngắn gọn về toàn bộ bài toán

Hai câu trong docstring đó là toàn bộ giá trị thực tiễn:

- *"không thể tính từ UID, số điện thoại hay mật khẩu"* — không có cách nào suy ra. Nếu không tìm được, không có đường vòng.
- *"Chỉ khóa đúng mới qua được kiểm tra toàn vẹn nên kết quả không phải đoán"* — đây là lý do cách làm này **đúng** về mặt pháp y. Không phải "khớp mẫu", không phải "có vẻ đúng": HMAC của trang 1 phải khớp, hoặc không được gì.

Quy trình:

1. Quét mọi luồng dữ liệu nghi vấn (nhật ký, LevelDB, `pagefile.sys`, `hiberfil.sys`, ảnh RAM) tìm chuỗi 32 ký tự hex — cả ASCII và UTF-16LE.
2. Ưu tiên ứng viên nằm gần từ khóa gợi ý (`uin`, `dkey`, `cipher`, `zalo`, `secret`) trong cửa sổ 96 byte.
3. Giải mã trang 1 của một DB *thật* bằng từng ứng viên; dừng khi HMAC khớp.

Hai hằng số nói lên mức độ kỹ thuật của bước này:

| Hằng số | Giá trị | Ý nghĩa |
|---|---|---|
| `MAX_VERIFY` | 200.000 | Trần số khóa thử (mỗi khóa ~0,2 s) |
| `_MAX_WORKERS` | 12 | Thử song song theo nhân CPU |
| `_VERIFY_BATCH` | 32 | Thử từng lô nhỏ ngay trong lúc quét |
| `_SCAN_REPORT` | 64 MB | Báo tiến độ sau mỗi 64 MB |
^ Giới hạn và tham số của bước dò khóa

Dòng `_MAX_WORKERS = 12` kèm chú thích *"PBKDF2 nhả GIL nên chạy song song thật"* là một ví dụ tốt về hiểu giới hạn của Python: khác với quét chuỗi, phần dò khóa có thể dùng đa luồng **thật** vì PBKDF2 được viết bằng C và giải phóng GIL trong khi tính. Chính vì vậy nó được tách khỏi cơ chế giới hạn luồng chung của phần mềm (chương 18).

`_VERIFY_BATCH = 32` là một tinh chỉnh thực tiễn: thay vì quét xong cả ảnh RAM rồi mới thử khóa, ứng viên được thử ngay theo từng lô 32. Với ảnh RAM vài GB, khóa đúng lộ ra sớm hàng phút.

```py zalo_analyzer/core/evidence/desktop_key.py 33-46
^ Mẫu chuỗi 32 hex dạng hẹp và dạng rộng (UTF-16LE), cùng cửa sổ 96 byte quanh từ khóa gợi ý

## 11.5 WAL và journal cũng bị mã hóa

Đây là phần mà nhiều công cụ bỏ sót, và nó ảnh hưởng trực tiếp tới khả năng phục hồi:

```py zalo_analyzer/core/evidence/sqlcipher.py 12-14
^ WAL mã hóa cả trang; journal thì là trang thường

Nếu bỏ qua `-wal`, phần lớn tin nhắn gần nhất (kể cả tin đã bị xóa khỏi DB chính nhưng còn trong WAL) sẽ không được đọc. `prepare_plain` xử lý cả hai:

```py zalo_analyzer/core/evidence/sqlcipher.py 336-341
^ Chuẩn bị bản đọc được: DB chính, WAL từng khung, journal chuẩn hóa

WAL được giải mã từng khung và **tính lại checksum**, nên khi mở tệp `dst`, chính SQLite phát lại giao dịch đã commit. Đây là cách làm chặt chẽ nhất: không tự viết bộ phát lại WAL mà để SQLite — thư viện đã được kiểm chứng — làm điều đó.

## 11.6 Bảo vệ khóa: nguyên tắc không thương lượng

UIN mở được toàn bộ tài khoản Zalo. Vì vậy phần mềm đối xử với nó như một bí mật đang sống, không phải một trường dữ liệu:

- Khóa **chỉ** được truyền qua tham số của hàm, không qua biến môi trường, không qua tệp cấu hình.
- Không ghi vào log, không ghi vào case DB, không hiện lại trên giao diện.
- Mọi thao tác đọc chạy trên **bản sao**; tệp vật chứng không bao giờ bị mở để ghi.
- Khi đóng gói ảnh, tệp `.db` được xử lý như dữ liệu nhạy cảm.

> Câu hỏi pháp lý luôn đi kèm câu hỏi kỹ thuật: ai có quyền cung cấp khóa, và việc dùng khóa có nằm trong phạm vi được phép không. Phần mềm chỉ *nhận* khóa, không tự sinh, không gửi khóa đi đâu, không đánh cắp khóa từ ứng dụng đang chạy.

## 11.7 Tóm tắt chương

- SQLCipher 4: PBKDF2-SHA512/256.000 vòng, AES-256-CBC, HMAC-SHA512, dự phòng 80 byte mỗi trang.
- Kiểm HMAC trước khi giải mã: vừa bảo đảm toàn vẹn, vừa là phép thử khóa.
- Khóa UIN chỉ tìm được ở dữ liệu sót lại; HMAC trang 1 là căn cứ xác minh, không phải "khớp mẫu".
- WAL và journal cũng cần giải mã; WAL được giải mã từng khung rồi để SQLite phát lại.