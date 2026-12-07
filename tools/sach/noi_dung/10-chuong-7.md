# 7. Ý nghĩa các cột, trạng thái phục hồi và BinNet

Ba nền tảng đã có một mô hình chung: `Message`. Chương này giải thích ý nghĩa từng trường, vì sao có ba trường chỉ dành cho bản ghi phục hồi, và đi sâu vào cột bí ẩn nhất của Zalo — `BinNet`.

## 7.1 Từng trường của `Message` có nghĩa gì

| Trường | Kiểu | Ý nghĩa | Ghi chú pháp y |
|---|---|---|---|
| `sender_id` | số | UID người gửi | Bằng `account_id` là tin của chủ máy |
| `conversation_id` | số | ID đối tác (chat 1-1) hoặc ID nhóm | Lấy từ tên tệp hoặc từ cặp gửi/nhận |
| `receiver_id` | số | Người/nhóm nhận thực tế | Suy ra khi nguồn không có cột này |
| `timestamp_ms` | số | Mili-giây kể từ epoch, luôn UTC | `None` nếu nguồn không có hoặc sai kiểu |
| `content` | chuỗi | Nội dung văn bản | Rỗng với tin chỉ có ảnh/tệp |
| `local_path` | chuỗi | Đường dẫn tệp đính kèm trên máy | Dùng để đối chiếu với ảnh |
| `binnet` | chuỗi | BinNet đã giải thành văn bản đọc được | Cột hiển thị chính |
| `binnet_detail` | chuỗi | Tham số kỹ thuật của BinNet | Tách riêng để cột chính không nhiễu |
| `binnet_raw` | bytes | BinNet gốc | Để kiểm tra lại khi nghi ngờ |
| `metadata` | chuỗi | Payload JSON của Zalo PC/iOS | Cuộc gọi, nhãn dán, liên kết |
| `source_file` | chuỗi | Tệp DB nguồn, tương đối | Truy vết trong báo cáo |
| `account_id` | số | Chủ tài khoản của dữ liệu | Một ảnh có thể có nhiều tài khoản |
| `status` | chuỗi | Trạng thái phục hồi | Rỗng = dòng đang sống |
| `origin` | chuỗi | Nơi tìm thấy bản ghi phục hồi | Ví dụ "WAL khung 1234" |
| `note` | chuỗi | Lời giải thích cho bản ghi phục hồi | Viết cho người đọc, không phải máy |
^ Ý nghĩa từng trường của mô hình Message

## 7.2 Thời gian: vì sao luôn là mili-giây UTC

Dữ liệu gốc lưu thời gian theo ít nhất ba cách: mili-giây (Android, Zalo PC), giây (một số bản Zalo PC), và đôi khi là chuỗi. Phần mềm chuẩn hóa tất cả về **mili-giây UTC**, và chỉ đổi sang giờ Việt Nam khi hiển thị hoặc xuất.

```py zalo_analyzer/core/platforms/desktop.py 344-348
^ Chuẩn hóa thời gian: giá trị dưới 10^11 chắc chắn là giây, nhân 1000

Ngưỡng `100_000_000_000` không phải con số tùy tiện: 10¹¹ mili-giây là năm 1973, còn 10¹¹ giây là năm 5138. Không có tin nhắn Zalo nào trước 1973, nên giá trị nhỏ hơn ngưỡng ấy gần như chắc chắn là giây. Đây là một *heuristic* — nó đúng với mọi mốc thời gian thực tế, và nếu sai thì sai theo hướng an toàn.

Múi giờ mặc định là +7 (Việt Nam) trong `DEFAULT_TZ_HOURS`, đổi được trên giao diện. Nhưng **dữ liệu lưu trong hồ sơ luôn là UTC** — đây là quy tắc không thương lượng, vì một hồ sơ đọc lại sau này phải cho cùng kết quả dù máy đổi múi giờ.

## 7.3 Ba trạng thái phục hồi và căn cứ của chúng

Đây là phần tinh tế nhất về mặt pháp y trong toàn bộ phần mềm. Ba trạng thái, và mỗi trạng thái phải nêu được **điều quan sát được** làm căn cứ:

```py zalo_analyzer/core/recovery/labels.py 1-21
^ Docstring của labels.py: ba trạng thái, căn cứ, và một sai lầm đã từng mắc

Đọc kỹ dòng 3–5: *đã từng gắn nhầm "Đã bị xóa" cho dòng có `status = 3, cmd = 12500` — những tin này vẫn hiển thị bình thường trong ứng dụng Zalo*. Đây là bài học thật, và là lý do chương này tồn tại. Một bản ghi phục hồi không được gán nhãn theo *tên cột* ("cột `Status` nên chắc là trạng thái gửi"), mà chỉ theo *quan hệ với dữ liệu hiện hành*:

| Trạng thái | Căn cứ | Cách kiểm chứng độc lập |
|---|---|---|
| Đã bị xóa | rowid không còn trong bảng hiện hành | Mở DB, tìm rowid đó: không có |
| Đã bị sửa/thu hồi | cùng rowid còn, cột nội dung khác | So `content` với dòng hiện tại |
| Đổi thuộc tính | cùng rowid, nội dung y nguyên, cột khác đổi | Ghi chú nêu đúng cột và giá trị trước/sau |
^ Ba trạng thái phục hồi và cách kiểm chứng

Ba nhãn cũ "Đã gửi", "Đã xem" đã bị bỏ hẳn khỏi từ vựng, vì chúng chỉ suy ra từ tên cột và người đọc không kiểm chứng được. Hồ sơ tạo bằng phiên bản cũ vẫn mở được: `normalize()` quy chúng về "Đổi thuộc tính" khi hiển thị.

