# So sánh khả năng phục hồi dữ liệu đã xóa: Zalo Analyzer vs iLEAPP/ALEAPP

Tài liệu này đối chiếu phần **phục hồi dữ liệu đã xóa** của Zalo Analyzer với hai công cụ
pháp chứng mã nguồn mở của abrignoni:

- iLEAPP (iOS): <https://github.com/abrignoni/iLEAPP> - artifact `ZaloChats.py`
- ALEAPP (Android): <https://github.com/abrignoni/ALEAPP> - artifact `zalo.py`

Cả hai dùng chung thư viện WAL nhúng `scripts/sqlite_wal.py` (upstream
<https://github.com/abrignoni/sqlite-wal>).

## 1. Bảng năng lực

| Năng lực | Zalo Analyzer | iLEAPP / ALEAPP | Ghi chú |
|---|---|---|---|
| Đọc bảng đang sống (bản ghi chưa xóa) | Có | Có | Cả hai đều đọc bằng sqlite3 |
| Trang lá của DB, kể cả trang trong freelist | Có | Không | Ta quét toàn bộ trang lá và giải mã bản ghi còn sót |
| Vùng trống trong trang (freeblock) | Có (carve) | Không | Row có thể thiếu cột nếu phần đầu trang đã bị ghi đè |
| Vùng chưa cấp phát (unallocated) | Có (carve) | Không | Chỉ nhận chuỗi giống bản ghi để giảm dương tính giả |
| Khung WAL đã commit | Có | Có | `sqlite_wal` của họ có kiểm tra checksum/quick_check |
| Khung WAL chưa commit | Có | Có (tùy chọn) | Họ có `KIND_UNCOMMITTED` |
| Khung WAL của thế hệ trước | Có (`wal_stale`) | Có (tùy chọn) | Họ có `KIND_EARLIER` |
| Journal rollback | Có | Không | Họ nêu rõ bỏ qua rollback journal |
| Phân loại xóa / sửa nội dung / chỉ đổi thuộc tính | Có, kèm giải thích từng cột | Không có mô hình phân loại này | Ta đối chiếu toàn bộ cột |
| Bản kê phạm vi đã quét + giới hạn | Có (từ phiên bản này) | Có metadata artifact | Học từ cách họ tự mô tả artifact |
| Nhiều bản sao DB, gộp theo storage view | Một cây thư mục | Có (`storagePathViews`) | Xem mục 4 |
| Xuất HTML/TSV/timeline/KML | Excel + DOCX + UI | Có | Xem mục 4 |

Điểm mấu chốt: với **cùng một ảnh chụp**, iLEAPP/ALEAPP đọc được bản ghi còn trong WAL nhưng
**không bóc** bản ghi đã bị xóa khỏi freelist/freeblock/unallocated và không đọc rollback journal.
Zalo Analyzer quét thêm bốn nguồn đó, nên với dữ liệu đã bị xóa khỏi bảng nhưng chưa bị ghi đè,
ta có khả năng phục hồi rộng hơn. Ngược lại, phần WAL của họ trưởng thành hơn ở khía cạnh
kiểm chứng trạng thái và tự mô tả.

## 2. Vì sao WAL của họ mạnh hơn ở phần kiểm chứng

`sqlite_wal.WalLog` duyệt header, salt, checksum từng khung và chỉ công bố các trạng thái
đã xác thực (`WalStates.states()`), tách được thế hệ trước và khung chưa commit. Cách làm này
giảm nguy cơ đọc nhầm khung rác. Ta đã có phân loại tương đương (`wal_frames`, `wal_stale`,
`wal_uncommitted`, `journal_valid`) và nay đưa các con số đó vào bản kê phục hồi để người
kiểm định thấy ngay độ phủ.

## 3. Ưu điểm đã học và triển khai trong phiên này

### 3.1 Bản kê phục hồi tự mô tả (coverage manifest)

iLEAPP/ALEAPP mô tả mỗi artifact bằng metadata (`__artifacts_v2__`: tên, mô tả, nguồn, phiên bản).
Ta áp dụng tinh thần đó cho kết quả phục hồi: mỗi lần phân tích ghi kèm
`RecoveryCoverage` vào metadata case DB (`recovery`), gồm:

- số DB đã xét, số trang DB, số khung WAL (commit/cũ/chưa commit), số trang journal,
  số trang freelist, số bản ghi đã xóa/đã sửa, số DB bị bỏ qua và lý do;
- danh sách **năng lực** và **giới hạn** cố định của công cụ.

Bản kê xuất hiện ở bốn nơi: metadata case DB, sheet Thông tin của Excel, ngữ cảnh báo cáo
DOCX (`phuc_hoi_tom_tat`, `phuc_hoi_ghi_chu`, `phuc_hoi_gioi_han`) và tab Phục hồi dữ liệu.
Người đọc không còn phải suy đoán vì sao một case không có bản ghi phục hồi.

### 3.2 Nêu giới hạn thay vì chỉ báo số dương

Báo cáo pháp chứng phải nói rõ cái không làm được. Danh sách giới hạn được in kèm mọi case:
bản ghi đã bị ghi đè, thiếu file phụ (`-wal`/`-journal`), bản ghi carve có thể thiếu cột,
và khả năng trùng khi có nhiều bản sao DB khác nội dung.

## 4. Ưu điểm còn lại nên học (lộ trình)

1. **Gộp nhiều storage view như ALEAPP `storagePathViews`**: liệt kê mọi cách viết đường dẫn
   (`userdata/data/`, `user_de/<n>/`, `data_mirror/data_ce/...`) rồi gộp, khử trùng lặp theo
   nội dung, giữ nguồn gốc. Ta hiện chỉ đọc một cây thư mục đã nhận diện, nên chưa cần
   nhưng sẽ hữu ích khi ảnh có nhiều profile hoặc bản sao DB.
2. **Xuất HTML/TSV/timeline/KML** như plugin LEAPP để chia sẻ kết quả nhanh.
3. **Bộ test theo từng artifact kèm dữ liệu mẫu** (họ có `tests/` riêng cho từng artifact).
   Ta đã có test phục hồi trên SQLite thật; nên bổ sung fixture theo artifact.
4. **Sổ đăng ký artifact** để liệt kê năng lực/phạm vi của từng module trong UI, thay vì
   chỉ trong metadata.

## 5. Kết luận

- Về **độ phủ phục hồi dữ liệu đã xóa**: Zalo Analyzer rộng hơn nhờ freelist, freeblock,
  unallocated và rollback journal.
- Về **kiểm chứng WAL**: hai bên tương đương về ý tưởng; LEAPP có bộ lọc trạng thái chặt hơn,
  ta đã phơi bày đủ số liệu trong bản kê.
- Về **tự mô tả và đầu ra**: LEAPP vượt trội; ta đã học phần tự mô tả (bản kê phục hồi)
  và ghi nhận phần đa định dạng là việc tiếp theo.

*Tài liệu tham khảo: iLEAPP `scripts/artifacts/ZaloChats.py`, ALEAPP
`scripts/artifacts/zalo.py` + `scripts/artifacts/storagePathViews.py`, cả hai dùng
`scripts/sqlite_wal.py`.*
