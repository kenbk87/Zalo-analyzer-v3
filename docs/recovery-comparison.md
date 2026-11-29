# So sánh khả năng phục hồi với ba công cụ mã nguồn mở

Tài liệu này ghi lại kết quả đọc mã nguồn (không chạy trên cùng một ảnh thiết bị) của:

- [SQLeuth](https://github.com/ForensicatorFiles/SQLeuth.git) - `SQLeuth.py`
- [bring2lite](https://github.com/bring2lite/bring2lite.git) - `bring2lite/classes/{sqlite_parser,journal_parser,WAL_parser,potentially_parser}.py`
- [SQLite-Deleted-Records-Parser](https://github.com/kenbk87/SQLite-Deleted-Records-Parser.git) - `sqlparse_v1.3.py`

## Bảng so sánh

| Tiêu chí | Zalo Analyzer 3.0 (công cụ này) | SQLeuth | bring2lite | SQLite-Deleted-Records-Parser |
|---|---|---|---|---|
| Trang lá hiện hành | Có, giải mã cell + overflow | Có | Có | Có (chỉ trang flag 13) |
| Freeblock / vùng chưa cấp phát | Có, có kiểm tra schema | Có, dò 3 mức | Có | Có, in chuỗi |
| WAL | Mọi khung (commit, chưa commit, khung cũ/salt cũ), kiểm tra checksum | Mọi khung, kể cả bản đã bị thay thế | Có, khử trùng theo hash trang | Không |
| Rollback journal | Có (header, checksum, bản ghi trang) | Không | Có | Không |
| Freelist | Đi chuỗi trang thân + dò phần còn lại | Đi chuỗi, phục hồi trang đã trả tự do | Có | Không |
| Suy luận bảng nguồn | Dựa trên schema Zalo đã biết + PRAGMA | Có, theo số cột/affinity/khoảng giá trị | Không | Không |
| Đối chiếu với dữ liệu hiện hành | Có: khử trùng + phân loại xóa/sửa + cột đã đổi | Không | Không | Không |
| Bảng không có cột thời gian | Có (dùng cột khóa uid) | Có | Có | Có (không cần schema) |
| Đầu ra | GUI, case DB, Excel/CSV/JSON, báo cáo | HTML/CSV | CSV/XML/JSON từng trang | TSV |
| Tích hợp quy trình giám định | Có (hash ảnh, audit log, xuất kèm đính kèm) | Không | Không | Không |

## Điểm đáng học của từng công cụ

**SQLeuth**

- Đi theo danh sách freelist và phục hồi trang đã trả tự do theo ba mức: trang còn nguyên cấu trúc lá, rồi freeblock, rồi dò chuỗi.
- Đọc cả `-shm` để tham chiếu wal-index (best effort).
- Suy luận bảng nguồn của một trang bị mất schema bằng số cột, affinity và khoảng giá trị hợp lý, kèm độ tin cậy.
- Hạn chế: không đọc rollback journal; không đối chiếu với dòng còn sống nên kết quả có thể trùng với dữ liệu hiện hành.

**bring2lite**

- Tách riêng bộ đọc DB, WAL và journal; có khử trùng trang WAL theo hash.
- Xuất riêng từng trang và từng vùng (freeblock, unallocated, freelist) nên dễ đối chiếu thủ công.
- Hạn chế: mã cũ, nhiều chỗ giả định schema; không phân loại xóa/sửa và không đối chiếu dòng hiện hành.

**SQLite-Deleted-Records-Parser**

- Rất gọn: chỉ quét trang có cờ b-tree 13, in vùng chưa cấp phát và freeblock, tùy chọn in chuỗi từ trang không phải lá.
- Không cần schema nên chạy được trên DB hỏng hoặc chưa rõ bảng.
- Hạn chế: không WAL/journal, không rowid, không phân biệt bảng, đầu ra chỉ là chuỗi/TSV.

## Những gì đã áp dụng vào công cụ này

1. **Đọc rollback journal** (`core/recovery/journal.py`): kiểm tra magic, kích thước trang, sector, `nRec`, checksum từng bản ghi; quét cả bản ghi checksum sai (ghi dở dang).
2. **Không để SQLite tự rollback journal khi đọc dòng hiện hành**: `SQLiteSource` sao chép DB nhưng bỏ `-journal`, nhờ vậy bản cũ trong journal vẫn còn để đối chiếu.
3. **Đi chuỗi freelist**: đọc trang thân từ header offset 32/36, dò phần còn lại của trang thân (8 + 4 x số lá) - phần này thường còn cell cũ.
4. **Phục hồi bảng không có cột thời gian**: `TableSpec.ts_index = None`, dùng `key_index` (uid) và yêu cầu uid giải mã ra số dương.
5. **Dò số điện thoại theo schema thực tế** thay vì danh sách bảng cố định: cột theo từ khóa, giá trị đúng dạng số trong bảng danh bạ, JSON lồng trong metadata, `.bin` bọc `data`, và CSDL danh bạ phụ.
6. **Vẫn giữ ưu điểm riêng**: khử trùng theo nội dung, phân loại `deleted`/`modified`, liệt kê cột đã đổi, nhãn "đã gửi/đã xem/thu hồi", xuất Excel/CSV/JSON và case DB.

## Khác biệt còn lại

- Chưa dò chuỗi thô từ mọi trang (cách của SQLeuth/kenbk87) để tìm mảnh nội dung khi header cell đã mất hoàn toàn.
- Chưa suy luận bảng nguồn cho trang mồ côi bằng affinity/khoảng giá trị như SQLeuth.
- Bản ghi dò từ freeblock không có rowid; với bảng danh bạ, freeblock bị ghi đè 4 byte đầu nên chỉ nhận bản ghi còn nguyên header để tránh ghép lệch cột.
- Kết quả vẫn là *ứng viên phục hồi*: cần kiểm chứng độc lập trước khi dùng làm chứng cứ.