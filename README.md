# Zalo Analyzer 3.0

Phân tích và xuất tin nhắn Zalo (Android / iOS) từ ảnh thiết bị đã trích xuất bằng Cellebrite, Oxygen...
Thiết kế bởi K3n.

## Cài đặt và chạy (virtual environment)

Windows:
```
setup_env.bat      # tạo .venv và cài thư viện (chỉ cần chạy một lần)
run.bat
```
Linux/macOS (cần gói hệ thống `python3-tk`):
```
./setup_env.sh
./run.sh
```
Thủ công: `python -m venv .venv`, kích hoạt, rồi `pip install -r requirements.txt` và `python main.py`.

Điền `apiKey` Firebase vào `config/firebase_config.json` (các trường khác không bắt buộc).
Đăng nhập dùng REST của Firebase qua thư viện chuẩn, không còn phụ thuộc `pyrebase4`.
Test: `python -m unittest discover -s tests -v`.
Biến môi trường `ZALO_ANALYZER_SKIP_LOGIN=1` bỏ qua đăng nhập (chỉ dùng khi phát triển).
Đóng gói: `pip install -r requirements-dev.txt`, rồi `pyinstaller --noconsole --name ZaloAnalyzer main.py`
(copy kèm `themes/`, `config/`, `Report.docx`).

## Theme (.tcl)

Theme Forest được tìm ở nhiều vị trí và **tự vá đường dẫn ảnh** khi file `.tcl` và thư mục ảnh (`forest-dark/`, `forest-light/`) ở hai nơi
khác nhau (nguyên nhân thường gặp làm theme không nạp được). Nếu vẫn không nạp được, ứng dụng dùng giao diện **tích hợp** (không cần file nào) và
báo lý do cụ thể ở **Trợ giúp > Chẩn đoán giao diện (theme)** và tab Nhật ký. Có thể chỉ định thư mục theme ở **Trợ giúp > Chọn thư mục theme**
hoặc biến môi trường `ZALO_ANALYZER_THEME_DIR`. Chi tiết: `themes/README.txt`.

## Kiến trúc chống treo giao diện

Thread không giải quyết được vấn đề vì phân tích là Python thuần (CPU-bound) nên các thread nền tranh GIL với luồng giao diện.
Vì vậy:

1. **Tác vụ nặng chạy trong tiến trình riêng** (`core/tasks.py`, `multiprocessing` kiểu `spawn`): phân tích, xuất, báo cáo.
   Tiến trình nền chỉ gửi về log, tiến độ và kết quả tóm tắt. Có nút **Hủy tác vụ**; nhiều tác vụ khác loại chạy song song
   (vd. xuất Excel trong lúc đang xem/tìm kiếm); lỗi trong tiến trình nền hiện thành hộp thoại, không làm treo ứng dụng.
2. **Kết quả đi qua file case DB** (`*.zalocase.sqlite`, lưu cạnh thư mục làm việc), không đi qua pickle. Giao diện chỉ truy vấn
   từng trang bằng SQL trong **một luồng truy vấn riêng** (SQLite nhả GIL khi chạy): 1 triệu tin nhắn mở trang trong 4-120 ms.
3. **Lọc, sắp xếp, đổi trang là bất đồng bộ**, yêu cầu cũ bị bỏ khi có yêu cầu mới ("mới nhất thắng"); tìm kiếm không phân biệt
   hoa/thường kể cả tiếng Việt. **Đổi múi giờ tức thì** (thời gian lưu mili-giây UTC, chỉ định dạng lại trang đang xem).
4. Log và tiến độ được **gom lại**, hàng đợi sự kiện chỉ được xử lý trong ngân sách ~12 ms mỗi chu kỳ 100 ms.
5. Kết quả được lưu: **Tệp > Mở kết quả đã lưu** mở lại ngay mà không phân tích lại.

Đóng gói .exe: `main.py` đã gọi `multiprocessing.freeze_support()` (bắt buộc với `spawn`).

## Giao diện

* **Bo tròn, mềm mại**: nút, tab, ô nhập, combobox, thanh cuộn, ô chọn, nút radio và thẻ đều bo góc. Ảnh bo góc được **sinh ra khi chạy**
  (`app/rounded.py`, `app/rounded_theme.py`) nên không cần file ảnh/.tcl nào; nếu có theme Forest nạp được thì Forest được ưu tiên.
  Mỗi nhóm widget có cơ chế tự kiểm tra và hoàn tác: nếu một nhóm lỗi thì chỉ nhóm đó quay về kiểu phẳng, lý do hiện ở
  **Trợ giúp > Chẩn đoán giao diện**. Nút có lề trong suốt nên không dính sát nhau.
