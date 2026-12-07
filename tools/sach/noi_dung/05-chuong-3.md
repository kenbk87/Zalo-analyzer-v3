# 3. SQLite bên trong: trang, bản ghi, WAL, journal

Gần như toàn bộ dữ liệu Zalo nằm trong tệp SQLite. Thư viện `sqlite3` của Python đọc được chúng, nhưng thư viện đó chỉ cho bạn thấy *kết quả* — những dòng đang sống. Muốn hiểu vì sao dữ liệu đã xóa vẫn còn, vì sao thiếu tệp `-wal` là mất tin nhắn mới nhất, hay vì sao một bản ghi phục hồi có thể thiếu cột, phải nhìn thẳng vào định dạng tệp.

Chương này mô tả đúng phần định dạng mà phần mềm dùng: trang, bản ghi, danh sách tự do, WAL và journal. Mọi thứ ở đây đều theo tài liệu chính thức của SQLite (sqlite.org/fileformat2.html) và được kiểm chứng bằng mã trong `zalo_analyzer/core/recovery/sqlite_format.py`.

## 3.1 Một tệp SQLite gồm những gì

```txt
+-----------------------------+  offset 0
| Header 100 byte             |  'SQLite format 3\0', page size, số trang, encoding...
+-----------------------------+
| Trang 1: bảng sqlite_master |  danh mục mọi bảng/chỉ mục, nằm trong cây b-tree của chính nó
| Trang 2                     |  ...
| Trang 3                     |  ...
+-----------------------------+
^ Một tệp SQLite là dãy các trang có cùng kích thước

Kích thước trang (thường 4096 byte) nằm ở hai byte 16–17 của header; giá trị 1 là quy ước đặc biệt cho 65536 byte. Encoding (UTF-8, UTF-16LE, UTF-16BE) nằm ở bốn byte 56–59 — thông tin này quyết định cách giải mã mọi chuỗi trong tệp, và là lý do bộ phục hồi phải đọc nó trước khi đọc bất cứ bản ghi nào.

> SQLite ghi phần header bằng chính tả chữ thường: dòng đầu tệp luôn là `SQLite format 3` theo sau là một byte 0. Chỉ cần đọc 16 byte đầu là biết được đây có phải CSDL SQLite hay không — hàm `is_sqlite_file` của phần mềm làm đúng việc đó, và nó cũng là cách nhận ra một tệp `.db` thật ra là SQLCipher (khi đó header đã bị mã hóa và không khớp).

## 3.2 Trang bảng: cây b-tree

Dữ liệu của một bảng được tổ chức thành cây B, mỗi nút là một trang. Trang gốc (root page) của bảng được ghi trong `sqlite_master`. Trang lá kiểu bảng luôn có byte đầu tiên là `0x0D`:

```txt
Trang lá kiểu bảng (0x0D):
  +0   loại trang = 0x0D
  +1   offset freeblock đầu tiên
  +3   số cell
  +5   offset vùng nội dung (mọi cell nằm từ đây trở đi)
  +8   mảng con trỏ: mỗi cell 2 byte, trỏ tới vị trí cell trong trang
  ...  [vùng trống chưa cấp phát]
  ...  [cell][cell][cell]
                 [freeblock] <- vùng của bản ghi đã bị xóa
^ Bố cục trang lá kiểu bảng

Hai vùng ở cuối hình là chìa khóa của toàn bộ phần phục hồi: SQLite giải phóng một bản ghi bằng cách đưa vùng của nó vào **freeblock** (vùng giải phóng) hoặc để lại thành **vùng chưa cấp phát** giữa mảng con trỏ và vùng nội dung. Nội dung cũ chỉ bị ghi đè khi có bản ghi mới dùng lại đúng chỗ đó. Chương 12 khai thác điều này.

## 3.3 Bản ghi (record) và serial type

