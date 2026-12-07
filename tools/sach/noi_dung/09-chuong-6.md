# 6. Zalo PC: ZaloData, SQLCipher và cột message bị XOR

Zalo PC là nền tảng khó nhất trong ba nền tảng, và khó vì ba lý do xếp chồng lên nhau. Thứ nhất, toàn bộ tệp `.db` được mã hóa bằng SQLCipher. Thứ hai, tên cột thay đổi theo phiên bản Zalo. Thứ ba, nội dung tin nhắn còn bị XOR thêm một lớp bằng chính khóa giải mã, và không phải tin nào cũng là văn bản thuần — nhiều tin là JSON mô tả cuộc gọi, nhãn dán, liên kết.

Chương này nói về cấu trúc sau khi đã giải mã. Kỹ thuật giải mã SQLCipher nằm ở chương 11.

## 6.1 Bố cục ZaloData

```py zalo_analyzer/core/platforms/desktop.py 1-13
^ Docstring của bộ đọc Zalo PC: cấu trúc thư mục, mã hóa, và nguyên tắc xử lý khóa

Ba câu quan trọng trong docstring đó, đáng đọc lại đến từng chữ: cấu trúc thư mục *đã được kiểm chứng* trên bản Zalo PC hiện hành; DB được giải mã **trên bản sao trong thư mục tạm**, không đụng vật chứng; và khóa UIN là bí mật mở được toàn bộ tài khoản nên **chỉ nhận qua tham số, không ghi log, không lưu vào case DB**.

## 6.2 Tên cột không ổn định — và cách đối phó

```py zalo_analyzer/core/platforms/desktop.py 34-50
^ Danh sách tên cột ứng viên, xếp theo thứ tự ưu tiên

Thay vì tìm đúng một tên cột, bộ đọc thử một danh sách. Hai điểm cần chú ý:

- `_TS_COLUMNS` xếp `sendDttm`, `localDttm`, `serverTime` trước `originTs` — vì bản Zalo hiện hành dùng ba tên đầu, còn `originTs` tuy có trong bảng nhưng phần lớn bản ghi để trống. Đây là kiến thức chỉ có được từ dữ liệu thật.
- `_RECALL_NOTICE` là chuỗi Zalo tự ghi khi có người thu hồi tin. Nội dung gốc bị xóa khỏi CSDL, chỉ còn dòng thông báo này.

Việc so khớp không phân biệt hoa thường và bỏ mọi ký tự không phải chữ/số:

```py zalo_analyzer/core/platforms/desktop.py 53-54
^ Chuẩn hóa tên cột về chữ thường, chỉ giữ a-z0-9

`re.sub(r"[^a-z0-9]", "", ...)` biến `sendDttm`, `send_dttm` và `send-dttm` về cùng một chuỗi `senddttm`. Nhờ đó `_pick_column` chỉ cần so sánh chuỗi đã chuẩn hóa:

```py zalo_analyzer/core/platforms/desktop.py 330-341
^ Hai vòng: khớp chính xác trước, rồi khớp theo tiền tố/hậu tố

## 6.3 Chọn bảng tin nhắn — bài toán xếp hạng

Một DB Zalo PC có thể có nhiều bảng cùng chứa một cột nội dung. Bảng nào là bảng tin nhắn thật? Bộ đọc chấm điểm từng ứng viên:

```py zalo_analyzer/core/platforms/desktop.py 655-682
^ Mỗi bảng được 10 điểm nền, cộng điểm theo cột tìm được và theo tên bảng

Cách chấm điểm này thay cho việc đoán tên bảng cố định. Nếu Zalo đổi tên bảng ở một phiên bản, bảng mới vẫn thắng vì nó có cột thời gian, cột người gửi, cột người nhận và chữ "message" trong tên. Nếu hai bảng hòa điểm, bảng xuất hiện trước trong danh sách được chọn — hành vi ổn định, dù không phải lúc nào cũng đúng.

## 6.4 Lớp XOR — vì sao nội dung tin nhắn không đọc được ngay

```py zalo_analyzer/core/platforms/desktop.py 118-135
^ XOR theo từng đơn vị UTF-16, không theo code point

Chi tiết "theo UTF-16" là một ví dụ rất rõ về việc đọc dữ liệu thật quan trọng đến mức nào. Zalo là ứng dụng JavaScript; chuỗi trong JavaScript là dãy đơn vị UTF-16. Một emoji (như 😀) chiếm **hai** đơn vị UTF-16. Nếu XOR theo code point (cách Python xử lý `str`), phần thứ hai của emoji bị lệch khỏi mảng khóa và cả đoạn sau biến thành ký tự lạ. Mã trên chuyển sang UTF-16LE, XOR từng cặp byte, rồi giải mã ngược.

Bước giải nội dung còn phải xử lý hai trường hợp: lớp escape JSON mà Zalo bọc thêm, và trường hợp một số bản Zalo tắt hẳn XOR.

```py zalo_analyzer/core/platforms/desktop.py 185-197
^ Giải nội dung: bỏ escape, XOR, rồi quyết định bản nào là bản đã giải

Đoạn mã này đáng đọc kỹ vì nó thể hiện một bài toán pháp y kinh điển: **làm sao biết mình đã giải đúng?** Không có "phép thử tuyệt đối" nào, nên tác giả dùng dấu hiệu có cơ sở: Zalo lưu nội dung tin nhắn luôn là JSON (`"chuỗi"`, `{...}` hoặc `[...]`), nên bản đã giải phải bắt đầu bằng `"`, `{` hoặc `[`. Nếu không, so tỉ lệ ký tự in được. Nếu XOR ra toàn ký tự rác (khi khóa sai), chuỗi giữ nguyên bản mã để người phân tích thấy rõ là chưa giải được — không bao giờ đoán bừa.

