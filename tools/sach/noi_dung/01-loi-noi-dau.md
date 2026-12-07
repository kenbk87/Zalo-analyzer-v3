# Lời nói đầu

Cuốn sách này được viết ra trong lúc xây dựng **Zalo Analyzer** — phần mềm đọc, trích xuất và phục hồi dữ liệu Zalo từ ảnh thiết bị di động và ảnh ổ cứng. Suốt quá trình đó, mỗi quyết định kỹ thuật đều xuất phát từ một câu hỏi rất cụ thể nảy sinh khi cầm trên tay một ảnh dữ liệu thật: tin nhắn nằm ở tệp nào, bảng nào, cột nào; vì sao có 110 hội thoại mà chỉ đọc ra 871 tin; vì sao một ảnh 73,5 GB lại mất mười mấy phút mới xong bước đầu; dữ liệu đã xóa thì còn sót lại ở đâu và còn đáng tin đến mức nào.

Những câu trả lời ấy nằm rải rác trong mã nguồn, trong các tệp ghi chú và trong đầu những người trực tiếp làm. Mất đi là điều rất dễ xảy ra. Vì vậy cuốn sách này có ba mục đích: ghi lại **kiến thức về dữ liệu Zalo** (nơi lưu trữ, cấu trúc, ý nghĩa từng cột), ghi lại **cách những kiến thức đó biến thành mã chạy được**, và trình bày tất cả theo cách mà một người mới học Python vẫn đọc hiểu được.

## Sách dành cho ai

- **Người mới học Python**, muốn hiểu một dự án thật được viết như thế nào: sách giải thích từng cấu trúc ngôn ngữ ngay tại chỗ nó xuất hiện trong mã nguồn, không tách thành chương lý thuyết riêng rồi bỏ đó.
- **Người làm giám định số**, cần biết dữ liệu Zalo được lưu ở đâu, đọc ra sao, phục hồi được đến đâu và phải nói gì trong báo cáo về giới hạn của kết quả.
- **Lập trình viên bảo trì Zalo Analyzer**: cần bản đồ mã nguồn, lý do đằng sau từng quyết định thiết kế, và danh sách những điều không được làm hỏng (ví dụ: bước trích xuất phải chỉ quét ảnh một lượt).

## Cách đọc cuốn sách này

Sách chia làm sáu phần, đi theo đúng trình tự người ta thường làm việc với một vụ án: hiểu dữ liệu, cấu trúc dữ liệu, trích xuất, phục hồi, và cuối cùng là cách phần mềm được xây dựng.

| Phần | Nội dung | Đọc khi nào |
|---|---|---|
| I | Bản đồ dữ liệu Zalo, Python tối thiểu, SQLite bên trong | Đọc trước tiên nếu bạn mới bắt đầu |
| II | Cấu trúc dữ liệu Android, iOS, Zalo PC, ý nghĩa từng cột, LevelDB | Khi cần biết tin nhắn nằm ở đâu |
| III | Trích xuất từ ảnh, sao lưu, ổ cứng, mở khóa Zalo PC | Khi cầm ảnh dữ liệu trên tay |
| IV | Phục hồi dữ liệu đã xóa và giới hạn của nó | Khi cần lấy lại thứ đã mất |
| V | Kiến trúc phần mềm, luồng dữ liệu, kiểm thử, hiệu năng | Khi đọc hoặc sửa mã nguồn |
| VI | Phụ lục: thuật ngữ, quy trình, bản đồ mã nguồn, sự cố | Tra cứu bất cứ lúc nào |
^ Sáu phần của cuốn sách

Nếu bạn hoàn toàn mới với Python, hãy đọc chương 2 trước. Chương đó không dạy hết Python — nó chỉ dạy đúng những cấu trúc mà phần mềm này dùng, và dạy bằng chính mã của phần mềm.

## Quy ước trình bày

- Mọi khối mã trong sách được **lấy nguyên văn từ mã nguồn** (chỉ rút gọn khoảng trắng), dưới mỗi khối có dòng *nguồn* ghi rõ tệp và khoảng dòng để bạn mở ra đối chiếu. Sách được dựng tự động từ mã nguồn nên không thể lệch với phần mềm đang chạy. Dòng mã dài hơn 100 ký tự được ngắt để vừa trang; phần nối xuống có dấu **…** ở đầu dòng, nên bạn luôn phân biệt được đâu là dòng thật trong tệp, đâu là chỗ sách ngắt cho vừa giấy.
- Khối chữ thường (không phải mã Python) dùng để vẽ sơ đồ ASCII: cây thư mục, cấu trúc trang SQLite, sơ đồ luồng dữ liệu.
- Khung **Ghi chú kỹ thuật** chứa chi tiết dễ bị bỏ qua hoặc một cảnh báo về pháp y.
- Khi một điều **đã được kiểm chứng** trên dữ liệu thật, sách ghi rõ số liệu đo được hoặc tên hàm trong mã nguồn. Khi chỉ là **suy luận hợp lý** từ cấu trúc dữ liệu, sách nói thẳng là suy luận. Sự phân biệt này không phải nghi thức: trong giám định số, một suy đoán được trình bày như sự thật có thể làm hỏng cả một kết luận.

