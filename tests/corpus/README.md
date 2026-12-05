# Golden corpus

Chứng cứ mẫu cố định dùng cho kiểm thử hồi quy. ``tests/test_golden_corpus.py`` chạy
``analyze_job`` (đường ống thật, có sink ghi case DB ngay) trên từng bộ rồi so với
``expected.json``.

## android/

Cây đã trích xuất của một máy Android:

* ``data/data/com.zing.zalo/databases/zalo`` — danh bạ (``contact_profile_5``), nhóm
  (``group_info_v6``) và ``phonecontactlist.bin`` (JSON).
* ``databases/111/222.db`` + ``222.db-wal`` — hội thoại 1-1: 8 tin, trong đó 1 tin bị
  **xóa** và 1 tin bị **sửa** sau khi ghi (phục hồi từ WAL), 1 tin có BinNet cuộc gọi,
  1 tin trỏ ảnh có thật, 1 tin trỏ ảnh đã mất.
* ``databases/111/group_900.db`` — hội thoại nhóm.
* ``sdcard/Android/media/com.zing.zalo/Pictures/Zalo/`` — ``IMG1.jpg`` được nhắc tới,
  ``khong_dung.jpg`` không được nhắc tới (phải bị loại khỏi nguồn đính kèm).
* ``sdcard/Download/random.bin`` — tệp rác ngoài phạm vi.

## ios/

* ``private/var/mobile/Library/FrontBoard/applicationState.db`` — plist chỉ ra sandbox
  (đường dẫn POSIX cố định, giống nhau trên Windows/Linux).
* ``Documents/profile.sqlite``, ``Documents/contact.sqlite`` — danh bạ + số điện thoại.
* ``Documents/chat_dbs/222.db`` — biến thể **DB hội thoại rời**, không có thư mục tài
  khoản (bản sao lưu bị cắt). Đây là trường hợp từng làm phân tích có sink báo sai
  "không tìm thấy dữ liệu tin nhắn".

## Quy trình cập nhật

```
myenv\Scripts\python.exe tests\corpus\make_corpus.py            # dựng lại dữ liệu mẫu
myenv\Scripts\python.exe -m tests.test_golden_corpus --write     # ghi lại expected.json
```

Chỉ chạy ``make_corpus.py`` khi cố ý đổi dữ liệu mẫu. Sau đó xem ``git diff
tests/corpus/expected.json``: mỗi thay đổi là một thay đổi hành vi phân tích và phải
giải thích được trong commit.

## Lưu ý

* **Không mở trực tiếp** các tệp ``.db`` trong thư mục này bằng trình duyệt SQLite:
  mở DB sẽ checkpoint và **xóa** ``222.db-wal``, làm mất dữ liệu phục hồi của bộ mẫu.
  Cần xem thì sao chép cả cặp ``222.db`` + ``222.db-wal`` ra thư mục tạm trước.
* ``expected.json`` chỉ chứa các trường ổn định giữa các lần chạy (không có đường dẫn
  tuyệt đối, thời điểm tạo, audit).
* Phục hồi danh bạ trên DB danh bạ *mới tinh* từng báo thêm bản ghi "đã xóa" không có thật: trang của bảng
  khác cùng số cột bị giải mã nhầm. Đã sửa bằng cách giới hạn phạm vi dò theo `rootpage` của bảng
  (`TableScopeTests` trong `tests/test_recovery.py` giữ chốt chặn này).
  ``expected.json`` không chốt riêng số liệu thô của bước phục hồi danh bạ (các bản ghi này
  trùng uid với liên hệ đang có nên không lộ ra ở danh sách danh bạ).
