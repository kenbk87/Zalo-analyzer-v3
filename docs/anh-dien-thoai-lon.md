# Ảnh điện thoại rất lớn: vì sao tiến độ đứng ở 0 % và đã sửa thế nào

Ghi chép về hiện tượng gặp khi phân tích trực tiếp một ảnh Full File System của iPhone dạng `.tar`
nặng **73,5 GB** (73 569 651 712 byte): thanh tiến độ nằm ở **0 %** rất lâu, nhật ký tác vụ chỉ có đúng
một dòng `Đang tính SHA-256 file ảnh (chạy song song)...`.

## Kết luận ngắn

* Bộ phân tích **không bị treo**. Lần chạy đó vẫn hoàn tất và tạo hồ sơ hợp lệ: 110 hội thoại,
  871 tin nhắn, 278 liên hệ, 122 cuộc gọi, 125 tin nhắn phục hồi, SHA-256 ảnh gốc đã lưu trong
  `.manifest.json`.
* Thời gian bị "mất im lặng" nằm ở bước **liệt kê toàn bộ mục của ảnh** (`ArchiveReader.member_names()`
  — chỉ để dò `Manifest.db` của sao lưu iTunes) chạy **trước** bước trích xuất. Bước này duyệt hơn 300 000
  mục bằng đọc ngẫu nhiên, không ghi ra tệp nào và **không phát ra log hay phần trăm nào**, trong khi luồng
  băm SHA-256 đọc tuần tự cả 73,5 GB tranh đĩa với nó.
* Sau khi sửa: ảnh được duyệt **một lượt** có báo tiến độ, hết bước trích xuất mới băm SHA-256 (có báo %)
  và bước băm chạy song song với lúc sắp xếp tin nhắn.

## Số đo trên chính ảnh đó (máy i9 / ổ D:)

| Việc | Trước khi sửa | Sau khi sửa |
| --- | --- | --- |
| Liệt kê 301 739 mục (`member_names()`) khi đĩa rảnh | 15,1 giây | không còn gọi |
| Liệt kê khi có một luồng khác đọc tuần tự cả ảnh (đo lại) | 2 710 mục/giây → 1,9 phút cho 301 739 mục (chậm 7,4 lần) | không còn gọi |
| Khoảng lặng trước khi trích xuất trong lần chạy thật | ~11 phút (mốc 21:37:06 → 21:48:04) | 0 giây: dòng "Đang quét …" hiện ngay |
| Quét + trích xuất một lượt (365 tệp, 36,0 MB) | — | 21,0 giây, tiến độ 0→99 % trong 20,5 giây |
| Chạy thật `analyze_job` trên ảnh: mốc xong trích xuất + đọc xong DB | 11 phút im lặng | 21,6 giây |
| Tốc độ băm đo được | — | ~28 giây cho mỗi 5 % (≈118 MB/s) → khoảng 10 phút cho 68,5 GiB |
| Băm SHA-256 73,5 GB | song song với quét, không báo % | sau khi quét, % hiện trên thanh tiến độ 88–100 % |
| Tổng thời gian chạy thật trên ảnh | 14 phút 37 giây (21:37 → 21:51) | 9 phút 59 giây (599 giây) |
| Bộ nhớ đỉnh | 666 MB (giữ mọi `TarInfo`) | giữ một mục tại một thời điểm |

Ghi chú về khoảng lặng ~11 phút của lần chạy thật: phần lớn là bước liệt kê toàn bộ ảnh — bước duy nhất
chạy trước khi trích xuất và không phát ra tiến độ nào. Đọc ngẫu nhiên 512 byte mỗi mục phải xếp hàng sau
luồng băm đang đọc tuần tự cả ảnh (đo lại: chậm 7,4 lần → khoảng 1,9 phút), cộng thêm tranh đĩa với các
lượt đọc khác trên cùng ổ lúc đó. Không có bằng chứng nào cho thấy tiến trình bị treo hay bị khóa:
tổng lượng đọc của tiến trình (73,93 GB) đúng bằng một lượt đọc ảnh.

