# Zalo Analyzer 3.0

Phân tích và xuất tin nhắn Zalo (Android / iOS) từ ảnh thiết bị đã trích xuất bằng Cellebrite, Oxygen...
Thiết kế bởi K3n.

## Cài đặt và chạy (virtual environment)

Windows:
```
setup_env.bat      # tạo .venv và cài thư viện (chỉ cần chạy một lần)
myenv\Scripts\python.exe main_qt.py
```
Linux/macOS:
```
./setup_env.sh
./myenv/bin/python main_qt.py
```
Thủ công: `python -m venv myenv`, kích hoạt, rồi `pip install -r requirements.txt`.

```
python main_qt.py      # ẩn console nếu chạy trực tiếp, không có terminal phía sau
pythonw main_qt.pyw    # bản không console, phù hợp để ghim/launcher
```
Khi chạy từ PowerShell/CMD, console thuộc terminal nên được giữ lại để xem log; dùng
`pythonw main_qt.pyw` nếu muốn mở hoàn toàn không có cửa sổ console. Ứng dụng dùng icon
khiên + vân tay + kính lúp cho mọi cửa sổ và taskbar.

Điền `apiKey` Firebase vào `config/firebase_config.json`. Nếu chưa có file này, chép từ
`config/firebase_config.example.json` (setup_env.bat / setup_env.sh làm tự động).
Đăng nhập dùng REST của Firebase qua thư viện chuẩn, không còn phụ thuộc `pyrebase4`.
Test: `python -m unittest discover -s tests -v`.
Biến môi trường `ZALO_ANALYZER_SKIP_LOGIN=1` bỏ qua đăng nhập (chỉ dùng khi phát triển).
Đóng gói: `pip install -r requirements-dev.txt`, rồi
`pyinstaller --noconsole --name ZaloAnalyzer --icon "zalo_analyzer/qt/presentation/theme/assets/app_icon.ico" --add-data "zalo_analyzer/qt/presentation/theme/assets;zalo_analyzer/qt/presentation/theme/assets" main_qt.py`
(Windows; copy kèm `config/` và `Report.docx`, giải nén hashcat vào `tools\` như dưới).

### hashcat (bộ nhị phân phát hành, không phải nguồn Git)

`tools/hashcat/` **không nằm trong Git** (đã bị `.gitignore` bỏ qua): đó là bản phát hành
Windows của hashcat, đóng gói thành `hashcat-8.1.0-win64.zip` gắn kèm mỗi bản phát hành.
Khi triển khai, giải nén ZIP vào `tools\`; ứng dụng tự tìm thấy, không cần cấu hình:

```powershell
Expand-Archive hashcat-8.1.0-win64.zip -DestinationPath tools -Force
```

Tạo lại ZIP khi phát hành, mã SHA-256, thứ tự tìm kiếm và cách cập nhật: xem
[`docs/hashcat.md`](docs/hashcat.md). Thiếu hashcat hoặc GPU thì hộp thoại dò mật khẩu tự
quay lại CPU, kết quả như nhau nhưng chậm hơn.

Thư mục dữ liệu chạy mặc định là `%LOCALAPPDATA%\ZaloAnalyzer` (đổi bằng
`ZALO_ANALYZER_DATA`); nếu không ghi được, ứng dụng lùi về `~/.zalo_analyzer`, rồi thư mục
tạm, cuối cùng mới đến `data/` trong repo (và chỉ khi chạy từ mã nguồn). Nhờ vậy chạy ứng
dụng hoặc test không sinh ra các thư mục rỗng trong project.

## Theme (QSS)

Giao diện dùng bảng màu và stylesheet **tích hợp**, không cần file nào:

* `qt/presentation/theme/tokens.py` — màu, khoảng cách, cỡ chữ, bo góc (sáng/tối).
* `qt/presentation/theme/qss.py` — stylesheet sinh từ token; đổi màu chỉ sửa `tokens.py`.
* `qt/presentation/theme/icons.py` — icon vẽ bằng QPainter + `assets/*.svg`; icon ứng dụng
  (`app_icon.ico`, `app_icon.png`) dùng cho cửa sổ, taskbar và `--icon` khi đóng gói.

## Kiến trúc chống treo giao diện

Phân tích là Python thuần (CPU-bound) nên không thể chạy trên luồng giao diện. Vì vậy:

1. **Tác vụ nặng chạy trên luồng công nhân** (`qt/infrastructure/job_runner.py` gọi `core/jobs.py`): phân tích, xuất, trích tệp.
   Luồng nền chỉ gửi về log, tiến độ và kết quả tóm tắt qua callback; UI nhận lại bằng Qt signal (`QueuedConnection`).
   Có nút **Hủy tác vụ**; nhiều tác vụ khác loại chạy song song (vd. xuất Excel trong lúc đang xem/tìm kiếm);
   lỗi trong luồng nền hiện thành hộp thoại, không làm treo ứng dụng.
2. **Kết quả đi qua file case DB** (`*.zalocase.sqlite`, lưu cạnh thư mục làm việc), không đi qua pickle. Giao diện chỉ truy vấn
   từng trang bằng SQL trong **một luồng truy vấn riêng** (SQLite nhả GIL khi chạy): 1 triệu tin nhắn mở trang trong 4-120 ms.
3. **Lọc, sắp xếp, đổi trang là bất đồng bộ**, yêu cầu cũ bị bỏ khi có yêu cầu mới ("mới nhất thắng"); tìm kiếm không phân biệt
   hoa/thường kể cả tiếng Việt. **Đổi múi giờ tức thì** (thời gian lưu mili-giây UTC, chỉ định dạng lại trang đang xem).
4. Log và tiến độ được **gom lại**, hàng đợi sự kiện chỉ được xử lý trong ngân sách ~12 ms mỗi chu kỳ 100 ms.
5. Kết quả được lưu: **Tệp > Mở kết quả đã lưu** mở lại ngay mà không phân tích lại.

Đóng gói .exe: chỉ cần PyInstaller như lệnh ở trên — ứng dụng không dùng `multiprocessing` nên không cần
`freeze_support()`.

## Giao diện

* **Bo tròn, mềm mại**: nút, tab, ô nhập, combobox, thanh cuộn, ô chọn, nút radio và thẻ đều bo góc theo `theme/tokens.py`
  (QSS + icon vẽ bằng QPainter), nên không cần file theme ngoài.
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
* Menu **Zalo Desktop** (thanh bên, nhóm *Thu thập*) là luồng riêng cho Zalo PC: trỏ tới ảnh ổ cứng và ảnh RAM, dò khóa UIN từ ảnh rồi phân tích — xem mục [Zalo Desktop (PC)](#zalo-desktop-pc).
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
* **Cửa sổ nhỏ**: mỗi trang nằm trong một vùng cuộn và luôn được cấp ít nhất kích thước tối thiểu của nó, nên thu nhỏ
  cửa sổ thì trang cuộn chứ các nút/ô nhập không còn chồng lên nhau; tiêu đề phụ trên header tự cắt bằng "…" (rê chuột
  xem đầy đủ), còn hai tùy chọn của trang Phân tích xếp dọc để vừa cửa sổ rộng 1080 px.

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
| Định nghĩa bảng trong `sqlite_master` cũ | Phát hiện bảng đã bị `DROP TABLE`; dựng lại danh sách cột từ câu `CREATE TABLE` cũ để phục hồi dữ liệu |

Phạm vi dò được giới hạn theo **cây b-tree của đúng bảng** (`rootpage` trong `sqlite_master`): trang lá của bảng
khác trong cùng file không bị giải mã thành dòng của bảng đang xét, và khung WAL/journal của một trang đang thuộc
bảng khác cũng bị bỏ qua. Nhờ vậy DB danh bạ có nhiều bảng cùng số cột không sinh bản ghi "đã xóa" giả. Không xác
định được `rootpage` (bảng đã bị `DROP`, DB hỏng) thì quay lại cách cũ: dò mọi trang lá.

Bảng **không có cột thời gian** (điển hình là danh bạ) vẫn phục hồi được: thay cho phép kiểm tra mốc thời gian,
cột khóa `uid` phải giải mã ra số dương và số điện thoại phải đúng dạng số.

Nếu bảng `ChatContent` đã bị `DROP TABLE`, công cụ vẫn đọc được định nghĩa cũ trong WAL/journal/freeblock, dựng lại
các cột rồi phục hồi các dòng còn dấu. Kết quả hiện trong tab Tin nhắn với ghi chú **bảng đã bị xóa khỏi schema hiện hành**
và nguồn phục hồi ghi rõ định nghĩa bảng được lấy từ đâu. Cơ chế tương tự áp dụng cho bảng danh bạ bị xóa:
công cụ dựng lại schema cũ và bổ sung số điện thoại vào danh bạ phục hồi.

Kết quả gắn nhãn rõ ràng trong cột **Trạng thái** và giải thích đầy đủ trong cột **Giải thích phục hồi**:

| Trạng thái | Ý nghĩa | Giải thích hiển thị |
|---|---|---|
| **Đã bị xóa** | rowid không còn trong CSDL hiện tại | "Tin nhắn này không còn trong cơ sở dữ liệu hiện tại (rowid N)." |
| **Đã bị sửa/thu hồi** | rowid còn nhưng **nội dung khác**; dòng phục hồi là nội dung TRƯỚC khi đổi | "Đây là nội dung TRƯỚC khi bị sửa hoặc thu hồi. Hiện tại trong cơ sở dữ liệu, tin này là: «…»" |
| **Đổi thuộc tính** | rowid còn, nội dung y nguyên, chỉ cột khác nội dung thay đổi | "«IsRead»: 0 → 1 (trước → hiện tại)" - nêu đúng cột và giá trị |

Ba nhãn này là **từ vựng đóng**, khai báo tại một chỗ trong `core/recovery/labels.py` (`STATUSES`): bộ lọc, thẻ thống kê,
màu bảng và các khoá `recovered_*` trong case DB đều sinh ra từ đó, nên thêm/bớt trạng thái không phải sửa giao diện.

**Chỉ kết luận từ sự kiện quan sát được.** "Đã bị xóa" chỉ dùng khi rowid vắng mặt trong bảng hiện hành; không suy đoán
"đã gửi"/"đã xem"/"đã xóa" từ tên cột hoặc giá trị cột (`Status`, `IsRead`, `cmd`...). Khi chỉ cột khác nội dung thay đổi,
nhãn là **Đổi thuộc tính**: phần giải thích nêu đúng cột và giá trị trước → hiện tại, kèm câu nhắc rằng ý nghĩa giá trị
chưa được kiểm chứng. Bảng `VALUE_LABELS` (nếu khai báo) chỉ diễn giải giá trị trong phần ghi chú, **không đổi nhãn**,
để bộ lọc và số liệu thống kê luôn khớp với nhãn hiển thị.

Cột **Nguồn phục hồi** cho biết vị trí tìm thấy (WAL khung #, trang DB...). Ô lọc dùng đúng nhãn đang lưu
trong CSDL (**Đã bị xóa**, **Đã bị sửa/thu hồi**, **Đổi thuộc tính**, **Chỉ bản phục hồi**); "đã sửa" và
"đã thu hồi" gộp chung vì dữ liệu chỉ phân biệt được nội dung đã đổi. Hai mục **Đã gửi** và **Đã nhận**
lọc theo chiều tin nhắn (cột Hướng: tin do chủ thiết bị gửi đi hay nhận về), không phải trạng thái phục hồi.
Dòng "đã xóa/sửa" tô đỏ, dòng "đổi thuộc tính" tô vàng nhạt; file Excel xuất ra cũng tô nền.
Hồ sơ do bản cũ tạo (schema ≤ 3) còn nhãn "Đã gửi"/"Đã xem" được quy về **Đổi thuộc tính** khi đọc và khi mở để ghi;
bộ lọc "Đổi thuộc tính" vẫn tìm được các dòng mang nhãn cũ đó.
Checksum WAL được kiểm tra đúng thuật toán của SQLite.

### Riêng Zalo Desktop / Zalo PC

Zalo PC xóa nội dung rất kỹ: đo trên DB thật cho thấy vùng trang đã giải phóng (freeblock), vùng trống trong trang,
freelist và khung WAL cũ đều đã bị ghi đè bằng 0 (`secure_delete` của SQLCipher), nên quét các nguồn đó **không tìm
thêm được bản ghi nào** — đây là lý do bản kê ghi 0 bản ghi đã xóa dù đã quét hàng nghìn DB.

Khi có người thu hồi tin, Zalo PC xóa hẳn dòng tin gốc và chỉ để lại một dòng thông báo riêng
`[Tin nhắn đã được thu hồi]` (cùng thời điểm, cùng người gửi) — thông báo này được đọc như tin nhắn bình thường
để đối chiếu, còn nội dung tin gốc không còn trong CSDL.

Lưu ý khi kết luận: cột `status` (1/2/3/4), `src` (7/10/13) và `cmd` (511/521/12500…) **không** dùng để nhận biết
tin đã xóa — tin có `status = 3, src = 13, cmd = 12500` vẫn hiển thị bình thường trong ứng dụng. Không gắn nhãn
"Đã bị xóa" dựa trên các cột này.

Giới hạn cần nêu trong báo cáo giám định:
* Nếu `secure_delete` bật (thường gặp), nội dung dòng xóa bị ghi đè bằng 0 nên chỉ còn phục hồi được từ các *phiên bản trang cũ*
  (WAL, khung cũ, trang DB cũ); việc dò vùng giải phóng không có kết quả.
* Dữ liệu bị ghi đè hoàn toàn thì không phục hồi được. Dòng dò từ vùng giải phóng không có rowid.
* Journal chỉ còn khi ảnh/ứng dụng giữ lại tệp `-journal`; nếu SQLite đã rollback xong hoặc journal đã bị xóa thì không còn dấu.
* Bản ghi dò từ freeblock không có rowid; với bảng danh bạ, phần header bị ghi đè có thể làm mất cột uid nên chỉ nhận bản ghi
  còn nguyên header (tránh ghép lệch cột).
* Nếu rowid đã được SQLite cấp lại cho một dòng khác, bản ghi cũ được xếp là **đã xóa** thay vì **đã sửa**, kèm ghi chú
  "rowid có thể đã được tái sử dụng" trong cột Nguồn phục hồi.
* Bảng đã bị `DROP TABLE` chỉ phục hồi được khi còn định nghĩa cũ hoặc trang cũ chưa bị ghi đè; nếu trang đã được
  tái sử dụng hoàn toàn thì không còn dữ liệu để phục hồi.
* Kết quả là *ứng viên phục hồi*; cần đối chiếu độc lập trước khi dùng làm chứng cứ.

Cách thu giữ đúng (chụp RAM, `pagefile.sys`, `hiberfil.sys`, thứ tự thao tác khi Zalo đang mở) và đánh giá khả năng
lấy được khóa UIN trong từng tình huống: [`docs/quy-trinh-thu-giay-zalo-pc.md`](docs/quy-trinh-thu-giay-zalo-pc.md).

Kho LevelDB của Zalo trên điện thoại (Lưu trữ web của WebView và KV riêng của ứng dụng: trạng thái đã xem, hàng đợi
gửi lại, token, bản ghi đã bị xoá) cùng giới hạn của nó: [`docs/leveldb-zalo-di-dong.md`](docs/leveldb-zalo-di-dong.md).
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

**Ảnh điện thoại rất lớn (hàng chục GB):** bước trích xuất dò luôn `Manifest.db` ngay trong lượt quét nên
không phải liệt kê toàn bộ ảnh trước; băm SHA-256 chạy sau khi trích xuất (song song với bước sắp xếp) và báo
tiến độ từng 5 %, nhờ vậy ảnh 73,5 GB vẫn hiện tiến độ ngay thay vì đứng ở 0 % trong im lặng. Chi tiết và
số đo: [`docs/anh-dien-thoai-lon.md`](docs/anh-dien-thoai-lon.md).

Ảnh Android Backup AES-256 và sao lưu iTunes **có mật khẩu** được phát hiện trước khi phân tích. Giao diện sẽ hỏi
mật khẩu đã đặt khi tạo bản sao lưu, giải mã trong bộ nhớ rồi tiếp tục pipeline bình thường. Hộp thoại kiểm tra
mật khẩu ở luồng nền nên giao diện không bị đóng băng, báo rõ **đúng** hoặc **sai** ngay sau khi nhập và chỉ đóng khi mật khẩu đúng.
Mật khẩu sai báo "Mật khẩu không đúng" bằng tiếng Việt; mật khẩu không được ghi vào log, audit hay case DB. Cần cài
`cryptography>=41` theo `requirements.txt`. Mã nguồn: `core/evidence/android_backup.py`,
`core/evidence/itunes_backup.py`, `qt/presentation/pages/analyze.py`.

Hộp thoại mật khẩu có thêm nút **Dò mật khẩu…** để thử tự động theo phạm vi có kiểm soát: mật khẩu phổ biến,
biến thể hoa/thường và hậu tố, PIN 4–6 số, từ điển văn bản (mỗi dòng một mật khẩu), mẫu `?d?l?u...` hoặc bộ ký tự
tùy chọn. Có thể dừng giữa chừng. Các nguồn được ghép theo thứ tự **Từ điển → Mẫu → Bộ ký tự → Phổ biến → PIN**;
số lần thử tối đa là **giới hạn tổng cho cả danh sách**, không phải cho từng nguồn. Hộp thoại hiển thị ước tính
phạm vi, cảnh báo khi giới hạn thấp hơn phạm vi và có nút **Theo phạm vi** để đặt giới hạn bằng ước tính.
Dò toàn bộ không gian mật khẩu dài vẫn rất chậm tùy số vòng PBKDF2 của ảnh; công cụ chỉ hiện số lần thử/tốc độ,
không ghi ứng viên hay mật khẩu tìm được ra log. Hộp thoại bố trí hai cột ngang — phạm vi/từ điển bên trái,
độ dài/GPU bên phải — để các tùy chọn quan trọng nhìn thấy cùng lúc; ô tích chọn có nền xanh và dấu kiểm khi bật.

Với danh sách ứng viên lớn, hộp thoại **tự tận dụng GPU qua hashcat**: Android Backup dùng mode `18900`,
iTunes/Finder dùng mode `14800`. Bản phát hành **đã kèm hashcat 8.1.0 cho Windows** trong
`tools/hashcat` (MIT, kèm `LICENSE.txt` và giấy phép thư viện), nên không cần tải hashcat hay chọn đường dẫn.
Ứng dụng ưu tiên bản kèm sẵn; nếu muốn dùng bản khác, chọn `hashcat.exe` bằng nút **Đổi…**, đặt
`HASHCAT_PATH`, hoặc thêm hashcat vào `PATH`. Nếu không có hashcat/GPU, hoặc danh sách quá nhỏ,
công cụ tự dò bằng CPU như trước. Ngưỡng chuyển sang GPU phụ thuộc mode: iTunes luôn dò bằng GPU
(PBKDF2 10 triệu vòng khiến CPU chỉ đạt ~0,2 H/s), Android dùng GPU từ 1.000 ứng viên.
Ngoài danh sách ứng viên ghi sẵn, hashcat tự sinh không gian **mẫu (mask)**, **bộ ký tự** và **PIN**
bằng chế độ mask/increment; từ điển có thể mở rộng bằng **rules** (`best66.rule` đi kèm) và ghép
**hậu tố (hybrid)** ngay trên GPU. Tùy chọn rules chỉ áp dụng khi dò bằng GPU; nếu phải quay lại CPU,
phần mở rộng này được bỏ qua (các nguồn còn lại vẫn chạy).
Khi chạy GPU, bảng **Tăng tốc GPU** hiển thị thiết bị, mức sử dụng, nhiệt độ, quạt, VRAM, xung nhịp, công suất và
tốc độ hash; các thông số này lấy từ hashcat và `nvidia-smi`. Số lần thử được cập nhật liên tục theo tiến độ
hashcat (hoặc ước tính từ tốc độ khi hashcat chưa báo tiến độ); khi tìm thấy, số lần thử lấy theo đúng vị trí
mật khẩu trong danh sách ứng viên. hashcat dùng `--session` ổn định kèm potfile trong
`%LOCALAPPDATA%\ZaloAnalyzer\work\hashcat`: lần dò sau bỏ qua phần đã thử, và khi bấm Dừng thì lần
chạy tiếp theo tự resume từ tệp restore. Thư mục này chứa **mật khẩu đã tìm ở dạng thô** (potfile) —
hãy bảo vệ máy và xóa thư mục khi không cần dò lại. Kết quả hashcat được xác minh lại bằng bộ giải mã
trước khi hiển thị.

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

## Zalo Desktop (PC)

Menu **Zalo Desktop** bám đúng luồng giám định: thu giữ ổ cứng (hoặc cả máy) đã cài Zalo Desktop, tạo **ảnh ổ cứng**
và **ảnh RAM**, rồi đưa cả hai vào công cụ. Người dùng chỉ trỏ tới ảnh — công cụ tự dò, không bắt chọn từng tệp.

1. **Ảnh ổ cứng** — nhận một trong bốn dạng:
   * **ảnh NTFS thô** (`.dd`, `.img`, `.raw`, `.001`…): đọc trực tiếp boot sector và bảng MFT để dựng cây thư mục,
     giải runlist kể cả tệp bị phân mảnh — không cần gắn ổ, không cần quyền quản trị và **không ghi gì vào ảnh**;
     bản ghi đã xóa không còn cờ in-use nên bị bỏ qua;
   * **ảnh E01/Ex01 (EWF)**: đọc trực tiếp phân đoạn EWF (kể cả ảnh chia nhỏ `.E01`, `.E02`… `.E99`, `.EAA`, `.EAB`…
     và EWF nén) — mỗi khối được giải nén tại chỗ rồi đọc ngẫu nhiên như ảnh thô, không cần `ewfexport` sang raw và
     không ghi vào ảnh; bảng chunk kiểu EnCase/FTK (mục cuối là vị trí *đầu* chunk cuối) và tên tệp dài (không dùng
     tên 8.3 như `_PRODU~1`) đều được xử lý nên ảnh FTK hơn 200 phân đoạn vẫn dựng đủ cây thư mục;
   * **thư mục đã trích xuất** (ví dụ `%APPDATA%\ZaloData` đã chép ra cho sạch hash);
   * **ảnh nén ZIP/TAR** chứa thư mục trên (giải nén tạm rồi xóa).
   Công cụ tự tìm `Database/_production/<UID>/Core/Message/*.db` và báo ngay số tài khoản, số DB hội thoại.
   Hộp thoại **Chọn ảnh…** để sẵn nhóm lọc gồm ảnh EnCase `.E01/.Ex01/.L01`, ảnh thô `.dd/.img/.raw` và ảnh nén,
   nên chọn thẳng được ảnh E01 (chọn phân đoạn đầu `.E01` — công cụ tự ghép `.E02`, `.E03`… kế bên).
   Ảnh càng lớn mở càng lâu (ảnh ~464 GB cần khoảng 20–30 giây để đọc hết bảng MFT); phần còn thiếu phân đoạn,
   nếu có, được báo ngay trên dòng trạng thái thay vì im lặng đọc sai dữ liệu.
   Việc mở ảnh có thanh tiến độ riêng ngay dưới dòng trạng thái của mục này; thanh của mục **Phân tích** chỉ chạy
   khi bấm **Bắt đầu phân tích**, nên mỗi lúc chỉ một thanh chuyển động và không lẫn giữa dò ảnh với phân tích.
2. **Khóa UIN** — hai nút dò tự động, cộng ô nhập tay:
   * **Dò khóa từ ảnh ổ cứng**: quét nhật ký `ZaloData/logs`, LevelDB (Local Storage, Session Storage, IndexedDB),
     tệp cấu hình và `pagefile.sys`/`hiberfil.sys`/`swapfile.sys` có trong ảnh; gom mọi chuỗi 32 hex ở cả dạng
     ASCII và UTF-16LE rồi thử lần lượt trên trang đầu DB thật trong ảnh;
   * **Dò khóa từ ảnh RAM**: quét toàn bộ ảnh RAM (ASCII + UTF-16LE — dạng chuỗi trong bộ nhớ Windows) và xác minh
     bằng DB lấy từ ảnh ổ cứng đang chọn.
   Chuỗi nằm cạnh `uin`/`dkey`/`cipher` được thử trước; mỗi ứng viên chỉ được coi là đúng khi giải mã được trang đầu
   DB (HMAC + header `SQLite format 3`) — không đoán và không suy ra từ UID. Đã có UIN thì chỉ cần dán vào ô khóa:
   đúng 32 ký tự hex là nút **Bắt đầu phân tích** bật ngay, không phải bấm **Kiểm tra khóa** trước (nút đó chỉ để
   chắc chắn trước khi chạy, hoặc khi khóa do người khác cung cấp); khóa sai sẽ được báo ngay ở dòng trạng thái và
   trong nhật ký. **Dừng dò** ngắt giữa chừng. Không có DB mẫu (chỉ có ảnh RAM) thì công cụ báo số ứng viên và
   **không** tự điền khóa chưa xác minh.
   Thanh tiến độ ngay dưới hai nút chạy suốt hai bước và luôn có chữ đi kèm: lúc **quét** hiện số GB đã đọc, số ứng
   viên đã gom và tên tệp đang đọc; lúc **thử khóa** hiện `đã thử/tổng` kèm ước lượng thời gian còn lại. Việc thử
   diễn ra ngay trong lúc quét (từng lô 32 ứng viên, song song trên số nhân CPU), không có trần 2.000 như trước:
   khóa đúng thường hiện ra sau vài giây và **tìm thấy là dừng quét ngay**, không đọc tiếp phần dữ liệu còn lại;
   không tìm thấy thì quét hết ảnh rồi thử nốt phần còn lại. Quét dùng `bytes.translate` + `find` thay cho ba lượt
   regex nên nhanh hơn khoảng 10–20 lần (ảnh thật ~135 MB/giây, 6,3 GB `hiberfil.sys` hết ~47 giây). Tệp
   `hiberfil.sys`/`pagefile.sys` trong ảnh vẫn có thể chiếm vài
   phút đầu — đó là lúc đọc dữ liệu thật, không phải treo: vẫn dừng được bằng nút **Dừng dò**.
3. **Phân tích** — chép các DB hội thoại từ ảnh ra thư mục làm việc **kèm `-wal`/`-shm`/`-journal`** và cả
   `Core/Index.db` (danh bạ, nhóm), giải mã
   cả DB lẫn WAL và journal bằng chính UIN, phát lại WAL theo đúng thứ tự commit như SQLite rồi giải nội dung tin
   nhắn: bỏ lớp escape JSON của cột `message` (`"\u0018A]Q…"`) rồi XOR bằng UIN, sau đó bóc lớp JSON của kết quả.
   Phần XOR làm theo từng **đơn vị mã UTF-16** đúng như Zalo (JavaScript) ghi, nên emoji (cặp surrogate)
   được trả lại nguyên vẹn thay vì thành ký tự lạ trong vùng private use. Tin rất ngắn (vài chữ, toàn emoji)
   có bản mã cũng toàn ký tự in được nên được nhận diện bằng việc bản giải là JSON hợp lệ (chuỗi/đối tượng).
   Từ `Index.db` lấy **tên liên hệ, số điện thoại** (bảng `friend`/`friends_info`, số dạng `84…` đổi thành `+84…`)
   và **tên nhóm** (`userId` bỏ tiền tố `g`, kèm tên thành viên nếu `memberIds` có `dName`), nhờ vậy cột
   Người gửi/Người nhận và tab Liên hệ có tên thật kèm số điện thoại; ai chưa có trong danh bạ thì lấy tên Zalo
   lưu ngay trên tin (`dName`) và chỉ khi vẫn không có mới hiện UIN. Trong nhóm, cột Người nhận là chính nhóm.
   Tin không phải văn bản được đọc thành câu chữ thay vì để JSON: **cuộc gọi** (`recommened.calltime`/
   `misscall`/`groupcall` → "Cuộc gọi thoại · 0:48", đồng thời đổ vào bảng Cuộc gọi với hướng, loại, thời lượng,
   kết quả), **nhãn dán**, **hình ảnh**, **tệp đính kèm** (tên tệp, loại, dung lượng), **liên kết**, **danh thiếp**
   (kèm số điện thoại) và **vị trí**; JSON gốc vẫn giữ nguyên ở cột `metadata` để đối chiếu. Giờ gửi lấy từ
   `sendDttm`/`localDttm`, người gửi/người
   nhận từ `fromUid`/`toUid` (`fromUid = 0` là tin của chính chủ máy), chuẩn hóa về mô hình tin nhắn chung và chạy
   nguyên quy trình tạo hồ sơ, tra cứu và xuất báo cáo. Tin
   nhắn chỉ còn trong WAL/journal (chưa kịp checkpoint) hoặc bản ghi đã xóa/đã sửa được phục hồi và gắn nhãn trong
   cột **Trạng thái** (audit ghi thêm mục `desktop_image` với số DB, tài khoản và thư mục đích).
4. **Tái dựng tiến trình từ ảnh RAM** — nút **Tái dựng tiến trình…** dò pool tag `Proc` trong ảnh RAM rồi tự học vị
   trí các trường `_EPROCESS` (`ImageFileName`, `UniqueProcessId`, `InheritedFromUniqueProcessId`, `CreateTime`)
   từ chính dữ liệu — không hard-code một bản Windows nào. Chuỗi `Proc` nằm trong mã/dữ liệu (không phải pool
   header) bị loại theo căn địa chỉ 4 byte và phiếu bầu trên mẫu trải đều toàn ảnh, nên ảnh có hàng nghìn chuỗi
   trùng vẫn học đúng bố cục. Bảng kết quả có PID, PID cha, tên tiến trình, giờ khởi tạo
   (theo múi giờ trong Cài đặt), địa chỉ đối tượng trong ảnh và nút **Sao chép bảng** để đưa vào biên bản. Thanh
   tiến độ hiển thị số GB đã quét trong lúc dò; nút **Xem bảng tiến trình…** mở lại bảng kết quả gần nhất (kể cả
   sau khi đã đóng cửa sổ), đổi ảnh RAM thì kết quả cũ được xoá để tránh nhầm nguồn.
   Bảng tiến trình không chỉ là danh sách tiến trình: nó trả lời câu hỏi **ảnh RAM giúp gì cho việc trích xuất và
   phục hồi dữ liệu Zalo trên ổ cứng**. Khung **Liên hệ dữ liệu Zalo trên ổ cứng** ở đầu bảng đối chiếu hai nguồn —
   tiến trình Zalo còn sống trong RAM (Zalo.exe, ZaloHelper.exe… kèm PID cha và giờ khởi tạo phiên), số tài khoản Zalo
   (UID) dò thấy trên ổ cứng và UIN đã xác thực — rồi nêu kết luận: RAM xác nhận Zalo đang chạy lúc chụp nên khóa UIN
   dò được trong RAM chính là khóa mở DB đã trích xuất từ ổ cứng; ngược lại nếu RAM không còn tiến trình Zalo thì khóa
   phải tìm từ nguồn khác. Cột **Liên hệ Zalo** đánh dấu từng dòng (Zalo — tiến trình chính/phụ), ô **Chỉ hiện N tiến
   trình Zalo** lọc bảng còn đúng phần liên quan, và nút **Dò khóa UIN từ ảnh RAM** chạy ngay lần dò dùng chính DB trên
   ổ cứng để xác minh khóa rồi đóng bảng.

Chi tiết kỹ thuật: DB hội thoại dùng SQLCipher 4 mặc định (trang 4096 byte, PBKDF2-HMAC-SHA512 256.000 vòng,
vùng dự trữ 80 byte cho IV + HMAC); khóa chính là PBKDF2(UIN, salt), khóa HMAC là PBKDF2(khóa chính, salt XOR 0x3A).
UID chỉ là ID hiển thị, **không thể suy ra UIN** — UIN 128 bit ngẫu nhiên do máy chủ cấp. Nếu có máy đang đăng nhập,
chạy Zalo với `--remote-debugging-port=9229`, mở `chrome://inspect` và đọc `UIN` trong `stateNode`/`memoizedProps.user`;
nếu không, dùng **Dò khóa từ ảnh ổ cứng** / **Dò khóa từ ảnh RAM** trên chính hai ảnh bằng chứng.

* **Bảo mật**: UIN mở được toàn bộ tài khoản. Công cụ chỉ giữ khóa trong bộ nhớ của trang, không ghi vào log,
  audit hay case DB (bài test `tests/test_desktop_key.py` và `tests/test_qt_desktop_page.py` kiểm tra điều này).
  Hãy coi UIN là vật chứng: ghi biên bản khi nhập, không chụp màn hình ô khóa (ô này ẩn ký tự, có nút **Hiện**).
* **Giới hạn**: phục hồi tin nhắn đã xóa phụ thuộc phần dữ liệu còn lại trong WAL/journal và vùng giải phóng của
  trang DB — vùng nào đã bị ghi đè thì không cứu được (bảng phục hồi có cột Nguồn để biết bản ghi đến từ đâu);
  bảng tiến trình RAM chỉ thấy những `_EPROCESS` còn dấu vết trong pool (kể cả đối tượng đã giải phóng hoặc PID đã
  được cấp lại, khi đó công cụ giữ bản ghi đầy đủ nhất và báo số bản trùng đã bỏ), ảnh RAM đã bị nén hoặc không phải
  Windows thì không dựng lại được. Bộ dò nhận cả header pool x64 (tag `Proc` cách `_EPROCESS` 12 byte) lẫn biến thể 8/4
  byte và chọn bố cục khớp dữ liệu nhất; nếu trường `ImageFileName` đã bị ghi đè, bảng vẫn liệt kê PID, PID cha, thời
  điểm (cột tên để trống) kèm ghi chú thay vì bỏ toàn bộ kết quả. Khi ảnh RAM không còn tiến trình Zalo nào, phần
  liên hệ dữ liệu Zalo nói rõ khóa UIN của tài khoản trên ổ cứng nên tìm từ pagefile.sys/hiberfil.sys hoặc ảnh RAM
  chụp lúc Zalo đang chạy, thay vì kỳ vọng vào danh sách tiến trình. Tên cột theo từng phiên bản Zalo nên parser chọn cột
  theo quy tắc mờ (cột chứa `message/msg/content`, `ts/time`, `fromUid/toUid`, `direction`); schema lạ thì báo rõ
  thay vì bịa dữ liệu.
* Hội thoại nhóm lấy ID từ tên DB (`g<ID>.db`); tin có cột chiều (`direction`/`isSent`) được gán người gửi/nhận
  theo chiều, các bản khác dùng cặp `fromUid`/`toUid`.

## Cấu trúc

Một giao diện PySide6 duy nhất trên lớp lõi dùng chung:

```
main_qt.py / main_qt.pyw        điểm vào PySide6 / bản không console
zalo_analyzer/
├─ core/                        lõi nghiệp vụ, không import Qt
│   ├─ db/sqlite_reader.py      đọc SQLite trên bản sao, truy vấn tham số hóa
│   ├─ evidence/                archive, selection, fs_index, extractor, integrity,
│   │                           Android Backup / iTunes Backup, password/gpu search,
│   │                           sqlcipher, desktop_key, ntfs (ảnh NTFS thô), disk_source
│   │                           (nguồn bằng chứng Zalo Desktop: ảnh ổ cứng/thư mục/ảnh nén)
│   ├─ parsers/                 binnet (TLV), bplist
│   ├─ platforms/               base, values, tables, contacts, common (đọc song song),
│   │                           android, ios, desktop, detector
│   ├─ recovery/                DB/WAL/journal, schema, coverage, labels
│   ├─ services/                analysis, dataframe, export, report
│   ├─ store/case_store.py      case DB (SQLite) và truy vấn từng trang
│   └─ models.py, reporter.py, timeutil.py, tasks.py, jobs.py, thumbnails.py
├─ qt/                          giao diện PySide6
│   ├─ domain/                  entity + protocol, không phụ thuộc Qt
│   ├─ application/             use case: analyze, export, report, dashboard...
│   ├─ infrastructure/          adapter: repository, auth, settings, report, job runner
│   ├─ presentation/            main window, pages (kể cả pages/desktop.py), dialogs,
│   │                           components, theme
│   ├─ bootstrap/app.py         tạo QApplication, icon, logging, theme
│   └─ context.py               composition root, đường dẫn dữ liệu
└─ config/constants.py          hằng số, đường dẫn, nhãn cột
tests/                          unittest theo tính năng; dữ liệu giả lập tạo trong temp
                                tests/corpus/ là golden corpus đã chốt (ảnh mẫu + expected.json)
docs/                           hướng dẫn, tài liệu phục hồi và so sánh công cụ
tools/hashcat/                  hashcat đóng kèm (không trong Git, phát hành dạng ZIP)
config/firebase_config.example.json
Report.docx                     mẫu báo cáo chính thức
```

Quy ước phụ thuộc của giao diện mới:

```
presentation -> application -> domain
infrastructure triển khai các protocol của domain
core/ không import Qt
```

Chia module trong `core/platforms/`: `values.py` (đổi kiểu giá trị thô), `tables.py` (đọc bảng tin nhắn,
dựng `Message`, nối phần phục hồi), `contacts.py` (dò và phục hồi danh bạ), `common.py` (đọc song song nhiều
DB hội thoại). Parser nền tảng chỉ khai báo tên cột và gọi các hàm này, không tự dựng `Message`.

Trạng thái phục hồi (`Đã bị xóa`, `Đã bị sửa/thu hồi`, `Đổi thuộc tính`) khai báo duy nhất ở
`core/recovery/labels.py`; bộ lọc, thẻ thống kê, màu bảng và khoá meta `recovered_*` đều sinh từ `STATUSES`,
nên thêm trạng thái mới không phải sửa giao diện và không lệch số liệu.

Thêm use case: khai báo protocol ở `qt/domain`, cài đặt ở `qt/application`, thêm adapter
ở `qt/infrastructure` và nối trong `qt/context.py`. Trang giao diện chỉ gọi use case,
không truy vấn DB trực tiếp. Dữ liệu chạy (case, cache, export) nằm ngoài repo tại
`%LOCALAPPDATA%\ZaloAnalyzer` hoặc `ZALO_ANALYZER_DATA`; thư mục `data/` chỉ là
phương án dự phòng và đã được bỏ qua bởi Git.

Pipeline: **Detect -> Locate -> Parse -> Normalize -> Present/Export**.
Giao diện đọc thẳng từ case DB bằng SQL (phân trang); `DataFrame` chỉ dùng khi
xuất dữ liệu (`CaseStore.to_dataframe`) và trong test (`services/dataframe.py`
làm oracle để so sánh kết quả).

## Kiểm tra chất lượng mã (lint / kiểu / độ phủ)

Ba chốt chặn, cấu hình chung trong `pyproject.toml`; cài công cụ bằng
`pip install -r requirements-dev.txt`.

```
myenv\Scripts\python.exe -m ruff check .                 # lint
myenv\Scripts\python.exe -m mypy                          # kiểu tĩnh cho core/
myenv\Scripts\python.exe -m coverage run -m unittest discover -s tests -t .
myenv\Scripts\python.exe -m coverage report               # ngưỡng fail_under trong pyproject.toml
```

* **ruff** — bộ luật `E, F, W, I, UP, B, C4, SIM`, tối đa 120 cột. `E501` tạm tắt vì mã
  cũ còn nhiều dòng dài; `--fix` sửa được phần lớn lỗi thứ tự import, cú pháp cũ,
  `zip()` thiếu `strict=`, `try/except/pass`… Các luật cố ý không áp dụng được ghi kèm
  lý do ngay trong `pyproject.toml`.
* **mypy** — chỉ kiểm tra `zalo_analyzer/core` (`files` trong `pyproject.toml`); tầng Qt
  được kiểm tra bằng test giao diện vì kiểu tín hiệu của PySide6 chưa đủ chặt. Chỗ nợ
  kiểu dùng `# type: ignore[<mã>]` có mã cụ thể, không tắt cả file.
* **coverage** — `fail_under = 75` (đo được ~77% toàn bộ, ~83% riêng `core/`). Thêm test
  thì nâng ngưỡng theo số đo mới; không hạ ngưỡng để "cho qua".

GitHub Actions chạy cả ba bước cho mỗi push/PR: `.github/workflows/quality.yml`.

## Bộ dữ liệu mẫu (golden corpus)

`tests/corpus/` giữ hai ảnh chứng cứ nhỏ đã chốt trong Git (`android/`, `ios/`) cùng
kỳ vọng `expected.json`. `tests/test_golden_corpus.py` chạy chính `analyze_job` mà giao
diện dùng, rồi so từng khóa: số tin/hội thoại/danh bạ/cuộc gọi, tin nhắn phục hồi, cột
hiển thị, toàn bộ dòng hiển thị và vị trí tệp đính kèm. Nhờ vậy mọi thay đổi làm lệch
kết quả phân tích đều bị phát hiện, kể cả khi không có test đơn vị nào cho trường hợp đó.

| Bộ dữ liệu | Bao phủ |
|---|---|
| `android/` | DB hội thoại 1-1 + nhóm, danh bạ (bảng + `phonecontactlist.bin`), tin bị xóa/sửa phục hồi từ WAL, tin có BinNet cuộc gọi, ảnh đính kèm có thật + ảnh đã mất, tệp rác ngoài phạm vi |
| `ios/` | `applicationState.db` (plist sandbox), `profile.sqlite` + `contact.sqlite`, DB hội thoại rời trong `chat_dbs/` (biến thể không có thư mục tài khoản) |

Test còn băm SHA-256 mọi tệp chứng cứ trước/sau khi phân tích để chắc chắn công cụ chỉ
đọc, không sửa ảnh gốc.

Khi cố ý đổi hành vi phân tích:

```
myenv\Scripts\python.exe tests\corpus\make_corpus.py          # chỉ khi đổi chính dữ liệu mẫu
myenv\Scripts\python.exe -m tests.test_golden_corpus --write   # ghi lại expected.json
```

Xem `git diff tests/corpus/expected.json` trước khi commit: mỗi thay đổi ở đó là một
thay đổi hành vi và phải giải thích được. Chi tiết từng bộ dữ liệu và lưu ý (không mở
trực tiếp `222.db` vì sẽ xóa WAL) nằm trong `tests/corpus/README.md`.

## Thêm biến thể schema / nền tảng mới

1. Tạo (hoặc mở rộng) parser trong `core/platforms/`, kế thừa `ZaloParser`, trả về `ParseResult`.
2. Đăng ký nhận diện trong `platforms/detector.py`.
3. Thêm test với DB giả lập vào `tests/`.

## Tương thích tệp hồ sơ (schema)

Mỗi case DB ghi phiên bản cấu trúc ở `meta.store_schema` (`CASE_SCHEMA_VERSION`
trong `core/evidence/manifest.py`). Khi mở hồ sơ:

| Tệp hồ sơ | Ứng dụng xử lý |
|---|---|
| Cùng phiên bản | Mở bình thường |
| Bản cũ hơn, hoặc không ghi phiên bản | Vẫn mở; toast + dòng "Tương thích tệp" trong panel nêu rõ. Chỉ đọc thì **không sửa** tệp |
| Bản mới hơn | **Từ chối mở** kèm hộp thoại "Hồ sơ không tương thích" (bảng/cột khác nhau nên đọc vào là sai dữ liệu). Hồ sơ vẫn hiện trong danh sách với ghi chú |

Tệp cũ chỉ được nâng cấp khi ứng dụng thực sự ghi vào nó (thêm ảnh mẫu, sửa
thông tin hồ sơ): `_upgrade_store_schema()` bổ sung phần còn thiếu rồi cập nhật
`store_schema`. Khi tăng `CASE_SCHEMA_VERSION`, thêm bước bổ sung tương ứng vào
hàm đó và một test trong `tests/test_case_schema.py`.

## Pháp y

* Thời gian lưu **UTC**, hiển thị theo múi giờ chọn trên giao diện (nhãn múi giờ có trong tên cột).
* Hash SHA-256 file ảnh đầu vào, audit log (`audit_log.json`) và hash từng file xuất.
* DB gốc không bị chạm: được sao chép (kèm `-wal`/`-shm`) sang thư mục tạm trước khi đọc.
* Mỗi bản ghi có cột "Nguồn dữ liệu" (đường dẫn DB gốc).
* Chỉ xóa thư mục giải nén do chính công cụ tạo (có file đánh dấu), có xác nhận, và sau khi xuất xong.

## Bản đồ file cũ -> mới

| Cũ | Mới |
|---|---|
| script gốc một tệp (class `Window`, ~600 dòng) | `qt/presentation/main_window.py` + `qt/application/*` + `core/platforms/*` |
| `Login.py` | `qt/presentation/dialogs/login.py`, `qt/infrastructure/auth_service.py` (cấu hình Firebase ở `config/firebase_config.json`) |
| `Connect_DB.py`, `SqliteDB.py` | `core/db/sqlite_reader.py` |
| `Scan_DB_Files.py` | `core/evidence/fs_index.py` |
| `BinNet_Analysis.py`, `Read_bin_file.py`, `bytedata.txt` | `core/parsers/binnet.py` (+ test trên chính mẫu của `bytedata.txt`) |
| `BPlist.py`, `Path_Zalo_iOS.py` | `core/parsers/bplist.py`, `core/platforms/ios.py` |
