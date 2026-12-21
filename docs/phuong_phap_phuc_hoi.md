# Phương pháp phục hồi dữ liệu

## Nguồn phục hồi
- WAL của SQLite (khung đã commit, chưa commit, khung cũ).
- Journal rollback.
- Trang DB gốc, vùng freeblock, vùng chưa cấp phát.
- Trang freelist.

## Quy tắc gán nhãn
- "Đã bị xóa": rowid không còn trong bảng hiện hành.
- "Đã bị sửa/thu hồi": rowid còn nhưng nội dung khác.
- "Đổi thuộc tính": rowid còn, nội dung giữ nguyên, chỉ cột khác nội dung thay đổi.

## Giới hạn
- secure_delete và không còn WAL/journal thì không phục hồi được.
- Trang bị ghi đè hoàn toàn thì không phục hồi được.
- Có thể có dương tính giả; mỗi bản ghi có độ tin cậy để đối chiếu.

## Kiểm tra
- Chạy test_recovery.py để kiểm tra phục hồi trên DB/WAL/journal thật.
