# Phụ lục C — Bản đồ mã nguồn

Số liệu tổng quát: 128 tệp Python, khoảng 26.651 dòng; `core/` và `qt/` chiếm phần lớn. Bảng dưới đây là điểm tra cứu nhanh: biết chức năng, tìm được tệp.

| Tệp | Nội dung | Chương |
|---|---|---|
| `config/constants.py` | Phiên bản, hằng số, nhãn cột, hậu tố mặc định | ch.1, ch.2 |
| `core/models.py` | `Message`, `Contact`, `Account`, `ParseResult` | ch.2 |
| `core/reporter.py` | `Reporter`, `NULL_REPORTER`: tiến độ và nhật ký | ch.2 |
| `core/timeutil.py` | Chuyển múi giờ và nhãn hiển thị thời gian | ch.2 |
| `core/jobs.py` | `analyze_job`, `export_job`, `extract_file_job` — điểm vào cho UI | ch.16 |
| `core/db/sqlite_reader.py` | Mở CSDL an toàn (chỉ đọc, temp), đọc theo lô | ch.3 |
| `core/evidence/archive.py` | Đọc tar/zip, trích xuất chọn lọc, đường dẫn dài trên Windows | ch.9 |
| `core/evidence/selection.py` | Chọn tệp nào cần trích xuất, quét một lượt | ch.9 |
| `core/evidence/extractor.py` | Giải nén an toàn (chống path traversal) | ch.9 |
| `core/evidence/fs_index.py` | Chỉ mục thư mục ảnh (quét một lần, tra cứu trên bộ nhớ) | ch.9 |
| `core/evidence/android_backup.py` | Đọc ảnh `.ab` (.backup), quy đổi miền tên | ch.10 |
| `core/evidence/itunes_backup.py` | Đọc ảnh iTunes/Finder (Manifest.db, mã hóa) | ch.10 |
| `core/evidence/ntfs.py` | Đọc trực tiếp phân vùng NTFS (MFT) | ch.10 |
| `core/evidence/ewf.py` | Đọc ảnh EWF/E01 | ch.10 |
| `core/evidence/disk_source.py` | Bỏ qua phân vùng trống/không liên quan trên ảnh ổ | ch.10 |
| `core/evidence/ram_processes.py` | Dò tiến trình Zalo trong ảnh RAM (LevelDB trên bộ nhớ) | ch.10, ch.13 |
| `core/evidence/sqlcipher.py` | Giải mã SQLCipher bằng khóa, đối chiếu HMAC | ch.11 |
| `core/evidence/desktop_key.py` | Dò khóa Zalo PC (UIN) và giải mã DB nhỏ | ch.11 |
| `core/evidence/leveldb.py` | Đọc SSTable/LOG của LevelDB, giải nén Snappy | ch.8 |
| `core/evidence/web_storage.py` | Phân loại mục LevelDB thành WebView/Web-Storage | ch.8 |
| `core/evidence/password_search.py` | Dò mật khẩu ảnh sao lưu bằng danh sách ứng viên | ch.11 |
| `core/evidence/gpu_search.py` | Dò mật khẩu trên GPU bằng hashcat (nếu có) | ch.11 |
| `core/evidence/integrity.py` | SHA-256 và nhật ký thao tác (audit log) | ch.16 |
| `core/evidence/manifest.py` | Manifest toàn vẹn của hồ sơ | ch.16 |
| `core/platforms/detector.py` | Nhận diện hệ điều hành của dữ liệu trích xuất | ch.4 |
| `core/platforms/base.py` | Giao diện chung cho mọi parser nền tảng | ch.4 |
| `core/platforms/android.py` | Đọc dữ liệu Zalo trên Android | ch.4 |
| `core/platforms/ios.py` | Đọc dữ liệu Zalo trên iOS | ch.5 |
| `core/platforms/desktop.py` | Đọc dữ liệu Zalo PC (SQLCipher) | ch.6 |
| `core/platforms/tables.py` | Đọc bảng `ChatContent` (dùng chung Android/iOS) | ch.4, ch.14 |
| `core/platforms/common.py` | Đọc song song nhiều DB hội thoại, tự giảm luồng theo RAM | ch.18 |
| `core/platforms/contacts.py` | Dò và phục hồi danh bạ/số điện thoại | ch.13 |
| `core/platforms/values.py` | Chuyển kiểu và tiện ích giá trị thô | ch.4 |
| `core/parsers/binnet.py` | Phân tích TLV BinNet | ch.7 |
| `core/parsers/bplist.py` | Giải mã binary plist (NSKeyedArchiver) | ch.5 |
| `core/recovery/sqlite_format.py` | Đọc header, trang, bản ghi theo đặc tả SQLite | ch.3, ch.12 |
| `core/recovery/recover.py` | Quét trang, WAL, freelist, đối chiếu với dòng hiện hành | ch.12 |
| `core/recovery/wal.py` | Phân tích khung WAL | ch.12 |
| `core/recovery/journal.py` | Phân tích journal rollback (bản cũ của trang) | ch.12 |
| `core/recovery/schema.py` | Dựng lại bảng đã bị DROP từ `sqlite_master` | ch.14 |
| `core/recovery/coverage.py` | Bản kê coverage: nguồn nào đã quét, nguồn nào bỏ qua | ch.12 |
| `core/recovery/labels.py` | Nhãn trạng thái `deleted`/`modified` và từ vựng hiển thị | ch.7 |
| `core/services/analysis_service.py` | Điều phối toàn bộ một lần phân tích (các giai đoạn) | ch.16 |
| `core/services/attachments.py` | Xác định đính kèm của tin nhắn trong ảnh | ch.9 |
| `core/services/calls.py` | Đọc thông tin cuộc gọi từ BinNet | ch.7 |
| `core/services/export_service.py` | Xuất XLSX/HTML/CSV, sao chép đính kèm | ch.16 |
| `core/services/xlsx.py` | Ghi XLSX chỉ bằng thư viện chuẩn | ch.16 |
| `core/services/report_service.py` | Tạo báo cáo `.docx` từ mẫu | ch.16 |
| `core/services/dataframe.py` | Chuyển `ParseResult` sang DataFrame (mốc so sánh) | ch.16 |
| `core/store/case_store.py` | Ghi/đọc case DB và truy vấn theo trang | ch.16 |
| `qt/context.py` | Composition root | ch.15 |
| `qt/domain/entities.py` | Entity dùng chung tầng giao diện | ch.15 |
| `qt/domain/protocols.py` | Protocol (hợp đồng) cho adapter | ch.15 |
| `qt/application/analyze_case.py` | Use case phân tích và dò mật khẩu | ch.15 |
| `qt/infrastructure/job_runner.py` | Chạy tác vụ nặng ở luồng nền | ch.15 |
| `qt/presentation/main_window.py` | Cửa sổ chính, điều hướng giữa các trang | ch.15 |
^ Bản đồ các tệp quan trọng

