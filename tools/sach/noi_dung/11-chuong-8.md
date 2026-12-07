# 8. LevelDB và lưu trữ web: phần dữ liệu bị bỏ quên

Tin nhắn Zalo nằm trong SQLite. Nhưng bên cạnh đó, Zalo còn dùng LevelDB cho những thứ khác — và những thứ ấy đôi khi trả lời được những câu hỏi mà SQLite không trả lời được.

## 8.1 Hai loại LevelDB trong một điện thoại

```py zalo_analyzer/core/evidence/web_storage.py 1-19
^ Docstring của module thu kho LevelDB: hai loại kho, và ranh giới rõ ràng với dữ liệu tin nhắn

Đoạn docstring trên chứa toàn bộ triết lý của chương này, đáng đọc hai lần: dữ liệu LevelDB **không phải** bảng tin nhắn, nhưng "hay chứa khoá nối tới hội thoại và bản ghi cũ chưa bị compaction". Đây chính xác là ngữ cảnh pháp y: một giá trị đã bị xóa khỏi LevelDB có thể vẫn còn nằm trong `*.log` vì LevelDB chỉ đánh dấu xóa bằng *tombstone* rồi compaction sau đó mới dọn thật.

## 8.2 LevelDB được tổ chức thế nào

```txt
thư mục leveldb/
  CURRENT          <- tên tệp MANIFEST đang dùng (một dòng chữ)
  MANIFEST-000123  <- lịch sử cấu hình (tệp nào, cấp nào)
  000456.log       <- write-ahead log: các thao tác MỚI NHẤT, chưa nén, chưa compaction
  000457.ldb       <- SSTable: khối dữ liệu đã sắp xếp, có thể nén Snappy
  LOCK             <- khoá thư mục
^ Thư mục LevelDB có hai loại tệp chứa dữ liệu

Hai loại tệp, hai cách đọc khác nhau, và cả hai đều cần:

- `.log` chứa các ghi **mới nhất** — chính là những gì SQLite làm với WAL.
- `.ldb`/`.sst` chứa dữ liệu **đã gộp** — chính là những gì DB chính làm sau checkpoint.

## 8.3 Đọc SSTable: footer trỏ tới index, index trỏ tới dữ liệu

```py zalo_analyzer/core/evidence/leveldb.py 149-171
^ Đọc tệp .ldb: footer 48 byte cuối → index block → các data block

Ba hằng số của định dạng này nằm ở đầu tệp: `TABLE_MAGIC = 0xDB4775248B80FB57` phải nằm ở 8 byte cuối tệp (vị trí 40 trong footer 48 byte) — nếu không khớp thì tệp không phải SSTable. `FOOTER_SIZE = 48` và `BLOCK_TRAILER = 5` (1 byte kiểu nén + 4 byte CRC) hoàn tất phần khung.

Chú ý `struct.unpack_from("<Q", footer, 40)` — đọc 8 byte tại vị trí 40 của footer theo thứ tự **little-endian** (`<`). Đây là chỗ dễ sai nhất khi tự viết bộ đọc: SQLite và LevelDB dùng big-endian ở phần lớn cấu trúc, nhưng footer của LevelDB lại little-endian.

## 8.4 Snappy không có trong thư viện chuẩn

Khối dữ liệu trong `.ldb` thường được nén Snappy. Python không có Snappy trong thư viện chuẩn, nên phần mềm tự viết bộ giải nén (`snappy_decompress`, khoảng 50 dòng). Lý do nằm trong docstring: *"để không phụ thuộc gói ngoài và chạy được trên ảnh chỉ đọc"*. Với phần mềm pháp y được đóng gói thành một tệp chạy trên máy không có mạng, đây không phải sự cầu toàn — đó là yêu cầu.

## 8.5 Đọc write-ahead log

```py zalo_analyzer/core/evidence/leveldb.py 175-202
^ Đọc .log: mỗi bản ghi 7 byte header, và một WriteBatch có thể bị chia thành nhiều mảnh

Bốn loại bản ghi (`FULL`, `FIRST`, `MIDDLE`, `LAST`) là cách LevelDB chia một WriteBatch lớn thành nhiều mảnh khi vượt khối 32 KB. Bộ đọc phải ghép chúng lại đúng thứ tự — nếu chỉ đọc `FULL`, nó sẽ bỏ mất mọi batch lớn. Đó thường là các batch ghi *hàng loạt* trạng thái, đúng loại dữ liệu pháp y cần nhất.