Mỗi cell chứa: độ dài payload (varint), rowid (varint), rồi payload. Payload là một *record* gồm header và body. Header bắt đầu bằng độ dài header, sau đó là dãy serial type — mỗi serial type cho biết kiểu và kích thước của một giá trị:

| Serial type | Ý nghĩa | Kích thước |
|---|---|---|
| 0 | NULL | 0 byte |
| 1–6 | Số nguyên có dấu, 1/2/3/4/6/8 byte | 1, 2, 3, 4, 6, 8 |
| 7 | Số thực 8 byte (IEEE 754) | 8 |
| 8, 9 | Hằng số 0 và 1 | 0 |
| 10, 11 | Dự phòng nội bộ | — |
| 12, 13 | Chuỗi/BLOB lẻ và chẵn | (n−12)/2 hoặc (n−13)/2 |
^ Bảng serial type của SQLite

Điều này giải thích một chi tiết rất thực tế: một mốc thời gian mili-giây (khoảng 1,7 × 10¹²) không vừa 4 byte nên **luôn** được lưu bằng serial type 5 (6 byte) hoặc 6 (8 byte). Bộ phục hồi dựa vào quy luật đó để *nhận diện* một bản ghi có thật: cột thời gian phải giải mã ra một số nằm trong khoảng 2008–2100.

## 3.4 Ba hàm đọc định dạng trong phần mềm

```py zalo_analyzer/core/recovery/sqlite_format.py 24-56
^ Đọc varint, kích thước và giá trị của một serial type

`read_varint` đọc số nguyên dạng biến độ dài: mỗi byte chứa 7 bit dữ liệu, bit cao nhất báo còn byte tiếp theo. Đây là cách SQLite tiết kiệm chỗ cho những số nhỏ mà vẫn biểu diễn được số lớn.

```py zalo_analyzer/core/recovery/sqlite_format.py 113-130
^ Giải mã trọn một bản ghi: header (dãy serial type) rồi body (các giá trị)

Hàm trả về hai thứ: danh sách giá trị, và vị trí kết thúc. Trả thêm vị trí là có mục đích — khi dò một vùng trống, bộ phục hồi cần biết bản ghi kết thúc ở đâu để tìm tiếp bản ghi sau.

## 3.5 Quét một trang lá — nơi phục hồi bắt đầu

```py zalo_analyzer/core/recovery/sqlite_format.py 309-350
^ Quét cell hợp lệ trước, rồi tới vùng chưa cấp phát và các freeblock

Ba nhánh trong hàm trên tương ứng ba loại bằng chứng khác nhau, và chúng **không** có cùng độ tin cậy:

1. `cell`: bản ghi đang nằm trong mảng con trỏ — đây là dòng *đang sống*, đọc được chính xác.
2. `unallocated`: vùng giữa cuối mảng con trỏ và vùng nội dung. Nội dung cũ có thể còn, nhưng phần đầu trang đã bị ghi đè nên bản ghi dò được có thể thiếu cột.
3. `freeblock`: vùng đã giải phóng của bản ghi bị xóa hoặc bị sửa. Đây là nguồn chính của dữ liệu đã xóa, nhưng cũng dễ sinh bản ghi "gần giống".

Đó là lý do hàm `TableSpec.plausible` tồn tại: mọi bản ghi dò được phải vượt qua phép kiểm tra độ hợp lý (số cột, mốc thời gian, khóa dương) trước khi được coi là dữ liệu.

## 3.6 Trang đã trả về danh sách tự do

Khi xóa nhiều dòng, SQLite có thể trả cả trang về *freelist* — danh sách các trang không còn dùng. Byte đầu của mỗi trang trên freelist bị ghi đè bằng con trỏ trang kế tiếp (4 byte), nhưng phần còn lại của trang giữ nguyên dữ liệu cũ. Vì thế bộ phục hồi phải dò phần còn lại thay vì đọc trang đó như một trang lá bình thường. Chương 12 quay lại chi tiết này.

## 3.7 WAL — nhật ký ghi trước

Khi bật chế độ WAL (Zalo bật), mỗi thay đổi được ghi vào tệp `<db>-wal` trước, rồi mới gộp vào DB chính sau đó. Tệp WAL gồm header 32 byte và các *khung* (frame), mỗi khung chở một trang 4096 byte kèm số thứ tự và checksum:

```txt
Header WAL (32 byte): magic, version, page size, checkpoint sequence, salt, checksum
Khung 1: [số trang][thế hệ][commit?][salt][checksum] + 4096 byte nội dung trang
Khung 2: ...
Khung N: [commit]  <- chỉ khi gặp khung commit, các khung trước mới là giao dịch hoàn chỉnh
^ Bố cục tệp WAL