* **Màn hình chào** (thay cho nhãn đè lên bảng trước đây): chỉ hiện khi chưa có dữ liệu, có sẵn các nút Mở file ảnh / Chọn thư mục /
  Mở kết quả đã lưu, và tự biến mất khi có kết quả. Không còn thứ gì phủ lên bảng.
* **Ảnh thu nhỏ trong bảng** (ô "Ảnh thu nhỏ"): cột ảnh ở đầu mỗi dòng, giữ tỉ lệ và xoay đúng theo EXIF; video/âm thanh/tài liệu/tệp khác/ảnh hỏng
  có biểu tượng riêng. Chỉ tạo ảnh cho **các dòng của trang đang xem**, trong tiến trình nền (không khựng), lưu đệm tại
  `~/.zalo_analyzer/thumbs` nên lần sau hiện ngay. Với ảnh nén, các tệp cần thiết của cả trang được trích xuất trong **một lượt duyệt**
  (ảnh `.tar.gz` vẫn phải đọc xuôi cả file nên trang đầu tiên có thể chậm). Cần thư viện **Pillow**; không có Pillow thì ô này ẩn.
* Khung *Nguồn dữ liệu* **tự thu gọn** sau khi phân tích (bấm "▸ Nguồn dữ liệu" để mở lại) nhường chỗ cho bảng.
* Tab **Bằng chứng** là **sổ đăng ký vật chứng gốc**, tách hẳn khỏi hồ sơ kết quả: **Đăng ký ảnh nén…** / **Đăng ký thư mục…** thêm nguồn và băm SHA-256 ở luồng nền;
  chọn một dòng rồi bấm **Phân tích bằng chứng…** để chuyển đúng nguồn đó sang tab Phân tích (không phải chọn lại đường dẫn).
  **Mở case DB…** chỉ dùng để mở lại hồ sơ đã phân tích trong tab Dữ liệu. Kết quả phân tích nằm ở **Hồ sơ vụ việc**, không tự trộn vào sổ vật chứng;
  cột **Bước tiếp theo** cho biết mỗi dòng đang ở đâu trong luồng *đăng ký → băm → phân tích → hồ sơ → dữ liệu/báo cáo*.
