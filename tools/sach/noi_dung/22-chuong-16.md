# 16. Một lần phân tích, từ đầu đến cuối

Chương này theo chân một lần phân tích, từ lúc người dùng chọn tệp tới lúc hồ sơ được đóng dấu toàn vẹn. Đây là chương "đọc như một câu chuyện", nhưng mỗi bước đều chỉ ra đúng đoạn mã thực hiện nó.

## 16.1 Toàn cảnh

```txt
UI                     core
 |                      |
 |-- AnalyzeRequest ---> AnalyzeCaseUseCase      (qt/application)
 |                          |
 |                          +--> JobRunner.analyze (qt/infrastructure, chạy ở luồng nền)
 |                                   |
 |                                   +--> analyze_job      (core/jobs.py)
 |                                            |
 |                                            +--> AnalysisService.run_source
 |                                                     |
 |                          +--------------------------+--------------------------+
 |                          |                          |                          |
 |                     nhận dạng nguồn          trích xuất (1 lượt)          parse 3 nền tảng
 |                                                                               |
 |                                                                    phục hồi (WAL/journal/trang)
 |                                                                               |
 |                                            CaseWriter.add  <-- tin nhắn từng hội thoại
 |                                                     |
 |                                            CaseWriter.finish (sắp xếp + chỉ mục)
 |                                                     |
 |                                     SHA-256 ảnh, manifest, audit -> case DB
 |<-- listener(event, payload) qua QueuedConnection --+
^ Một lần phân tích đi qua những tầng nào

## 16.2 Điểm vào: `analyze_job`

```py zalo_analyzer/core/jobs.py 98-133
^ analyze_job: chuẩn bị tham số, tạo case DB và giao việc cho AnalysisService

Ba quyết định trong 35 dòng này:

1. **Cờ `recover` và `full_extract` là hai tham số riêng.** Người dùng có thể muốn trích xuất toàn bộ thư mục Zalo (để kiểm tra bằng mắt) mà không bật phục hồi, hoặc ngược lại. Tách cờ là tách chi phí.
2. **`desktop_uin` được ghi chú ngay trong docstring**: *"chỉ truyền thẳng cho parser, không ghi log/lưu lại"*. Ràng buộc bảo mật được đặt ở nơi dễ thấy nhất — chữ ký hàm.
3. **`CaseWriter(case, rp)` được tạo TRƯỚC khi phân tích**, không phải sau. Đây là điều kiện để dữ liệu chảy xuống đĩa từng hội thoại một.

## 16.3 Ghi ngay, không gom

```py zalo_analyzer/core/store/case_store.py 222-258
^ CaseWriter: mỗi hội thoại vào bảng tạm `_stage` trên đĩa ngay khi đọc xong

Docstring nói thẳng lý do: cách cũ (gom hết vào danh sách rồi mới ghi) *"làm máy hết RAM và Windows đóng tiến trình khi dữ liệu lớn"*. Đây không phải giả thuyết — đó là một sự cố đã xảy ra và đã được sửa.

Ba dòng `PRAGMA` cũng là ba quyết định: `journal_mode=OFF` và `synchronous=OFF` vì tệp kết quả không phải vật chứng (nó được dựng lại được từ vật chứng); `temp_store=FILE` để bước sắp xếp dùng tệp tạm thay vì RAM.

Còn `self._lock` cho phép `add()` được gọi từ nhiều luồng đọc song song — cần thiết khi các DB hội thoại được đọc đồng thời (chương 18).

## 16.4 Sắp xếp và hoàn tất

```py zalo_analyzer/core/store/case_store.py 280-316
^ finish(): sắp xếp theo thời gian, tính tên hiển thị, tách tin cuộc gọi, xác định đính kèm

Điểm đáng học: **tên người dùng được giải quyết ở bước cuối**, không phải lúc đọc. Lý do: tên trong danh bạ chỉ biết chắc chắn sau khi đã đọc hết mọi nguồn (danh bạ có thể nằm ở tệp khác, ở bảng khác, hoặc được suy ra từ `dName`). Ghi tên sớm thì phải sửa lại sau — phức tạp hơn nhiều so với để trống rồi điền một lần.