## 7.4 BinNet là gì

Cột `BinNet` khai báo kiểu BLOB và chứa siêu dữ liệu của tin nhắn: loại tin, tham số kỹ thuật, đôi khi cả URL và ảnh base64. Định dạng là TLV (tag – length – value) big-endian, hai cấp:

```txt
[section_id:4][section_len:4] { [tag:4][len:4][value:len] }*
^ Cấu trúc TLV của BinNet (mỗi số 4 byte, big-endian)

Minh họa một blob giả định (các byte ở đây chỉ để thấy hình dạng, không phải dữ liệu thật):

```txt
00 00 00 01 | 00 00 00 1A    section 1, dài 26 byte
  00 00 00 02 | 00 00 00 12  tag 2, dài 18 byte: "recommened.calltime"
  00 00 00 03 | 00 00 00 04  tag 3, dài 4 byte: số 151 (giây)
^ Một section BinNet đọc theo cấu trúc TLV

Vì blob có thể hỏng, không đúng TLV, hoặc chứa phần không phải TLV (ảnh base64, JSON thô), bộ đọc xử lý theo hai lớp:

```py zalo_analyzer/core/parsers/binnet.py 187-209
^ Tách section; section nào không phải TLV thì giữ nguyên ở .raw thay vì làm hỏng cả blob

## 7.5 Làm sao biết một chuỗi là "chữ" hay "nhiễu"

Đây là bài toán khó nhất của BinNet. Khi dò một blob nhị phân, bộ quét chắc chắn tìm thấy những "chuỗi" trông như chữ nhưng thật ra là byte ngẫu nhiên. Đưa chúng vào cột hiển thị chính sẽ làm hỏng giá trị của dữ liệu. Phần mềm dùng hai lớp kiểm tra:

```py zalo_analyzer/core/parsers/binnet.py 115-130
^ is_meaningful: kiểm tra nhanh — đúng UTF-8, có chữ, đủ tỉ lệ chữ cái

```py zalo_analyzer/core/parsers/binnet.py 76-112
^ _looks_natural: kiểm tra ngôn ngữ theo tỉ lệ nguyên âm và cụm phụ âm

Hàm `_looks_natural` ra đời từ một quan sát thực nghiệm: chuỗi ngẫu nhiên có tỉ lệ nguyên âm thấp hơn nhiều so với văn bản thật (0,2–0,7), và thường có cụm phụ âm dài bất thường ("qXwzrt"). Vì vậy nó yêu cầu mọi chữ cái thuộc bảng Latin (`unicodedata.name` bắt đầu bằng `LATIN`) — điều này loại được chữ Armenia hay Cyrillic vô tình xuất hiện trong blob.

> Hai lớp kiểm tra này có chi phí: một tin nhắn thật ngắn như "ok" hay "ae" có thể bị loại khỏi BinNet, vì nó không đủ dài để đo tỉ lệ. Nhưng nội dung tin nhắn nằm ở cột `MsgContent`, không nằm ở BinNet; BinNet chỉ là siêu dữ liệu. Mất một chuỗi nhiễu quan trọng hơn nhiều so với giữ một chuỗi rác trong cột hiển thị chính.

## 7.6 Tổng hợp: nội dung chính và tham số kỹ thuật

```py zalo_analyzer/core/parsers/binnet.py 317-338
^ Hai hàm dựng hai cột: nội dung đọc được và tham số kỹ thuật

Bảng tra nhãn loại bản ghi nằm ở `KNOWN_TYPES` và cố tình ngắn:

| Loại bản ghi | Nhãn hiển thị |
|---|---|
| `recommened.calltime` | Cuộc gọi |
| `recommened.misscall` | Cuộc gọi nhỡ |
| `recommened.groupcall` | Cuộc gọi nhóm |
^ Nhãn hiển thị của các loại bản ghi đã biết

Danh sách này được "bổ sung dần khi gặp mẫu mới" (chú thích trong mã). Với loại chưa biết, phần mềm hiển thị phần chữ đọc được và để loại bản ghi trong cột tham số dưới dạng `[recommened.xyz]` — đó là dữ liệu, không phải suy đoán.

## 7.7 Vì sao phải có cột `binnet_detail`

Nếu gộp mọi thứ vào một cột, một tin nhắn có BinNet phức tạp sẽ hiện ra như dãy tham số kỹ thuật không ai đọc được. Tách hai cột cho phép: người đọc báo cáo thấy "Cuộc gọi nhỡ: 02:31", còn người kiểm tra dữ liệu mở cột tham số thấy `[recommened.misscall] duration=151 ...`. Cùng một dữ liệu, hai mức chi tiết, không mất thông tin.

## 7.8 Đọc BinNet gốc khi cần

Khi một kết luận dựa vào BinNet, phải kiểm tra được ở mức byte. Hàm `dump_binnet` in bảng cấu trúc TLV và hex của blob; nó xuất hiện trong hộp thoại chi tiết trên giao diện. Với blob hỏng, nó ghi "Không đúng cấu trúc TLV" kèm các chuỗi dò được *chưa lọc* — nhờ vậy người kiểm tra tự thấy bộ lọc đã loại gì.

## 7.9 Tóm tắt chương

- `Message` là hợp đồng chung; `status`, `origin`, `note` chỉ dùng cho bản ghi phục hồi.
- Thời gian luôn là mili-giây UTC; đổi giờ chỉ khi hiển thị.
- Nhãn phục hồi chỉ được nêu điều quan sát được; ba trạng thái có căn cứ kiểm chứng độc lập.
- BinNet là TLV; bộ đọc chịu được blob hỏng và tách "chữ có nghĩa" khỏi nhiễu.