Ba loại bằng chứng trong WAL mà chương 12 khai thác:

- Khung của giao dịch **đã commit**: dữ liệu mới nhất chưa kịp gộp vào DB chính.
- Khung của giao dịch **chưa commit**: dữ liệu ứng dụng đã ghi nhưng chưa xác nhận.
- Khung **thế hệ trước** còn sót: nội dung của trang ở lần ghi trước, khi ứng dụng ghi lại cùng trang đó.

## 3.8 Journal rollback — nơi giữ bản CŨ

Ở chế độ journal cổ điển, trước khi sửa một trang, SQLite chép nguyên trạng trang đó vào `<db>-journal`. Nói cách khác, journal chứa **bản cũ** của dữ liệu — đúng thứ cần để phục hồi một tin nhắn đã bị sửa hoặc xóa. Vì journal không mang cấu trúc b-tree, bộ phục hồi phải dò bản ghi bên trong các trang của nó.

> Đây là lý do bộ đọc SQLite **không** chép tệp `-journal` vào bản sao làm việc. Nếu chép, SQLite sẽ tự rollback: DB trở về trạng thái trước khi xóa, và phần phục hồi từ journal chẳng còn gì để tìm. Chú thích trong `sqlite_reader.py` ghi rõ điều này.

## 3.9 Đọc mà không làm hỏng vật chứng

```py zalo_analyzer/core/db/sqlite_reader.py 62-90
^ Không có sidecar thì mở chỉ-đọc immutable; có sidecar thì làm việc trên bản sao

Ba quyết định trong đoạn này rất đáng học:

1. `mode=ro&immutable=1` báo cho SQLite biết tệp sẽ không thay đổi. Nó không tạo tệp tạm, không giữ khóa, không ghi gì. Nhanh và tuyệt đối an toàn.
2. Có `-wal` thì phải sao chép sang thư mục tạm, vì SQLite cần đọc được cả hai tệp cùng lúc — và bản sao cho phép áp dụng WAL mà tệp gốc vẫn nguyên.
3. `conn.text_factory = _decode` đổi cách giải mã chuỗi: thay vì ném lỗi khi gặp UTF-8 hỏng, nó thay bằng ký tự thay thế. Dữ liệu pháp y thường có chuỗi hỏng, và một chuỗi hỏng không được phép làm hỏng cả lần phân tích.

## 3.10 Bài thực hành nhỏ

Bạn có thể tự kiểm chứng phần lý thuyết trên bằng vài dòng Python (chạy trong thư mục dự án, với `myenv`):

```txt
from pathlib import Path
raw = Path("duong/dan/den/chat.db").read_bytes()
print(raw[:16])                        # b'SQLite format 3\x00'
size = int.from_bytes(raw[16:18], "big")
print(65536 if size == 1 else size)    # kích thước trang
print(raw[56:60])                      # 1 = UTF-8, 2 = UTF-16LE, 3 = UTF-16BE
^ Kiểm tra header SQLite bằng thư viện chuẩn

Ba dòng này là toàn bộ những gì cần để biết một tệp có phải SQLite, trang bao nhiêu byte, và chuỗi được mã hóa kiểu gì — trước khi dùng bất kỳ công cụ nào.