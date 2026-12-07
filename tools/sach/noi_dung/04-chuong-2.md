# 2. Python tối thiểu để đọc mã nguồn

Chương này không dạy Python từ đầu. Nó dạy đúng những cấu trúc mà Zalo Analyzer sử dụng, mỗi cấu trúc gắn với một đoạn mã thật trong phần mềm. Đọc xong, bạn có thể mở bất kỳ tệp nào trong gói `zalo_analyzer` và hiểu nó đang làm gì.

> Nếu bạn đã biết Python, hãy đọc phần 2.6 (dataclass), 2.7 (with) và 2.9 (generator). Ba cấu trúc này xuất hiện dày đặc trong mã và là chỗ người mới hay dừng lại lâu nhất.

## 2.1 Một tệp Python được đọc thế nào

Một tệp `.py` gồm các dòng lệnh xếp từ trên xuống. Thụt lề (4 dấu cách) không phải để cho đẹp: nó định nghĩa khối lệnh. Dòng bắt đầu bằng `#` là chú thích. Ba dấu nháy kép ở đầu tệp là *docstring* — tài liệu của mô-đun, hiển thị khi gọi `help()`. Trong dự án này docstring rất quan trọng: nó thường ghi lại **phát hiện từ dữ liệu thật**, ví dụ "cột `message` lại bị XOR với chính UIN".

## 2.2 Kiểu dữ liệu và chú thích kiểu

Python không bắt buộc khai báo kiểu, nhưng dự án này khai báo ở mọi nơi cần thiết để công cụ `mypy` kiểm tra được. Một dòng như:

```txt
def to_int(value, default: int = 0) -> int:
^ Ví dụ tối giản về chú thích kiểu

đọc là: hàm nhận tham số `value` bất kỳ, tham số `default` kiểu số nguyên (mặc định 0), trả về số nguyên. Kiểu không làm chương trình chạy khác đi, nhưng nó là tài liệu **kiểm tra được bằng máy**.

## 2.3 Chuỗi, số và giá trị rỗng

Ba kiểu xuất hiện nhiều nhất khi đọc dữ liệu pháp y: `str` (chuỗi), `int` (số nguyên), và `None` (không có giá trị). Trong SQLite, một cột trống trả về `None`; trong dữ liệu thật, một tin nhắn có thể không có thời gian — và điều đó khác hoàn toàn với thời gian bằng 0. Phần mềm giữ nguyên sự phân biệt này xuyên suốt: kiểu `int | None` xuất hiện khắp nơi trong `Message`.

## 2.4 Từ điển (dict) — nơi mọi dữ liệu danh bạ đi qua

`dict` ánh xạ khóa sang giá trị. Trong `ParseResult`, tên liên hệ được lưu là `dict[int, str]`: khóa là ID người dùng Zalo (số), giá trị là tên hiển thị. Khi dựng tin nhắn, phần mềm tra tên bằng `contacts.get(uid, "")` — nếu không có, trả về chuỗi rỗng thay vì ném lỗi.

```py zalo_analyzer/config/constants.py 96-107
^ Từ điển ánh xạ miền sao lưu Android sang thư mục thật

## 2.5 Hàm và tham số mặc định

Ba kiểu tham số cần nhận ra:

- Tham số thường: `def pick(self, full: tuple)`.
- Tham số có mặc định: `def iter_rows(db, table_name, batch: int = 2000)` — gọi `iter_rows(db, "ChatContent")` là đủ.
- Tham số chỉ theo tên (keyword-only) và tham số tùy chọn kiểu `bool | None`: dấu `*` hoặc các tham số sau `*` buộc người gọi phải viết tên, tránh nhầm thứ tự.

## 2.6 Dataclass — cách mô tả một bản ghi

Phần lớn dữ liệu trong phần mềm được mô tả bằng `@dataclass`: một cách viết ngắn để tạo lớp chỉ chứa dữ liệu. Đây là mô hình dùng chung cho cả ba nền tảng:

```py zalo_analyzer/core/models.py 17-33
^ Mô hình Message: chuẩn hóa mọi nền tảng về một kiểu duy nhất

Bốn điều cần hiểu trong đoạn này:

1. `@dataclass(slots=True)` là *decorator*. `slots=True` bảo Python cấp phát bộ nhớ cố định cho từng trường thay vì một từ điển cho mỗi đối tượng. Với hàng trăm nghìn tin nhắn, đây là khác biệt giữa chạy được và bị hệ điều hành đóng tiến trình.
2. Dòng như `sender_id: int | None` nghĩa là: có thể là số, có thể không có. Dấu `|` là phép hợp kiểu, có từ Python 3.10.
3. Các trường có giá trị mặc định (`content: str = ""`) phải đứng sau các trường không có mặc định. Đây là quy tắc của dataclass, không phải sở thích của tác giả.
4. `@property` tạo một thuộc tính tính toán — `message.timestamp_utc` trông như đọc dữ liệu, nhưng thực chất gọi hàm đổi mili-giây sang `datetime` có múi giờ UTC.

Đoạn `@dataclass(frozen=True)` (xem `Account`) thêm một tính chất khác: đối tượng không sửa được sau khi tạo. Dùng cho những thứ phải bất biến — tài khoản, nguồn tệp đính kèm.

## 2.7 `with` — khối lệnh có bước dọn dẹp

Mở một tệp hay một kết nối cơ sở dữ liệu thì phải đóng lại, kể cả khi có lỗi giữa đường. `with` bảo đảm điều đó. Lớp `SQLiteSource` là một *context manager*:

```py zalo_analyzer/core/db/sqlite_reader.py 43-58
^ Một context manager: `__enter__` khi vào khối, `__exit__` khi ra — kể cả khi có lỗi

Trong mã, cách dùng luôn là:

```txt
with SQLiteSource(path) as db:
    rows = db.query("SELECT ...")
^ Mẫu sử dụng — kết nối tự đóng khi ra khỏi khối

## 2.8 Lớp, đối tượng và `self`

`class Reporter` là một lớp; `self` là chính đối tượng đang được dùng. `self.log` là hàm gắn với đối tượng đó. Khi thấy `self._conn`, dấu gạch dưới đầu tên là quy ước: thuộc tính nội bộ, không phải phần giao diện công khai của lớp.

`Reporter` là ví dụ đẹp về một lớp chỉ giữ ba hàm callback — và cả ba đều có giá trị mặc định là hàm rỗng, nên có thể tạo `Reporter()` mà không truyền gì:

```py zalo_analyzer/core/reporter.py 9-24
^ Reporter: ba kênh báo cáo, không phụ thuộc vào giao diện đồ họa

## 2.9 Generator — đọc từng lô thay vì nạp cả bảng

Từ khóa `yield` biến một hàm thành *generator*: mỗi lần lặp, hàm chạy tới `yield`, trả một giá trị, rồi tạm dừng. Không có danh sách khổng lồ nào được dựng trong bộ nhớ. Đây là cấu trúc quan trọng nhất để phần mềm đọc được bảng có hàng trăm nghìn dòng:

```py zalo_analyzer/core/platforms/tables.py 61-69
^ Đọc bảng theo lô: mỗi lần `yield` một dòng, bộ nhớ không tăng theo số dòng

Và hàm biến đổi dòng thô thành `Message` còn đi xa hơn: nó ghi `None` đè lên dòng thô vừa đổi xong để bộ dọn rác giải phóng bộ nhớ ngay.

```py zalo_analyzer/core/platforms/tables.py 81-92
^ Chuyển theo khối 2.000 dòng và nhả bộ nhớ ngay khi chuyển xong

## 2.10 Sửa đổi trong khi lặp