`while True: chunk = cur.fetchmany(BATCH)` là mẫu đọc theo lô: bảng `_stage` có thể có hàng triệu dòng, và không dòng nào cần nằm trong RAM cùng lúc.

## 16.5 Băm và toàn vẹn

```py zalo_analyzer/core/jobs.py 134-141
^ Băm sau khi trích xuất — kèm lý do đo được, không phải phỏng đoán

Đây là ví dụ tốt nhất trong cuốn sách về **quyết định dựa trên đo lường**. Chú thích ghi hai con số thật: liệt kê ảnh 73,5 GB mất khoảng 11 phút khi băm chạy cùng, 15 giây khi đĩa rảnh. Băm được đẩy sang chạy song song với bước *sắp xếp* — bước này chủ yếu dùng CPU và SQLite, không tranh đĩa tuần tự.

Kết quả băm được ghi vào audit (`evidence_hash`) và vào manifest. Đây là mắt xích nối báo cáo với vật chứng: người kiểm định tự băm lại tệp ảnh và so sánh.

## 16.6 Hồ sơ (case DB) lưu gì

```py zalo_analyzer/core/store/case_store.py 140-163
^ Lược đồ case DB: messages, meta, contacts, calls, sample_images, web_storage

| Bảng | Nội dung |
|---|---|
| `messages` | Toàn bộ tin nhắn, kèm `status`/`origin`/`note` cho bản ghi phục hồi |
| `meta` | Khóa–giá trị: thông tin vụ việc, SHA-256, bản kê phục hồi, audit |
| `contacts` | UID, tên, số điện thoại, số tin, nguồn tên |
| `calls` | Cuộc gọi tách riêng để lọc và thống kê |
| `sample_images` | Ảnh mẫu cần giám định (kèm bản thu nhỏ) |
| `web_storage` | Mục LevelDB/WebView (dữ liệu phụ) |
| `_stage` | Bảng tạm chỉ tồn tại trong lúc phân tích |
^ Các bảng của case DB

Hai chi tiết thiết kế đáng chú ý:

- **Cột `*_l`** là bản chữ thường của cột văn bản. Nhờ vậy tìm kiếm không phân biệt hoa/thường — kể cả tiếng Việt có dấu — mà vẫn dùng được chỉ mục, không phải quét `LOWER()` trên toàn bảng.
- **Thời gian lưu dạng mili-giây UTC**; đổi múi giờ chỉ là định dạng lại một trang khi hiển thị.

## 16.7 Vì sao có case DB thay vì đọc trực tiếp

```py zalo_analyzer/core/store/case_store.py 1-9
^ Bốn lý do của case DB — không có lý do nào là "cho gọn"

Lý do thứ tư là lý do pháp y: *"kết quả được lưu lại, có thể mở lại mà không cần phân tích lại"*. Một hồ sơ mở lại sau sáu tháng phải cho cùng kết quả, không phụ thuộc phần mềm đã cài trên máy lúc ấy. Case DB chính là bản ghi ấy.

## 16.8 Khi một bước hỏng

Trong `analyze_job`, hai khối `try` bao quanh ảnh mẫu và manifest, cả hai đều có chú thích `# noqa: BLE001 - không làm mất kết quả phân tích` và `# noqa: BLE001 - manifest lỗi không được làm mất case DB`. Đây là chính sách lỗi có chủ đích: **kết quả phân tích luôn được giữ**, các bước phụ hỏng thì ghi vào audit và báo trên giao diện.

> `# noqa` thường là dấu hiệu của sự cẩu thả. Ở đây nó là dấu hiệu ngược lại: người viết nhận ra mình đang bắt mọi ngoại lệ, và nói rõ lý do. Một chú thích tốt biến một thực hành xấu thành một quyết định có ý thức.

## 16.9 Tóm tắt chương

- UI → use case → JobRunner → `core.jobs.analyze_job` → `AnalysisService` → parser → CaseWriter.
- Tin nhắn được ghi xuống đĩa ngay khi đọc xong từng hội thoại; tên người giải quyết ở bước cuối.
- SHA-256 chạy sau khi trích xuất để không tranh đĩa; kết quả vào audit và manifest.
- Case DB lưu cả kết quả lẫn giới hạn (`meta`), để hồ sơ mở lại được sau này.