> Khóa sai không báo lỗi, mà cho ra nội dung lẫn lộn giữa chữ và ký tự rác. Hệ quả thực tế: trước khi kết luận về nội dung một tin Zalo PC, hãy kiểm tra một tin đã biết để chắc khóa đúng. Phần mềm ghi log số DB giải mã được và có cơ chế kiểm tra khóa ở `evidence/desktop_key.py`.

## 6.5 Tin nhắn không phải lúc nào cũng là chữ

Nhiều tin Zalo PC lưu dưới dạng JSON thay cho văn bản: cuộc gọi, nhãn dán, ảnh, danh thiếp, vị trí. Phần mềm nhận diện chúng bằng trường loại bản ghi:

```py zalo_analyzer/core/platforms/desktop.py 201-204
^ Các loại bản ghi đã biết của Zalo PC

Hàm `describe_payload` biến JSON đó thành (nội dung hiển thị, chi tiết cuộc gọi, JSON thô). Với một cuộc gọi, nó tạo dòng như "Cuộc gọi nhỡ: 02:31" — đọc được, và quan trọng là không bị hiển thị thành một chuỗi JSON không ai đọc được trong báo cáo.

## 6.6 Xác định người gửi, người nhận, hội thoại

Zalo PC không có sẵn "ai gửi, ai nhận". Nó có nhiều tín hiệu, và mỗi tín hiệu có trường hợp khuyết:

```py zalo_analyzer/core/platforms/desktop.py 689-728
^ Dựng Message: thử cột direction trước, rồi suy từ fromUid = 0

Ba quy tắc được mã hóa ở đây:

1. Có cột `direction` → tin đã gửi là của chủ máy, tin nhận là từ hội thoại.
2. Không có `direction` → Zalo ghi `fromUid = 0` cho tin của chính chủ máy. Số 0 không phải UID hợp lệ, nên `sender or account_id` biến nó thành chủ máy.
3. Trong nhóm, người nhận là chính nhóm (không phải một UID cá nhân).
Ba quy tắc trên giải thích vì sao cột `receiver_id` của mọi tin nhắn đều có giá trị: kể cả khi tệp gốc không lưu người nhận, nó được suy ra từ hội thoại và từ chủ tài khoản.

Chú ý `if who and sender is not None and sender != account_id: self._learned_names.setdefault(...)`: bộ đọc **học** tên người gửi từ cột `dName` đi kèm tin, nhưng không ghi đè tên đã có trong `Index.db`. Đây là nguồn tên dự phòng rất giá trị với người lạ chưa nằm trong danh bạ.

## 6.7 `Index.db` — danh bạ và nhóm

```py zalo_analyzer/core/platforms/desktop.py 512-545
^ Đọc danh bạ từ Index.db: bảng friend/friends_info và group

Bảng `group` chứa `memberIds` — danh sách thành viên. Phần mềm dùng nó để: tên nhóm, và biết những UID nào từng ở trong nhóm (một ý nghĩa thực tế: người đã rời nhóm vẫn là "đối tác" trong tin nhắn cũ).

## 6.8 Thu hồi tin và `secure_delete`

Đây là một trong những kết luận quan trọng nhất về Zalo PC, và nó là tin xấu cho người hy vọng phục hồi tin đã thu hồi:

```py zalo_analyzer/core/platforms/desktop.py 486-493
^ Phục hồi trên Zalo PC: ghi chú thẳng vào bản kê, không hứa hẹn

SQLCipher (và SQLite khi bật `secure_delete`) **ghi đè** vùng trang đã giải phóng bằng số 0 thay vì để lại dữ liệu cũ. Vì thế tin đã xóa trên Zalo PC không còn nội dung để phục hồi; dấu vết còn lại chỉ là dòng thông báo thu hồi. Phần mềm ghi đúng điều đó vào bản kê phục hồi (`coverage.note(...)`) để báo cáo không đưa ra kết luận sai.

> Điều này không có nghĩa "Zalo PC không phục hồi được gì". WAL và journal đã giải mã vẫn cho bản ghi trước lần ghi cuối (xem `_read_db_recover`), và các bảng đã DROP vẫn còn định nghĩa trong `sqlite_master` cũ. Điều không làm được là lấy lại nội dung một tin đã bị thu hồi và bị ghi đè.

## 6.9 Tóm tắt chương

- ZaloData → `Database/_production/<UIN>/Core/Message/*.db`, mỗi hội thoại một tệp, nhóm có tên `g<id>.db`.
- Tên cột thay đổi theo phiên bản: chuẩn hóa rồi so khớp danh sách ứng viên; chọn bảng bằng điểm.
- Cột `message` bị XOR với UIN theo đơn vị UTF-16, và bọc thêm escape JSON.
- Chiều tin nhắn suy từ `direction` hoặc từ `fromUid = 0`.
- Danh bạ ở `Index.db` (`friend`, `friends_info`, `group`); tên phụ học từ cột `dName`.
- `secure_delete` khiến tin thu hồi không phục hồi được nội dung — phần mềm nói rõ điều đó.