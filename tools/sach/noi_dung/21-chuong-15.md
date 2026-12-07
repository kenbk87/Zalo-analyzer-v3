# 15. Kiến trúc: ba tầng, một chiều phụ thuộc

Phần mềm có 128 tệp Python và khoảng 26.651 dòng. Ở quy mô đó, kiến trúc không còn là chuyện thẩm mỹ — nó là thứ quyết định mã còn sửa được hay không.

## 15.1 Cây thư mục

```txt
zalo_analyzer/
  config/            hằng số, thông tin phiên bản, nhãn cột
  core/              TOÀN BỘ logic, KHÔNG phụ thuộc giao diện
    platforms/       android.py, ios.py, desktop.py  (+ tables/common/selection)
    db/              sqlite_reader.py — mở CSDL an toàn, đọc theo lô
    evidence/        trích xuất, ảnh, NTFS, EWF, LevelDB, SQLCipher, dò khóa
    recovery/        WAL, journal, trang, freelist, bảng đã xóa
    parsers/         binnet.py và các bộ phân tích nội dung
    services/        điều phối phân tích, xuất báo cáo
    jobs.py          điểm vào cho UI (analyze/export/extract)
  qt/                giao diện PySide6
    domain/          entity + Protocol (không import Qt)
    application/     use case (chỉ phụ thuộc Protocol)
    infrastructure/  cài đặt cụ thể: job runner, case repo, settings
    presentation/    cửa sổ, trang, hộp thoại, component, theme
    bootstrap/       điểm khởi động ứng dụng (QApplication, MainWindow)
    context.py       composition root
^ Cây thư mục đã lược bớt, giữ lại các nhánh quan trọng

## 15.2 Quy tắc một chiều

Quy tắc duy nhất cần nhớ: **`qt/` được phép import `core/`, và `core/` không bao giờ import `qt/`.**

Quy tắc này không chỉ là quy ước: nó được kiểm chứng bằng tìm kiếm trong toàn bộ `core/` — chỉ có đúng một chỗ nhắc tới `PySide6`, và đó là một *chú thích* trong `report_service.py`, không phải câu import. Nhờ vậy `core/` chạy được trên máy chủ không có giao diện, chạy được trong kiểm thử, và quan trọng nhất với công cụ giám định: chạy được hoàn toàn tự động.

Trong `qt/`, chiều phụ thuộc còn chặt hơn nữa:

```txt
presentation  ->  application  ->  domain (Protocol)
                            ^
                            |  cài đặt
                      infrastructure
^ Chiều phụ thuộc bên trong tầng giao diện

Các `Protocol` là hợp đồng, không phải lớp cha:

```py zalo_analyzer/qt/domain/protocols.py 1-39
^ domain/protocols.py: bề mặt mà use case cần, không quan tâm ai cài đặt

Lợi ích cụ thể, không lý thuyết: `CaseRepository` có thể là bản thật (đọc case DB) hoặc một bản giả trong kiểm thử. Nhờ vậy kiểm thử use case không cần tạo cả một case DB, và 476 bài kiểm thử chạy được trong thời gian chấp nhận được.

## 15.3 Composition root

```py zalo_analyzer/qt/context.py 1-16
^ AppContext: một chỗ duy nhất được phép biết mọi thứ

Mẫu thiết kế "composition root": chỉ có **một** nơi trong toàn bộ mã biết lớp cài đặt nào được dùng. Mọi nơi khác chỉ nhận đối tượng đã dựng sẵn. Hệ quả: khi cần đổi cách lưu (ví dụ từ JSON sang SQLite), chỉ sửa một dòng trong `context.py`.

```py zalo_analyzer/qt/context.py 117-130
^ Dựng adapter rồi use case — 6 dòng định hình toàn bộ ứng dụng

Đoạn docstring dòng 12–15 còn chứa một quyết định thực tiễn đáng học: nếu thư mục dữ liệu mặc định không ghi được (máy bị chặn quyền, profile mạng), ứng dụng tự lùi về `~/.zalo_analyzer` rồi thư mục tạm, và **không bao giờ** ghi vào thư mục repo trừ khi đó là phương án cuối. Một công cụ pháp y không được để lại dữ liệu người dùng trong thư mục cài đặt.

## 15.4 Use case mỏng, logic dày ở `core`

```py zalo_analyzer/qt/application/analyze_case.py 1-23
^ Use case: chuyển yêu cầu tới JobRunner, không chứa logic phân tích

