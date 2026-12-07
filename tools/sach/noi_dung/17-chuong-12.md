# 12. Khi xóa một tin nhắn: sáu nơi dữ liệu còn sống

Người dùng bấm "Xóa" và tin nhắn biến mất khỏi màn hình. Ở mức vật lý, chuyện xảy ra khác hẳn — và hiểu nó là chìa khóa của toàn bộ phần IV.

## 12.1 Đơn vị ghi của SQLite là *trang*, không phải dòng

SQLite không sửa một dòng tại chỗ. Khi một dòng bị xóa hoặc sửa, SQLite tạo **một phiên bản mới của toàn bộ trang 4096 byte** đó, rồi cấp phát một trang mới thay vì ghi đè trang cũ. Trang cũ ở lại trong tệp, trong WAL, hoặc trong journal — tùy vào việc nó đi qua đường nào.

Hệ quả: **mỗi lần sửa một dòng, cả một trang — lên tới hàng chục dòng, nhiều dòng hoàn toàn không liên quan — được sinh ra thêm một bản.** Dữ liệu "đã xóa" vì vậy không phải một mẩu nhỏ sót lại; nó là những phiên bản trang đầy đủ, chỉ khác nhau ở một ô.

## 12.2 Sáu nơi bản cũ có thể nằm

```py zalo_analyzer/core/recovery/recover.py 1-19
^ Nguyên lý phục hồi của toàn bộ phần IV, viết trong 19 dòng

Sáu nơi đó là:

| # | Nơi | Chứa gì |
|---|---|---|
| 1 | Tệp DB gốc | Trang hiện tại, gồm cả vùng trống bên trong trang |
| 2 | Khung WAL đã commit | Phiên bản trang mới nhất đã ghi, chưa checkpoint |
| 3 | Khung WAL chưa commit | Giao dịch dở dang — đáng chú ý nhất vì ứng dụng có thể đã bị tắt |
| 4 | Khung WAL cũ sau checkpoint | Phiên bản trang của *lần ghi trước* |
| 5 | Journal rollback | Bản CŨ của trang, ghi ra trước khi sửa |
| 6 | Trang freelist | Cả trang đã bị trả về danh sách trống |
^ Sáu vị trí vật lý của dữ liệu đã bị xóa khỏi tầm nhìn

## 12.3 WAL: khung cũ là mỏ vàng

```py zalo_analyzer/core/recovery/wal.py 1-9
^ Ba loại khung WAL, và vì sao khung "cũ" lại có ích

Câu quan trọng nhất là câu thứ ba của docstring: sau checkpoint, SQLite **không xóa** tệp WAL mà ghi lại từ đầu với salt mới. Các khung của lần ghi trước vẫn nằm phía sau, salt không khớp, nên SQLite bình thường bỏ qua chúng — nhưng chúng vẫn chứa phiên bản cũ của trang, tức là chứa nội dung trước khi bị sửa.

Ba loại khung:

| Loại | Điều kiện | Ý nghĩa pháp y |
|---|---|---|
| `committed` | salt + checksum đúng, trước commit cuối | Phiên bản trang đã chốt |
| `uncommitted` | salt + checksum đúng, sau commit cuối | Giao dịch dở dang; dữ liệu chưa từng hiện trên màn hình |
| `stale` | salt hoặc checksum sai | Dữ liệu của lần ghi trước — **thường là bản cũ của dòng đã sửa** |
^ Ba loại khung WAL và ý nghĩa của từng loại

> Khung `uncommitted` là loại gây tranh cãi nhất trong báo cáo. Nội dung trong đó **chưa từng được commit** — có thể là một giao dịch bị hủy. Báo cáo phải nêu rõ nguồn ("khung WAL chưa commit") để người đọc tự đánh giá, không được trình bày nó ngang hàng với một dòng đang sống.

## 12.4 Journal rollback: chống lại cả `secure_delete`

