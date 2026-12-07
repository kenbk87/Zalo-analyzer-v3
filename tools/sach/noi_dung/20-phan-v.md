# Phần V — Xây dựng phần mềm

Bốn phần trước trả lời câu hỏi "dữ liệu Zalo nằm ở đâu và đọc thế nào". Phần này trả lời câu hỏi khác: *làm sao tổ chức mã để một dự án 26.000 dòng vẫn sửa được, kiểm thử được, và không âm thầm sai*.

Phần này dành cho người muốn hiểu — hoặc muốn xây — một công cụ giám định. Nó không dạy Python; nó nói về những quyết định kiến trúc đã được đưa ra, lý do, và cái giá phải trả.

| Chương | Câu hỏi |
|---|---|
| 15 | Mã được chia thành những tầng nào, và vì sao? |
| 16 | Dữ liệu đi qua hệ thống như thế nào, hồ sơ (case) lưu gì? |
| 17 | Làm sao biết mã còn đúng? (kiểm thử, mypy, coverage) |
| 18 | Làm sao chạy được trên máy yếu với ảnh 73 GB? |
^ Nội dung Phần V