* **Thanh hội thoại** bên trái tab Tin nhắn: bấm để lọc theo hội thoại, có ô tìm nhanh theo tên/ID, đồng bộ hai chiều với bộ lọc của bảng.
* Tab **Tin nhắn**: cột *Nội dung* rộng và tự giãn theo cửa sổ; bảng chiếm trọn chiều cao tab (khung "Nội dung đầy đủ của dòng đang
  chọn" đã bỏ, toàn văn vẫn xem trong hộp thoại chi tiết);
  cột **Chiều** (Gửi/Nhận, so với chủ thiết bị) và dòng gửi đi được tô xanh nhạt; tin phục hồi tô đỏ/vàng; tìm kiếm theo cột, sắp xếp,
  phân trang; nhấp đúp để xem chi tiết (kèm tham số BinNet, cấu trúc TLV/hex, nút **Mở file đính kèm**); Ctrl+C sao chép dòng đã chọn.
* Tab **Danh bạ**: mọi liên hệ đọc được (tên, Zalo ID, **số điện thoại** lấy từ danh bạ máy và các bảng hồ sơ Zalo, số tin trong
  hội thoại 1-1, số tin người đó đã gửi, tin cuối, nguồn),
  lọc tức thì bằng ô tìm kiếm (gõ liên tục chỉ truy vấn một lần), nhấp đúp để mở **hồ sơ 360°** của người đó.
  Dữ liệu nằm trong bảng `contacts` của case DB nên mở lại kết quả cũ vẫn xem được, không phải đọc lại ảnh.
* Tab **Hồ sơ liên hệ 360°** (ngay sau Danh bạ): định danh (tên, Zalo ID, điện thoại, nguồn), các chỉ số
  (tin nhắn/gửi/nhận, cuộc gọi/gọi nhỡ, tệp đính kèm, mốc đầu–cuối) và **dòng thời gian hợp nhất** tin nhắn + cuộc gọi,
  mới nhất trước. Lọc theo loại (tất cả/tin nhắn/cuộc gọi/tệp đính kèm) và khoảng ngày `YYYY-MM-DD`; nhấp đúp một sự kiện
  để xem chi tiết hoặc mở tệp đính kèm; nút **Mở trong Tin nhắn** và **Xuất hồ sơ**. Bản ghi cuộc gọi không bị tính
  hai lần; case DB cũ vẫn lấy cuộc gọi từ BinNet. Giao diện hiển thị tối đa 5.000 sự kiện mới nhất, bản xuất lấy đủ.
* Tab **Lịch sử cuộc gọi** (sau Hồ sơ liên hệ): đọc các bản ghi `recommened.calltime` / `recommened.misscall` /
  `recommened.groupcall` trong BinNet — thời gian, gọi đi/đến, người liên hệ, Zalo ID, thoại/video, thời lượng,
  đã kết nối/nhỡ, nguồn phục hồi. Lọc theo tên/ID/loại/kết quả, nhấp đúp để mở tab Tin nhắn của hội thoại đó.
  Case DB mới lưu sẵn bảng `calls`; case DB cũ vẫn đọc trực tiếp từ BinNet, không cần phân tích lại.
  Số điện thoại được dò **theo schema thực tế** thay vì vài bảng cố định: cột có tên `phone/mobile/msisdn/sdt/dienthoai/tel/cellphone...`,
  giá trị trông như số điện thoại trong bảng danh bạ (`contact/friend/buddy/profile/user/phone...`), số lồng trong JSON của cột
  metadata, tệp `.bin` danh bạ (kể cả tệp bọc `{"data": [...]}` và số nằm trong dict con), và **CSDL danh bạ phụ** như
  `zalo.db`, `contact.db`, `friend.db`. Khi bật phục hồi, số của liên hệ đã xóa được lấy thêm từ WAL / journal / vùng trống.
* **Đóng / mở lại hồ sơ**: trong tab Hồ sơ, chọn hồ sơ rồi bấm **Đóng hồ sơ…**. Hộp thoại bắt buộc nhập **lý do đóng**, ghi lại người đóng và thời điểm đóng; có tùy chọn **khóa sửa thông tin** cho hồ sơ đã đóng. Đây chỉ là đổi trạng thái sang *Đã đóng* để đánh dấu vụ việc đã hoàn tất; case DB, dữ liệu đã phân tích, tệp bằng chứng gốc và báo cáo vẫn giữ nguyên, vẫn mở/xem/xuất được. Hồ sơ đã đóng hiện trong bộ lọc **Đã đóng**, được xếp sau hồ sơ đang mở và có nút **Mở lại hồ sơ** để trả về *Đang mở* (không phân tích lại). Việc đóng không xóa, không mã hóa và không khóa quyền truy cập dữ liệu.
* **Sửa thông tin hồ sơ**: nút **Sửa thông tin…** cho phép đổi tên hồ sơ, số hồ sơ, chủ thiết bị, thiết bị, giám định viên, nhãn, mức ưu tiên và ghi chú. Chỉ phần mô tả trong case DB thay đổi; dữ liệu bằng chứng, kết quả phân tích và báo cáo không bị ảnh hưởng. Mỗi lần sửa được ghi vào audit log kèm giá trị **trước → sau**; hồ sơ đã đóng và bị khóa sửa phải mở lại trước khi đổi thông tin.
* **Lịch sử và toàn vẹn hồ sơ**: nút **Lịch sử thay đổi…** hiển thị nhật ký audit (thời gian UTC, thao tác, chi tiết), lịch sử chuyển trạng thái và kết quả kiểm tra chuỗi hash; có thể sao chép JSON hoặc xuất nhật ký. Khi phân tích, công cụ ghi thêm `<tên case DB>.manifest.json` bên cạnh hồ sơ, lưu SHA-256 và kích thước ảnh gốc, số liệu phân tích và mốc thời gian. Lần mở sau, **Kiểm tra toàn vẹn** đối chiếu lại SHA-256 ảnh gốc và chuỗi audit; ảnh bị thay đổi, manifest bị sửa hoặc chuỗi audit bị đứt đều được báo rõ. Manifest chỉ là dấu kiểm tra, không thay thế việc bảo quản ảnh gốc.
* **Xuất danh sách hồ sơ**: nút **Xuất danh sách…** trong tab Hồ sơ ghi các dòng đang hiển thị (đã áp dụng bộ lọc/tìm kiếm) ra CSV, gồm tên, nền tảng, số liệu, trạng thái, ưu tiên, nhãn và đường dẫn hồ sơ.
* **Xuất gói hồ sơ**: nút **Xuất gói hồ sơ…** đóng gói case DB, các tệp `-wal`/`-shm`/`-journal`, manifest, `manifest.json`, `audit_log.json` và hướng dẫn vào một ZIP để lưu trữ/bàn giao. Gói không chứa ảnh gốc; SHA-256 của gói được hiển thị sau khi tạo để ghi vào biên bản.
* **Báo cáo PDF tóm tắt**: trong tab Báo cáo, nút **Xuất PDF tóm tắt…** tạo PDF trực tiếp bằng Qt, không cần mẫu .docx và không cần thư viện PDF ngoài. PDF gồm metadata vụ việc, trạng thái/đóng hồ sơ, lịch sử trạng thái, phương pháp, giới hạn phục hồi và kết quả kiểm tra toàn vẹn; báo cáo đầy đủ theo mẫu của đơn vị vẫn xuất ở định dạng **.docx**.
* **Xóa hồ sơ**: trong tab Hồ sơ, chọn hồ sơ rồi bấm **Xóa hồ sơ…**. Công cụ chỉ xóa case DB (kèm `-wal`/`-shm`/`-journal`) và thư mục giải nén do chính công cụ tạo (có dấu `.zalo_analyzer_extracted` trong vùng làm việc); ảnh bằng chứng gốc và dữ liệu ngoài vùng làm việc không bị xóa.
* Tab **Tổng quan**: các **thẻ chỉ số**, thông tin phân tích, SHA-256, thống kê theo hội thoại (nhấp đúp để lọc).
* **Thanh tiến độ bo tròn hiển thị số %** ngay trên thanh; tác vụ chưa báo tiến độ hiện thanh chạy "Đang xử lý…".
  Mỗi bước (trích xuất, đọc tin nhắn, sắp xếp, tạo chỉ mục) có một đoạn riêng trên thanh và **tên bước hiện sau tên tác vụ**
  ở thanh trạng thái, nên khi thanh đã 100 % mà còn lập chỉ mục thì vẫn thấy "Đang tạo chỉ mục tra cứu cho N tin nhắn";
  thanh tiến độ không bao giờ chạm 100 % rồi quay lại.
* Bảng **tiến trình nền**: tiến trình con đang chạy, thời gian, **% CPU của cả máy** (cùng cách tính với Task Manager:
  1 lõi chạy hết mức trên máy 8 lõi ≈ 12 %, nên không bao giờ vượt 100 %), RAM và **số luồng** đang chạy của tiến trình đó.
* Menu, phím tắt (Ctrl+O mở ảnh, Ctrl+E xuất, Ctrl+F tìm kiếm), theme sáng/tối, nhớ cài đặt tại `~/.zalo_analyzer/settings.json`.

## Cột "File đính kèm"

Cột `LocalPath` của tin nhắn là đường dẫn trên thiết bị. Công cụ ghép với tệp thật trong ảnh **theo tên tệp** (không phân biệt hoa/thường):

| Hiển thị | Ý nghĩa |
|---|---|
| `IMG_123.jpg` | có tệp này trong ảnh (mở được, xuất kèm được) |
| `IMG_123.jpg (không có trong ảnh)` | có nguồn media để đối chiếu nhưng không thấy tệp |
| `IMG_123.jpg` (không kèm ghi chú) | không có thư mục media nào trong ảnh để đối chiếu, chưa kết luận |

* Nguồn media được dò ở **nhiều vị trí**, không chỉ `Pictures/Zalo` (xem `ANDROID_MEDIA_ROOTS` trong `config/constants.py`):
  `Pictures/Zalo`, `Movies/Zalo`, `DCIM/Zalo`, `Zalo/Pictures`, `Zalo/Movies`, `Zalo/Voice`, `Zalo/Files`, `Downloads/Zalo`,
  `Android/data/com.zing.zalo/files`, `Android/media/com.zing.zalo`, `com.zing.zalo/files`. Thư mục nào không có tệp được tin nhắn
  nhắc tới sẽ **không** được xuất, nên không kéo theo hàng loạt ảnh không liên quan; nếu tin nhắn không có `LocalPath` nào
  (không đối chiếu được) thì giữ nguyên mọi thư mục để không làm mất dữ liệu.
* Việc đối chiếu không cần giải nén media: với ảnh nén chỉ đọc danh sách tên trong archive.
* Hộp thoại chi tiết có nút **Mở file đính kèm**: thư mục thật mở thẳng; ảnh nén thì trích xuất đúng tệp đó vào `~/.zalo_analyzer/cache` rồi mở.
  Chỉ ảnh/video/âm thanh/PDF/văn bản được mở trực tiếp; tệp loại khác (exe, bat, js, html, apk, lnk...) **không bao giờ được mở**, chỉ hiện thư mục chứa tệp
  (tệp lấy từ thiết bị không tin cậy).
* **Xuất dữ liệu theo tab đang xem**: tab Tin nhắn xuất bảng tin nhắn; Danh bạ xuất liên hệ; Hồ sơ liên hệ xuất
  dòng thời gian của liên hệ đang mở; Lịch sử cuộc gọi xuất cuộc gọi; Tổng quan xuất danh sách hội thoại; Nhật ký xuất
  đúng các dòng đang hiển thị. Tên tệp tương ứng là `Zalo messages`, `Zalo contacts`, `Zalo profile <Zalo ID>`,
  `Zalo calls`, `Zalo conversations`, `Zalo audit_log`. Chỉ tab Tin nhắn mới có tùy chọn kèm tệp đính kèm.
* Xuất Excel kèm đính kèm: ô *File đính kèm* là **liên kết tương đối** tới `Attachments/<nhãn>/<tệp>` trong thư mục xuất.
* Tham số kỹ thuật của BinNet không còn là cột của bảng; xem trong hộp thoại chi tiết.

## Phục hồi tin nhắn đã xóa / đã sửa (DB, WAL, journal)

Bật bằng ô "Phục hồi tin nhắn đã xóa/đã sửa" khi phân tích (mặc định bật). Module: `core/recovery/`.

Khi xóa/sửa một dòng, SQLite ghi lại một *phiên bản trang mới*; các phiên bản cũ vẫn còn ở nhiều nơi. Công cụ giải mã
mọi trang lá của bảng tin nhắn (và cả bảng danh bạ) ở các nơi đó rồi đối chiếu với dữ liệu hiện hành:

| Nguồn | Ghi chú |
|---|---|
| Khung WAL đã commit / chưa commit | Phiên bản trang trước khi xóa; giao dịch chưa hoàn tất hoặc bị rollback |
| **Khung WAL cũ** (salt không khớp) | Sau checkpoint, WAL không bị xóa mà bị ghi đè dần; phần đuôi còn dữ liệu lần ghi trước |
| File journal rollback (`<db>-journal`) | Bản trang TRƯỚC khi sửa/xóa. Đọc thẳng file journal, không để SQLite tự rollback rồi mất dấu |
| Trang trong file DB gốc | Gồm cả trang freelist và các trang cũ chưa bị ghi đè |
| Phần còn lại của trang freelist | Trang đã trả về danh sách trống nhưng nội dung cũ chưa bị ghi đè hết |
| Vùng freeblock / vùng trống trong trang | Dò (carve) bản ghi; khôi phục được cả khi 4 byte đầu cell bị ghi đè |

Bảng **không có cột thời gian** (điển hình là danh bạ) vẫn phục hồi được: thay cho phép kiểm tra mốc thời gian,
cột khóa `uid` phải giải mã ra số dương và số điện thoại phải đúng dạng số.

Kết quả gắn nhãn rõ ràng trong cột **Trạng thái** và giải thích đầy đủ trong cột **Giải thích phục hồi**:

| Trạng thái | Ý nghĩa | Giải thích hiển thị |
|---|---|---|
| **Đã bị xóa** | rowid không còn trong CSDL hiện tại | "Tin nhắn này không còn trong cơ sở dữ liệu hiện tại (rowid N)." |
| **Đã bị sửa/thu hồi** | rowid còn nhưng **nội dung khác**; dòng phục hồi là nội dung TRƯỚC khi đổi | "Đây là nội dung TRƯỚC khi bị sửa hoặc thu hồi. Hiện tại trong cơ sở dữ liệu, tin này là: «…»" |
| **Đã xem** | bản cũ của tin; chỉ khác cột liên quan đến xem/đọc (tên cột như `IsRead`, `Seen...`) | "«IsRead»: 0 → 1 (trước → hiện tại)" |
| **Đã gửi** | bản cũ của tin; chỉ khác cột liên quan đến trạng thái gửi (`Status`, `Sent`, `Delivery`...) | "«Status»: 1 → 2 (trước → hiện tại)" |
| **Đổi thuộc tính** | bản cũ của tin; chỉ khác cột khác | nêu rõ cột nào khác và giá trị trước → hiện tại |

**So sánh trên TẤT CẢ các cột của bảng** (không chỉ vài cột hiển thị), nên phát hiện cả thay đổi chỉ ở cột trạng thái.
Nhãn "Đã gửi"/"Đã xem" được suy ra từ **TÊN CỘT** vì không có tài liệu chính thức về schema Zalo; giá trị trước → sau luôn được ghi trong cột
giải thích. Khi đã biết ý nghĩa của giá trị (vd. `Status`: 1=đã gửi, 2=đã nhận, 3=đã xem), khai báo trong `VALUE_LABELS`
(`core/recovery/labels.py`); khi đó nhãn lấy đúng theo giá trị của bản ghi cũ và phần giải thích nêu giá trị hiện tại.

Cột **Nguồn phục hồi** cho biết vị trí tìm thấy (WAL khung #, trang DB...). Có ô lọc theo trạng thái; dòng "đã xóa/sửa" tô đỏ,
dòng "đã gửi / đã xem / đổi thuộc tính" tô vàng nhạt; file Excel xuất ra cũng tô nền. Checksum WAL được kiểm tra đúng thuật toán của SQLite.

Giới hạn cần nêu trong báo cáo giám định:
* Nếu `secure_delete` bật (thường gặp), nội dung dòng xóa bị ghi đè bằng 0 nên chỉ còn phục hồi được từ các *phiên bản trang cũ*
  (WAL, khung cũ, trang DB cũ); việc dò vùng giải phóng không có kết quả.
* Dữ liệu bị ghi đè hoàn toàn thì không phục hồi được. Dòng dò từ vùng giải phóng không có rowid.
* Journal chỉ còn khi ảnh/ứng dụng giữ lại tệp `-journal`; nếu SQLite đã rollback xong hoặc journal đã bị xóa thì không còn dấu.
* Bản ghi dò từ freeblock không có rowid; với bảng danh bạ, phần header bị ghi đè có thể làm mất cột uid nên chỉ nhận bản ghi
  còn nguyên header (tránh ghép lệch cột).
* Kết quả là *ứng viên phục hồi*; cần đối chiếu độc lập trước khi dùng làm chứng cứ.

## Cột BinNet

Mỗi trường được phân loại (văn bản / số nguyên / nhị phân) và tách thành ba lớp để cột chính **chỉ có dữ liệu chính**:

| Nơi hiển thị | Nội dung | Ví dụ (mẫu `bytedata.txt`) |
|---|---|---|
| Cột **Dữ liệu BinNet** | chỉ văn bản đọc được + URL (+ nhãn loại đã biết) | `Cuộc gọi: 1 phút 17 giây \| https://zalo.me` |
| Cột **BinNet - tham số** | loại bản ghi, tham số JSON đã làm phẳng, số khác 0 | `[recommened.calltime] calltype=0; callback=1; reason=-1; duration=77 số: 0xc7=-1` |
| Hộp thoại chi tiết (nhấp đúp) | cấu trúc TLV đầy đủ + hex của dữ liệu gốc | bảng `tag 0x2d chữ recommened.calltime`... |

Một chuỗi chỉ vào cột chính khi "có nghĩa": UTF-8 hợp lệ, không có ký tự điều khiển/lạ, có chữ cái (hoặc là URL/tên miền).
Số nguyên, cờ, byte nhị phân, chuỗi toàn số/ký hiệu không bao giờ vào cột chính. Với blob không đúng cấu trúc TLV (chế độ dự phòng)
áp dụng tiêu chí chặt hơn (chữ Latin, tỉ lệ nguyên âm, không lẫn chữ hoa giữa từ, không chữ lẫn số...). Đo trên dữ liệu ngẫu nhiên:
rác lọt vào cột chính 0,06% (byte ngẫu nhiên) và 0,6% (60% ký tự in được); chuỗi tiếng Việt/URL thật được giữ nguyên.
Nhãn loại tiếng Việt khai báo ở `KNOWN_TYPES` trong `core/parsers/binnet.py` (hiện có `recommened.calltime` = Cuộc gọi);
khi gặp loại mới, mở hộp thoại chi tiết để xem cấu trúc và bổ sung.

## Hiệu năng

* Đọc song song các DB hội thoại (thread pool trong tiến trình nền), DB không có WAL/journal được mở `immutable` (không sao chép).
* Quét thư mục bằng `os.scandir` + chỉ mục theo tên; `Message` dùng `slots` (ít bộ nhớ).
* Định dạng thời gian vector hóa bằng numpy: 500.000 tin nhắn dựng bảng trong ~1 giây (trước đây ~6 giây).
* Lọc/sắp xếp trên 500.000 dòng: 0,03–0,6 giây.

## Phân tích không cần giải nén cả ảnh

Với file ảnh `.zip` / `.tar` / `.tar.gz`, công cụ **quét danh sách mục một lượt và chỉ ghi ra đĩa các file cần thiết**
(DB Zalo, file `-wal`/`-shm`/`-journal` đi kèm, 2 file danh bạ `.bin`, `applicationState.db`...).
Quy tắc nằm trong `core/evidence/selection.py`.

Cùng một pipeline đó nhận thêm hai loại sao lưu thường gặp khi thu thập bằng thao tác chuẩn của máy:

* **Android Backup (`.ab`)** do `adb backup` tạo ra: đọc tiêu đề, giải nén luồng tar/zlib,
 chỉ lấy các mục `apps/com.zing.zalo/...` và đổi về cây `data/data/com.zing.zalo/databases|files|shared_prefs`,
 `sdcard/Android/data/com.zing.zalo/files`, kèm `-wal`/`-shm`/`-journal`; sau đó chạy đúng parser và bộ phục hồi Android.
* **Sao lưu iTunes / Finder (thư mục có `Manifest.db`, hoặc file `.zip` của cả thư mục đó)**: đọc bảng
 `Files`, ghép `fileID = SHA-1(domain-relativePath)` với tệp vật lý, dựng lại `private/var/mobile/Library/FrontBoard/`
 và hộp cát Zalo (`Documents/chat_dbs`, `chat.sqlite`, `chatgroup.sqlite`, `profile.sqlite`...) rồi chạy parser iOS.
 Nhờ vậy tin nhắn, danh bạ, cuộc gọi và cả dữ liệu trong WAL/journal vẫn được phục hồi như ảnh Full File System.

Ảnh Android Backup AES-256 và sao lưu iTunes **có mật khẩu** được phát hiện trước khi phân tích. Giao diện sẽ hỏi
mật khẩu đã đặt khi tạo bản sao lưu, giải mã trong bộ nhớ rồi tiếp tục pipeline bình thường. Hộp thoại kiểm tra
mật khẩu ở luồng nền nên giao diện không bị đóng băng, báo rõ **đúng** hoặc **sai** ngay sau khi nhập và chỉ đóng khi mật khẩu đúng.
Mật khẩu sai báo "Mật khẩu không đúng" bằng tiếng Việt; mật khẩu không được ghi vào log, audit hay case DB. Cần cài
`cryptography>=41` theo `requirements.txt`. Mã nguồn: `core/evidence/android_backup.py`,
`core/evidence/itunes_backup.py`, `qt/presentation/pages/analyze.py`.

* Tệp đính kèm (ảnh, video...) **không** được giải nén lúc phân tích; chỉ ghi nhớ vị trí trong archive và
  trích xuất trực tiếp vào thư mục xuất khi bạn bấm "Xuất".
* ZIP truy cập ngẫu nhiên nên rất nhanh. `.tar.gz` vẫn phải giải nén luồng một lần (do định dạng nén) nhưng không
  ghi dữ liệu thừa xuống đĩa. Với ảnh rất lớn nên ưu tiên `.zip` hoặc `.tar` không nén.
* SHA-256 file ảnh được tính song song trong lúc quét.
* Tùy chọn "Giải nén toàn bộ ảnh" vẫn còn nếu bạn cần toàn bộ cây thư mục.
* Nếu ảnh có cấu trúc khác với các quy tắc nhận diện, chỉnh `is_zalo_relevant` và hằng số trong `constants.py`.
* Tin nhắn còn được tìm thêm ở: `databases/<chủ tài khoản>/**.db` (mỗi hội thoại một DB), DB rời ngay trong `databases/`
  (`<id>.db`, `group_<id>.db`), DB chính `zalo` / `zalo.db` / `zalo.sqlite` (bảng `chat_content` của bản Zalo cũ, chỉ đọc khi
  DB hội thoại không cho tin nhắn nào để tránh nhân đôi) và cùng với `-wal`/`-shm` đi kèm. iOS: `Documents/chat_dbs/<uid>/`
  và `chat.sqlite` / `chatgroup.sqlite` với cùng nguyên tắc dự phòng.

## Cấu trúc

```
main.py                         điểm vào, MỘT cửa sổ Tk: Login -> MainView
zalo_analyzer/
├─ app/                         chỉ giao diện
│   ├─ login_view.py, main_view.py, widgets.py (bảng phân trang, hộp thoại chi tiết), theme.py,
│   │   query_worker.py (luồng truy vấn riêng), settings.py, auth.py (Firebase REST)
│   └─ controller.py            thread nền + queue; thread KHÔNG chạm widget
├─ core/                        không import Tkinter, test được độc lập
│   ├─ models.py                Account, Message, ParseResult, AttachmentSource
│   ├─ reporter.py              kênh log/tiến độ trung lập với UI
│   ├─ timeutil.py              UTC <-> múi giờ hiển thị
│   ├─ db/sqlite_reader.py      SQLiteSource: đọc trên bản sao, truy vấn tham số hóa
│   ├─ tasks.py, jobs.py        tác vụ nền chạy trong TIẾN TRÌNH riêng (phân tích / xuất / báo cáo)
│   ├─ store/case_store.py      case DB (SQLite): kết quả phân tích, truy vấn từng trang bằng SQL
│   ├─ evidence/                archive (đọc trực tiếp zip/tar), selection (quy tắc chọn file), fs_index,
│   │                           extractor (giải nén toàn bộ, an toàn), integrity (SHA-256, audit log)
│   ├─ parsers/                 binnet (TLV), bplist
│   ├─ platforms/               base (ZaloParser), common, android, ios, detector
│   └─ services/                analysis, dataframe, export, report
├─ config/constants.py          tên bảng/file, đường dẫn tương đối, nhãn cột
tests/                          dữ liệu SQLite giả lập cho từng biến thể schema
```

Pipeline: **Detect -> Locate -> Parse -> Normalize -> Present/Export**.
`DataFrame` chỉ xuất hiện ở `services/dataframe.py` (lớp trình bày).

## Thêm biến thể schema / nền tảng mới

1. Tạo (hoặc mở rộng) parser trong `core/platforms/`, kế thừa `ZaloParser`, trả về `ParseResult`.
2. Đăng ký nhận diện trong `platforms/detector.py`.
3. Thêm test với DB giả lập vào `tests/`.

## Pháp y

* Thời gian lưu **UTC**, hiển thị theo múi giờ chọn trên giao diện (nhãn múi giờ có trong tên cột).
* Hash SHA-256 file ảnh đầu vào, audit log (`audit_log.json`) và hash từng file xuất.
* DB gốc không bị chạm: được sao chép (kèm `-wal`/`-shm`) sang thư mục tạm trước khi đọc.
* Mỗi bản ghi có cột "Nguồn dữ liệu" (đường dẫn DB gốc).
* Chỉ xóa thư mục giải nén do chính công cụ tạo (có file đánh dấu), có xác nhận, và sau khi xuất xong.

## Bản đồ file cũ -> mới

| Cũ | Mới |
|---|---|
| `main.py` (class `Window`, ~600 dòng) | `app/main_view.py` + `app/controller.py` + `core/platforms/*` + `core/services/*` |
| `Login.py` | `app/login_view.py`, `app/auth.py` (cấu hình Firebase ra `config/firebase_config.json`) |
| `Connect_DB.py`, `SqliteDB.py` | `core/db/sqlite_reader.py` |
| `Scan_DB_Files.py` | `core/evidence/fs_index.py` |
| `BinNet_Analysis.py`, `Read_bin_file.py`, `bytedata.txt` | `core/parsers/binnet.py` (+ test trên chính mẫu của `bytedata.txt`) |
| `BPlist.py`, `Path_Zalo_iOS.py` | `core/parsers/bplist.py`, `core/platforms/ios.py` |
| `Extract_Zalo_iOS.py`, `Get_Data_iOS.py` | `core/platforms/ios.py` |
| `Extract_From_ZaloDB.py` | `core/platforms/common.py` (dùng chung Android/iOS) |
| `requirements.txt` | sửa: bỏ `zipfile`, bổ sung thư viện còn thiếu |

Có thể bỏ: `Dockerfile` (không phù hợp ứng dụng Tkinter), `source/azure.tcl` + `source/theme/` (không được dùng), `.idea/`, `*.spec` cũ.
Đặt `forest-light.tcl`, `forest-dark.tcl` cùng hai thư mục ảnh `forest-light/`, `forest-dark/` vào `themes/` (hoặc để ở thư mục gốc như cũ).