## Đã sửa gì

1. **Dò `Manifest.db` ngay trong lượt quét** (`core/evidence/archive.py`, `ScanStats.saw_manifest`):
   luồng thường không cần liệt kê cả ảnh trước khi trích xuất nữa. Nếu ảnh là sao lưu iTunes
   (có `Manifest.db` và không có tệp Zalo nào khớp), pipeline tự chuyển sang nhánh đọc theo `Manifest.db`
   (`AnalysisService._run_itunes_from_archive`) — hành vi cũ giữ nguyên, kể cả với sao lưu có mật khẩu.
   Liệt kê cả ảnh chỉ còn dùng khi người dùng chủ động bật "Giải nén đầy đủ ảnh nén".
2. **Bộ nhớ không tăng theo số mục**: `tarfile` giữ mọi `TarInfo` trong `TarFile.members`; lượt quét bỏ
   tham chiếu sau mỗi mục nên ảnh hàng trăm nghìn mục không còn ngốn hàng trăm MB RAM.
3. **Băm SHA-256 có tiến độ**: `_hash_async` nhận `reporter`, cập nhật trạng thái `Đang tính SHA-256 ảnh: 45 %`
   và ghi nhật ký ở các mốc 25/50/75/100 %; bước băm chuyển sang chạy **sau** khi trích xuất để không
   giành đĩa với lượt quét. Thanh tiến độ dành đoạn 88–100 % cho bước băm (`_join_hash`), nên thanh không
   nhảy lên 100 % rồi đứng im trong khi ảnh vẫn đang được băm.

## Kiểm chứng lại trên chính ảnh đó

Chạy lại `analyze_job` (bật phục hồi bản ghi đã xóa, không bật "Giải nén đầy đủ") bằng bản đã sửa:

* 0 → 21 giây: quét 301 739 mục, trích xuất 365 tệp (36,0 MB), đọc xong toàn bộ DB và danh bạ
  (110 hội thoại, 871 tin nhắn, 278 liên hệ, 122 cuộc gọi, 125 tin nhắn phục hồi).
* 21,6 → 599 giây: băm SHA-256, trạng thái nhảy 5 % mỗi ~28 giây, nhật ký ghi mốc 25/50/75/100 %.
* Kết quả trùng khớp với lần chạy trước: cùng số liệu và cùng SHA-256
  `87408e4632916310fb341d8df3e7a55cc1a160d6243e4f1f2950eccb95d7e323` — tức là bản sửa chỉ thay đổi cách
  đi đường, không thay đổi dữ liệu trích ra.

## Khi người dùng thấy "đứng" thì kiểm tra gì

* Nhật ký tác vụ có dòng `Quét N mục (...); chỉ trích xuất M file (...)` chưa? Có nghĩa là ảnh đã được
  duyệt xong và pipeline đang đọc DB.
* Trong `%LOCALAPPDATA%\ZaloAnalyzer\work\<tên ảnh>_zalo_files\` có tệp mới (và `.zalo_analyzer_extracted`)
  là bước trích xuất đang chạy.
* `%LOCALAPPDATA%\ZaloAnalyzer\cases\<tên>_<thời điểm>.zalocase.sqlite` xuất hiện ngay khi tác vụ bắt đầu;
  tệp `.manifest.json` chỉ có khi tác vụ **kết thúc thành công**.
* Đo mức đọc đĩa của tiến trình để biết còn chạy: `Get-CimInstance Win32_PerfRawData_PerfProc_Process`
  (thuộc tính `IOReadBytesPersec` là số cộng dồn).

Với ảnh 73,5 GB, thời gian băm một lượt tuần tự (đo được ≈ 118 MB/s trên ổ này) đã là khoảng 10 phút — đó là
giới hạn của phần cứng, không phải lỗi phần mềm; chỉ phần "im lặng" và phần đọc trùng lặp đã được bỏ.