## C.1 Thứ tự đọc đề xuất

Người mới đọc mã nguồn lần đầu nên theo thứ tự này — mỗi tệp chỉ phụ thuộc vào các tệp phía trên:

1. `config/constants.py` — biết những gì được coi là "hằng số".
2. `core/models.py` — hiểu đối tượng dữ liệu trung tâm (`Message`).
3. `core/reporter.py` — cơ chế báo cáo duy nhất.
4. `core/db/sqlite_reader.py` — cách mọi thứ bắt đầu với một CSDL.
5. `core/platforms/tables.py` — cách bảng `ChatContent` trở thành `Message`.
6. `core/parsers/binnet.py` — phần khó nhất về định dạng.
7. `core/store/case_store.py` — dữ liệu đi ra khỏi hệ thống thế nào.
8. `core/jobs.py` — nhìn toàn cảnh lần thứ hai, đọc lại sẽ khác hẳn.
^ Thứ tự đọc dành cho người mới

## C.2 Cách đọc một hàm trong dự án này

Mọi hàm quan trọng đều có docstring trả lời ba câu: nó làm gì, nó **trả về gì khi lỗi**, và vì sao lại chọn cách này. Ví dụ `read_chatcontent_db` trả về `None` (không phải danh sách rỗng) khi tệp không phải DB hội thoại — để không bị tính vào số hội thoại.

> Khi đọc mã nguồn, hãy đọc **chú thích dòng nguyên nhân** trước, rồi mới đọc mã. Những dòng như `# vì sao ...` thường chứa lịch sử của một lỗi đã thật sự xảy ra.