Đoạn mã trên có một chi tiết dễ gây bối rối: `rows[start:start + len(chunk)] = [None] * len(chunk)`. Đây là phép gán vào một *lát cắt* của danh sách — nó thay một đoạn các phần tử bằng một danh sách khác cùng độ dài. Kết quả: dòng thô ban đầu bị thay bằng `None`, nên nếu còn ai đó giữ tham chiếu tới `rows`, họ không giữ dữ liệu nữa.

## 2.11 Lỗi và ngoại lệ

Khi dữ liệu không đọc được, phần mềm ném ngoại lệ (`raise`) thay vì trả về `None` im lặng. Ví dụ trong bộ đọc SQLite, lỗi mở tệp được chuyển thành `SQLiteReadError` kèm đường dẫn — để thông báo trên giao diện nói được *tệp nào* hỏng, chứ không chỉ "có lỗi".

Các ngoại lệ tự định nghĩa (`SQLiteReadError`, `LevelDbError`, `SQLCipherError`, `ParserError`) đều kế thừa từ lớp lỗi có sẵn của Python. Nhờ đó phía gọi bắt được đúng loại lỗi mình xử lý được, còn lỗi bất ngờ vẫn nổi lên tới nhật ký.

## 2.12 Đường dẫn kiểu `pathlib`

Toàn bộ phần mềm dùng `pathlib.Path` thay cho chuỗi đường dẫn. `path / "databases" / uid` nối đường dẫn an toàn trên mọi hệ điều hành; `path.name`, `path.suffix`, `path.with_name(...)` lấy tên, đuôi, đổi tên — trong đó `with_name` là chỗ then chốt khi tìm sidecar `-wal` của một DB.

## 2.13 `contextmanager` — tự viết một khối `with`

Decorator `@contextmanager` cho phép viết context manager bằng một hàm thường, với phần trước `yield` là bước mở và phần sau là bước dọn. Đây là cơ chế của `Reporter.stage`:

```py zalo_analyzer/core/reporter.py 40-52
^ `stage`: mở một bước có tên, và luôn khôi phục lại trạng thái cũ dù bước đó thành công hay lỗi

Đoạn này còn minh họa một kỹ thuật quan trọng khác: `try / finally`. Khối `finally` luôn chạy — kể cả khi có ngoại lệ — nên tiến độ không bao giờ bị kẹt ở đoạn con khi bước con thất bại.

## 2.14 Mô-đun và cách các tệp gọi nhau

Mỗi tệp là một mô-đun; thư mục có `__init__.py` là một gói. Ba kiểu `import` bạn sẽ gặp:

- `import tarfile` — dùng thư viện chuẩn.
- `from pathlib import Path` — lấy một tên cụ thể.
- `from zalo_analyzer.core.reporter import Reporter` — dùng mô-đun nội bộ, luôn là đường dẫn tuyệt đối tính từ gốc dự án. Không có import tương đối kiểu `import ..core` ở tầng `core`; chỉ tầng `qt` mới dùng import tương đối trong nội bộ gói của nó.

Quy ước này giúp `mypy` và công cụ đọc mã tìm được mọi thứ, và cũng để lõi `core` chạy được mà không cần PySide6.

## 2.15 Cách đọc một hàm lạ

Khi mở một tệp bạn chưa từng thấy, đây là thứ tự hữu ích:

1. Đọc docstring đầu tệp (ba dấu nháy kép đầu tiên). Trong dự án này, nó gần như luôn chứa kết luận kỹ thuật quan trọng nhất.
2. Đọc danh sách hằng số ở đầu tệp: chúng nói lên hàm này quan tâm đến những mẫu dữ liệu nào.
3. Tìm hàm `parse()` hoặc hàm có tên là *động từ chính* (`extract_selected`, `recover_deleted`, `render_binnet`).
4. Đọc từ cuối lên: các giá trị trả về cho biết kết quả cuối cùng trông thế nào.
5. Chỉ sau đó mới đọc thân hàm.

Chương tiếp theo mở chiếc hộp mà gần như toàn bộ dữ liệu Zalo nằm trong đó: tệp SQLite.