## Dữ liệu dùng trong ví dụ

Những con số xuyên suốt cuốn sách lấy từ một lần phân tích thật, chạy trên một ảnh **Full File System** của iPhone có Zalo:

| Thông số | Giá trị |
|---|---|
| Kích thước ảnh | 73.569.651.712 byte (khoảng 68,5 GiB) |
| Định dạng ảnh | tar không nén, 301.739 mục |
| Tệp được chọn để đọc | 365 tệp, 36,0 MB |
| Hội thoại / tin nhắn / danh bạ / cuộc gọi | 110 / 871 / 278 / 122 |
| Tin nhắn phục hồi thêm | 125 |
| SHA-256 của ảnh | 87408e4632916310fb341d8df3e7a55cc1a160d6243e4f1f2950eccb95d7e323 |
| Phân tích trọn vẹn (có băm ảnh) | 599 giây |
^ Kết quả chạy thật, dùng làm ví dụ trong toàn sách

Toàn bộ quá trình phân tích đọc ảnh đúng một lượt: 73,93 GB. Đây là một ràng buộc thiết kế, không phải kết quả tình cờ — chương 9 và chương 18 giải thích vì sao.

## Phạm vi và giới hạn

Phần mềm chỉ đọc: mọi thao tác giải mã hay phục hồi đều chạy trên bản sao, không ghi ngược vào tệp vật chứng, không sửa registry của hệ thống. Sách cũng không hướng dẫn mở khóa thiết bị, vượt qua mật khẩu đăng nhập hay tấn công tài khoản người khác. Những chỗ cần khóa hoặc mật khẩu (Zalo PC, sao lưu iTunes có mã hóa) đều giả định người dùng nhận được khóa từ chủ thiết bị hoặc từ cơ quan có thẩm quyền.

## Đạo đức và pháp lý

Dữ liệu Zalo là dữ liệu riêng tư. Quyền đọc nó phải đến từ sự đồng ý của chủ tài khoản hoặc từ một quyết định hợp pháp của cơ quan có thẩm quyền. Trong thực tế, có ba nguyên tắc luôn đúng:

1. **Chỉ đọc trong phạm vi được giao.** Cuốn sách nói nhiều về tin nhắn, nhưng phần mềm cố tình không hiển thị nội dung các kho phụ (mật khẩu, token) ở nơi dễ nhìn thấy và không ghi bí mật vào nhật ký.
2. **Ghi lại mọi thứ đã làm.** Hash của ảnh gốc, thời điểm, các bước đã chạy, những gì không làm được — đều nằm trong nhật ký kiểm toán và bản kê phục hồi của hồ sơ (chương 14, chương 16).
3. **Nói đúng điều mình biết.** Một bản ghi phục hồi từ vùng trống của trang SQLite có thể thiếu cột; một dòng bị sửa có thể là do ứng dụng tự cập nhật trạng thái đã xem. Sách dùng các chương trình phục hồi làm ví dụ, không dùng chúng làm bằng chứng tự thân.

## Về mã nguồn

Phần mềm gồm hai tầng chính, đặt trong gói `zalo_analyzer`:

```txt
zalo_analyzer/
  config/    constants.py            hằng số dùng chung: đường dẫn nhận diện, nhãn cột, phiên bản
  core/      jobs.py                 ba tác vụ nền: analyze_job, export_job, extract_file_job
             models.py               Account, Message, ParseResult - mô hình dữ liệu chung
             reporter.py             kênh log / tiến độ / trạng thái, không phụ thuộc giao diện
             platforms/              bộ đọc Android, iOS, Zalo PC và các hàm dùng chung
             evidence/               ảnh nén, sao lưu, NTFS, EWF, SQLCipher, LevelDB, RAM
             recovery/               phục hồi SQLite: trang, WAL, journal, freelist, schema
             store/                  case_store.py - ghi và truy vấn hồ sơ .zalocase.sqlite
             services/               xuất Excel, báo cáo, đính kèm, thống kê
  qt/        application/            use case (một lớp mỏng, không chứa Qt)
             domain/                 thực thể và Protocol mô tả những gì tầng trên cần
             infrastructure/         cài đặt cụ thể: JobRunner, repository, settings
             presentation/           giao diện PySide6: trang, hộp thoại, thành phần
tests/                               476 bài kiểm thử (lần chạy gần nhất: 2 bài bỏ qua)
docs/                                ghi chú kỹ thuật, hướng dẫn dùng
^ Cấu trúc thư mục của dự án

Bạn không cần đọc hết. Hãy bắt đầu từ phần đúng với câu hỏi đang có, rồi quay lại phần I khi cần nền tảng. Và nếu có một chỗ nào trong sách chưa rõ, hãy mở đúng tệp, đúng dòng mà dòng *nguồn* chỉ ra: đó là lý do những dòng ấy tồn tại.