```py zalo_analyzer/core/recovery/journal.py 1-11
^ Journal: bản cũ của trang, và vì sao nó quan trọng với secure_delete

Dòng 5 của docstring là một trong những kết luận thực tiễn giá trị nhất cuốn sách này: *"kể cả khi `secure_delete` đã ghi đè vùng trống của DB hiện hành"*. Nghĩa là: một công cụ chỉ đọc DB chính sẽ kết luận "không phục hồi được", trong khi một công cụ đọc thêm `-journal` vẫn lấy được nội dung trước khi xóa.

## 12.5 Bên trong một trang: vùng giải phóng và vùng trống

Một trang lá của bảng chứa các ô (cell) xếp từ cuối trang lên. Khi một ô bị xóa, SQLite **không** dồn phần còn lại; nó ghi vào đầu ô một header nhỏ (kích thước + vị trí ô kế) và đưa ô đó vào danh sách **freeblock**. Vùng giữa các ô đã dùng và **vùng chưa cấp phát** (unallocated) ở giữa trang cũng thường còn dữ liệu cũ.

Đó là lý do vòng quét trong mã có ba chế độ đọc khác nhau cho mỗi trang:

```py zalo_analyzer/core/recovery/recover.py 275-299
^ Quét trang DB gốc: lá của bảng, kèm freeblock và freelist

Chú ý dòng 276–278: nếu WAL/journal đã cho bản ghi chính xác thì **không** dò freeblock nữa. Lý do rất thực tế: bản dò từ freeblock thiếu header nên có thể sinh ra một bản ghi "gần giống" cho cùng dòng, gây trùng lặp khó phân biệt. Ưu tiên chất lượng hơn số lượng.

Trang freelist còn có một cái bẫy riêng: trang "thân" (trunk) của danh sách bị SQLite ghi đè 8 byte đầu bằng con trỏ, nên phải dò phần còn lại chứ không đọc như trang lá bình thường.

## 12.6 Khi không còn gì: `secure_delete` và VACUUM

Ba giới hạn, và phần mềm nói thẳng về cả ba:

1. **`secure_delete = ON`** — SQLite ghi 0 lên vùng trống sau khi xóa dòng. Không còn nội dung cũ trong trang.
2. **`VACUUM`** — dựng lại toàn bộ CSDL; các trang freelist bị tái sử dụng và ghi đè.
3. **Trang đã bị ghi đè hoàn toàn** — không có phép thuật nào lấy lại.

Kết luận trung thực, trích từ chính docstring: *"nếu bật `secure_delete` VÀ không có WAL/journal, hoặc trang đã bị ghi đè hoàn toàn thì không còn gì để phục hồi"*. Đây là kết luận **phủ định có giá trị**: một báo cáo nói "đã kiểm tra sáu nguồn, không còn dữ liệu" mạnh hơn nhiều một báo cáo im lặng.

## 12.7 Bản kê phục hồi: công bố giới hạn của mình

```py zalo_analyzer/core/recovery/coverage.py 1-6
^ Mục đích của bản kê: để người kiểm định đánh giá độ tin cậy

Đoạn docstring ghi *"học từ cách iLEAPP/ALEAPP mô tả module"* — một ý tưởng đáng học: công cụ giám định nên tự mô tả năng lực của mình. Bản kê (`recovery` trong `ParseResult`) được lưu vào case DB và in vào báo cáo, gồm số trang đã quét, số khung WAL theo loại, số bản ghi phục hồi theo trạng thái, và các ghi chú cảnh báo.

## 12.8 Tóm tắt chương

- SQLite ghi theo trang: mỗi lần sửa/xóa sinh ra một phiên bản trang mới, bản cũ vẫn nằm đâu đó.
- Sáu nơi: DB gốc (kèm freeblock), WAL (3 loại khung), journal, freelist.
- WAL cũ sau checkpoint và journal rollback là hai nguồn bị bỏ sót nhiều nhất.
- `secure_delete` + `VACUUM` + ghi đè = không còn gì; phần mềm nói rõ thay vì hứa hẹn.