`_batch` sau đó tách WriteBatch thành từng thao tác put/delete kèm sequence number, để biết bản ghi nào **mới hơn**:

```py zalo_analyzer/core/evidence/leveldb.py 235-259
^ lớp Record: mọi mục đều mang nguồn và số thứ tự để so mới/cũ

`deleted=True` khi giá trị là `None` — đó là tombstone. Tombstone mới hơn dữ liệu có nghĩa là mục đã bị xóa; nhưng *giá trị cũ* vẫn có thể nằm ở một `.ldb` khác. Đây là lý do phải đọc mọi tệp rồi mới gộp, chứ không dừng ở tệp đầu tiên tìm thấy khoá.

## 8.6 Local Storage của Chromium: khoá bị ghép

Trong `Local Storage/leveldb`, mỗi mục là một cặp (origin, tên khoá) đã bị *ghép* thành một khoá duy nhất:

```py zalo_analyzer/core/evidence/leveldb.py 266-298
^ Tách khoá `_<origin>\x00<tên>` và giải giá trị theo tiền tố UTF-16/UTF-8

Hai hàm này tưởng nhỏ nhưng quyết định dữ liệu có hiển thị được không. Chromium mã hóa giá trị bằng UTF-16LE khi script dùng chuỗi dài, UTF-8 khi không, và đánh dấu bằng byte đầu. Không xử lý đúng, mọi giá trị sẽ hiện ra như `"a\x00b\x00c\x00"`.

## 8.7 Không bao giờ hiển thị token như tin nhắn

```py zalo_analyzer/core/evidence/leveldb.py 317-332
^ Phân loại nhanh để lọc: token, json, url, text, empty

Đây là một quyết định đạo đức được mã hóa thành hàm. Kho Local Storage chứa **token phiên đăng nhập**. Nếu giao diện hiển thị chúng như dữ liệu bình thường, bất kỳ ai xem báo cáo cũng có thể chiếm tài khoản của chủ thiết bị. Vì vậy:

- Tên khoá chỉ là *gợi ý*; giá trị phải trông như chuỗi xác thực (`_credential_like`) thì mới xếp loại `token`.
- Kết quả LevelDB được trình bày ở một trang riêng trên giao diện, không trộn vào bảng tin nhắn.
- Mỗi bản ghi đều giữ `source` (tệp nguồn) để truy vết, và `seq` để so mới cũ.

> Đây cũng là lý do `classify` kiểm tra cả giá trị chứ không chỉ tên khoá: một khoá tên `CleanSession...cleanTs` (mốc thời gian plist) sẽ bị báo nhầm là token nếu chỉ dựa vào tên — chính là lỗi mà docstring ghi lại.

## 8.8 Giới hạn có chủ đích

Hai giới hạn được ghi rõ trong docstring, và cả hai đều nhằm tránh kết luận thiếu căn cứ:

1. **Bỏ qua CRC** — tệp bằng chứng có thể hỏng một phần. Kiểm tra CRC và dừng lại sẽ mất toàn bộ phần còn nguyên; bỏ qua thì đọc được phần đúng và ghi nhận nguồn. Đây là lựa chọn đánh đổi được ghi lại, không phải sơ suất.
2. **Không giải mã IndexedDB `.blob`** và **không đọc `.localstorage`** (SQLite của WebKit) — hai loại này chỉ được *ghi nhận để báo cáo*, không diễn giải. Một báo cáo nói "có kho IndexedDB, chưa đọc" trung thực hơn một báo cáo im lặng.

## 8.9 Tóm tắt chương

- Zalo để dữ liệu phụ trợ trong LevelDB: lưu trữ web (WebView) và kho KV của ứng dụng.
- `.log` chứa ghi mới nhất (kể cả tombstone); `.ldb` chứa dữ liệu đã gộp, có thể nén Snappy.
- Bộ đọc tự viết cả hai định dạng để không phụ thuộc gói ngoài.
- Dữ liệu LevelDB là bằng chứng *tham khảo*, luôn kèm tệp nguồn; token không bao giờ được hiển thị như tin nhắn.