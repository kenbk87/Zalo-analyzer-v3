# Phụ lục E — Tham khảo và lời kết

## E.1 Tài liệu cần đọc

| Nguồn | Dùng cho |
|---|---|
| Đặc tả định dạng tệp SQLite (trang chủ SQLite) | Chương 3, 12: header, trang, bản ghi, WAL, journal |
| Tài liệu `PRAGMA` của SQLite | Chương 12: `secure_delete`, `journal_mode`, `page_size` |
| Đặc tả EWF (EWF1) | Chương 10: header, section, bảng chunk |
| Tài liệu LevelDB (log, SSTable, Snappy) | Chương 8: magic, khung, nén |
| RFC 2898 (PBKDF2) | Chương 11: sinh khóa |
| Đặc tả NTFS (bản ghi MFT, thuộc tính) | Chương 10 |
^ Nguồn tham khảo theo chương

> Nguyên tắc khi đọc tài liệu: đọc **đặc tả**, không đọc mã của công cụ khác. Một công cụ khác cũng đọc được định dạng ấy là **dẫn chứng**, không phải **bằng chứng**. Đặc tả là bằng chứng.

## E.2 Những gì cuốn sách này đã cố ý không nói

- **Không đưa ra kết luận pháp y.** Cuốn sách giải thích dữ liệu được lưu thế nào và được đọc thế nào; kết luận về một vụ việc là việc của người giám định, có hồ sơ và có kiểm định.
- **Không cam kết phục hồi được mọi thứ.** Phần IV nói rõ cái gì phục hồi được và cái gì không. Một công cụ hứa phục hồi được tất cả là công cụ chưa hiểu dữ liệu của chính nó.
- **Không mô tả cách vượt qua bảo vệ của một thiết bị không thuộc quyền.** Việc dò khóa trong cuốn sách này chỉ áp dụng cho vật chứng đã được thu giữ hợp pháp.

## E.3 Cách kiểm tra lại một khẳng định trong cuốn sách

Mọi khẳng định về mã đều kèm số dòng. Cách kiểm tra:

1. Mở `zalo_analyzer/<đường dẫn>` tại đúng khoảng dòng ghi ở đầu khối mã.
2. Đối chiếu với nội dung in trong sách. Nếu khác, mã đã thay đổi sau khi cuốn sách được dựng — điều này được ghi lại trong sổ tay kỹ thuật của dự án.
3. Chạy lại bài kiểm thử golden corpus để biết hành vi có đổi không.

## E.4 Lời kết

Cuốn sách này bắt đầu bằng một câu hỏi rất đơn giản: **dữ liệu Zalo nằm ở đâu?** Câu trả lời lấp đầy mười tám chương, và lý do nó dài là: dữ liệu không nằm ở **một chỗ**. Nó nằm trong một CSDL, trong một WAL chưa checkpoint, trong vùng trống của trang vừa giải phóng, trong journal còn sót lại sau một lần crash, trong một tệp LevelDB bị bỏ quên, và đôi khi trong bộ nhớ RAM còn lưu lại những gì đã bị ghi đè trên đĩa.

Đọc được những nơi ấy không khó. Đọc đúng, và nói rõ mình đọc được gì và không đọc được gì, mới là khó.

Ba nguyên tắc mà toàn bộ dự án này quay quanh, và cũng là điều đáng mang theo nếu bạn xây một công cụ tương tự:

1. **Không chạm vào vật chứng.** Chỉ đọc; không chạy SQL của vật chứng; không ghi vào chỗ đã đọc.
2. **Nói ra giới hạn.** Mọi bản ghi phục hồi đều mang trạng thái, nguồn và ghi chú. Một con số không kèm nguồn gốc là một con số chưa đủ tin.
3. **Đo trước khi tối ưu.** Con số 15 giây so với 11 phút không đến từ trực giác; nó đến từ một lần đo rồi viết lại vào chú thích. Những chú thích ấy là phần quý nhất trong mã nguồn, và đó là lý do cuốn sách này trích dẫn chúng cả nguyên văn.

Nếu bạn là người mới học Python, hy vọng điều đọng lại không phải danh sách hàm hay định dạng tệp, mà là cách các quyết định ở đây được ghi lại: mỗi chỗ khó đều có một câu giải thích **vì sao**, kèm con số nếu có thể đo được. Viết mã theo cách ấy là cách nhanh nhất để người khác — và chính bạn, sáu tháng sau — hiểu được điều gì đang diễn ra.

**Hết.**