So sánh `password_required` (3 dòng) với `find_password` (hơn 50 dòng ở phần sau): use case *được phép* chứa logic điều phối — chọn GPU hay CPU, quay lại CPU khi GPU lỗi — nhưng **không** chứa logic đọc dữ liệu. Đọc dữ liệu là việc của `core`.

> Chú ý dòng 30–31 của `find_password`: *"callback tiến độ chỉ nhận số lần thử và thời gian, không nhận mật khẩu. Mật khẩu tìm được chỉ nằm trong đối tượng kết quả trả về."* Đây là cách một ràng buộc bảo mật được cưỡng chế ở mức **kiểu dữ liệu** — không thể vô tình để lộ mật khẩu qua log vì giá trị không bao giờ đi vào callback.

## 15.5 Chạy nền: luồng, không phải tiến trình

```py zalo_analyzer/qt/infrastructure/job_runner.py 1-14
^ JobRunner: vì sao dùng luồng, và cách giao tiếp với giao diện

Ba lý do được ghi lại rất cụ thể, và cả ba đều đúng cho tình huống thật:

1. Không phải marshal dữ liệu qua `pickle` giữa các tiến trình — kết quả lớn đi qua case DB, không qua hàng đợi.
2. Không cần `freeze_support()` khi đóng gói thành tệp chạy được trên Windows.
3. Phần "nặng" là đọc SQLite và phân tích BinNet — SQLite **nhả GIL**, nên luồng công nhân thật sự chạy song song với giao diện.

Lý do thứ ba là lý do kỹ thuật quyết định, và nó thường bị hiểu sai: trong Python, đa luồng không giúp tính toán thuần Python, nhưng giúp rất nhiều khi phần lớn thời gian nằm trong C (SQLite, zlib, hashlib, PBKDF2, ghi tệp). Đó chính xác là trường hợp của công cụ này.

Đoạn 12–13 nói về an toàn: sự kiện được đẩy lên giao diện qua Qt signal với `QueuedConnection`, để widget chỉ bị đụng tới trên luồng chính. Đây là quy tắc cứng của Qt — vi phạm thì ứng dụng sập ngẫu nhiên, và sập **ngẫu nhiên** là kiểu lỗi tệ nhất.

## 15.6 Import muộn có chủ đích

```py zalo_analyzer/qt/infrastructure/job_runner.py 33-39
^ Import core muộn để khởi tạo domain không cần Qt và không tải core

Chi tiết nhỏ nhưng có ảnh hưởng: import `core` bên trong hàm, không phải ở đầu tệp. Lợi ích: khởi động nhanh hơn (giao diện hiện ra trước khi tải các module nặng), và các module kiểm thử chỉ cần `domain` không phải tải toàn bộ `core`.

## 15.7 Vì sao có lớp `jobs`

`core/jobs.py` là **điểm vào duy nhất** cho giao diện: `analyze_job`, `export_job`, `extract_file_job`. Mỗi hàm nhận một `Reporter` để báo tiến độ và trả về một dict nhỏ. Giao diện không bao giờ gọi thẳng `desktop.py` hay `recover.py`.

Lợi ích: cùng một luồng phân tích có thể được gọi từ giao diện, từ dòng lệnh, hoặc từ kiểm thử, mà không cần dựng giao diện.

## 15.8 Tóm tắt chương

- `core/` không phụ thuộc giao diện (kiểm chứng được bằng tìm kiếm `PySide6`).
- `qt/` chia thành domain (Protocol) → application (use case) → infrastructure (cài đặt) → presentation.
- `AppContext` là nơi duy nhất biết mọi lớp cài đặt.
- Chạy nền bằng luồng vì SQLite/C nhả GIL; sự kiện về giao diện qua `QueuedConnection`.