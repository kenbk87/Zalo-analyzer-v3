# Zalo Analyzer 3.0

Công cụ phân tích dữ liệu Zalo từ ảnh trích xuất của điện thoại (Android, iOS) và Zalo Desktop (PC).
Ứng dụng đọc tin nhắn, danh bạ, cuộc gọi, phục hồi bản ghi đã xóa/sửa, tạo hồ sơ vụ việc và xuất báo cáo.
Giao diện dùng PySide6. Thiết kế bởi K3n.

## 1. Cài đặt và chạy

Windows:
```
setup_env.bat
myenv\Scripts\python.exe main_qt.py
```
Linux/macOS:
```
./setup_env.sh
./myenv/bin/python main_qt.py
```
Hoặc thủ công: `python -m venv myenv`, kích hoạt, rồi `pip install -r requirements.txt`.

- `python main_qt.py`: chạy kèm console để xem log.
- `python main_qt.pyw`: chạy không có cửa sổ console.

### Đăng nhập

Chép `config/firebase_config.example.json` thành `config/firebase_config.json` rồi điền `apiKey` và `projectId` Firebase.
Đăng nhập dùng REST của Firebase qua thư viện chuẩn (không cần `pyrebase4`).
Danh sách tài khoản và vai trò được đồng bộ giữa mọi máy qua Firestore (xem mục **Tài khoản & phân quyền**).

- Mỗi lần mở ứng dụng đều phải đăng nhập lại; ứng dụng không tự đăng nhập tài khoản của lần trước.
- Chưa đăng nhập: vẫn xem, tìm kiếm, phục hồi dữ liệu bình thường.
- Đã đăng nhập: quyền thao tác theo vai trò được quản trị viên gán (xem mục **Tài khoản & phân quyền**).
- Tài khoản quản trị toàn quyền là `duc87bkhn@gmail.com` (cố định theo email, luôn có đủ quyền và không thể bị khóa).
- Danh sách tài khoản và vai trò lưu trên Firestore của Firebase nên mọi máy dùng chung; mỗi máy giữ thêm bản lưu tạm `users.json` trong thư mục dữ liệu để xem khi mất mạng.

Các vai trò cho tài khoản thường:

| Vai trò | Xem dữ liệu | Phân tích | Sửa / đóng / xóa hồ sơ | Xuất dữ liệu, đóng gói | Báo cáo (.docx / PDF) | Quản lý tài khoản |
|---|---|---|---|---|---|---|
| Quản trị viên (toàn quyền) | Có | Có | Có | Có | Có | Có |
| Quản lý | Có | Có | Có | Có | Có | Không |
| Người dùng | Có | Có | Không | Không | Không | Không |
| Chỉ xem | Có | Không | Không | Không | Không | Không |

Mỗi tài khoản có thư mục dữ liệu riêng trên máy (`accounts/<email>/`), gồm hồ sơ đã phân tích, sổ vật chứng, thư mục xuất dữ liệu và báo cáo. Tài khoản khác đăng nhập trên cùng máy không thấy dữ liệu của nhau. Chỉ **Quản trị viên** và **Quản lý** được xuất dữ liệu, đóng gói hồ sơ và tạo báo cáo; **Người dùng** chỉ xem và phân tích, **Chỉ xem** chỉ xem.

Tài khoản tự đăng ký bằng chức năng **Đăng ký** trong phần mềm (hoặc đăng nhập lần đầu khi chưa có trong danh sách) ở trạng thái **chờ duyệt**: chưa dùng được cho tới khi quản trị viên bấm **Duyệt** trên trang Tài khoản. Tài khoản do quản trị viên thêm thì dùng được ngay, không cần duyệt; khi được duyệt có vai trò **Người dùng**. Quản trị viên có thể thêm sẵn email, đổi vai trò, duyệt hoặc khóa tài khoản. Tài khoản bị khóa không đăng nhập được (hoặc mất quyền ngay nếu đang đăng nhập). Mọi thay đổi được ghi lên Firestore nên các máy khác nhận cùng danh sách và vai trò; vai trò mới được tải lại khi đăng nhập, khôi phục phiên hoặc bấm **Đồng bộ & làm mới** ở trang Tài khoản. Các thao tác đồng bộ và thao tác tài khoản chạy trên luồng nền, nút bị khóa trong lúc chờ nên giao diện không bị treo khi mạng chậm.

### Thư mục dữ liệu

Mặc định là `%LOCALAPPDATA%\ZaloAnalyzer` (đổi bằng biến môi trường `ZALO_ANALYZER_DATA`).
Nếu không ghi được, ứng dụng lùi về `~/.zalo_analyzer`, rồi thư mục tạm, cuối cùng là `data/` trong repo
(chỉ khi chạy từ mã nguồn). Thư mục này chứa case DB, evidence, cache, báo cáo và bản xuất.

### hashcat (tùy chọn, cho GPU)

`tools/hashcat/` là bản phát hành hashcat 8.1.0 cho Windows, **không nằm trong Git**.
Giải nén `hashcat-8.1.0-win64.zip` vào `tools\` trước khi dùng. Chi tiết: [`docs/hashcat.md`](docs/hashcat.md).
Thiếu hashcat hoặc GPU thì hộp thoại dò mật khẩu tự quay lại CPU.

### Đóng gói .exe

```
pip install -r requirements-dev.txt
pyinstaller --noconsole --name ZaloAnalyzer --icon "zalo_analyzer/qt/presentation/theme/assets/app_icon.ico" --add-data "zalo_analyzer/qt/presentation/theme/assets;zalo_analyzer/qt/presentation/theme/assets" main_qt.py
```
Khi triển khai, copy kèm `config/` và `Report.docx`; giải nén hashcat vào `tools\`.

### Chạy test

```
myenv\Scripts\python.exe -m unittest discover -s tests -v
```

## 2. Các trang và chức năng

Thanh bên có 12 trang (phím tắt `Ctrl+1` … `Ctrl+0`). `Ctrl+B` ẩn/hiện thanh bên. Mục **Tài khoản** chỉ hiện với tài khoản quản trị; mục **Tin nhắn** chỉ hiện khi đã đăng nhập.

### Tổng quan
- 4 thẻ số liệu: tổng hồ sơ, hồ sơ đang mở, tổng tin nhắn, số tin nhắn phục hồi.
- Biểu đồ tin nhắn 7 ngày qua và biểu đồ trạng thái hồ sơ (đang mở / đã đóng).
- Bảng hồ sơ gần đây (nhấp đúp để mở) và nhật ký vật chứng đã đăng ký.

### Hồ sơ vụ việc
- Danh sách hồ sơ có ô tìm kiếm, bộ lọc **Tất cả / Đang mở / Đã đóng**, cột ảnh mẫu và panel chi tiết.
- **Mở hồ sơ**: nhấp đúp một dòng để xem dữ liệu trong trang Dữ liệu vụ việc.
- **Đóng hồ sơ**: bắt buộc nhập lý do, ghi người đóng và thời điểm; có tùy chọn khóa sửa thông tin. Hồ sơ đã đóng vẫn mở, xem và xuất bình thường, và được xếp sau hồ sơ đang mở. Có nút **Mở lại hồ sơ**.
- **Sửa thông tin**: đổi tên, số hồ sơ, chủ thiết bị, thiết bị, giám định viên, nhãn, mức ưu tiên, ghi chú và ảnh mẫu. Mỗi lần sửa được ghi vào audit kèm giá trị trước → sau.
- **Lịch sử hồ sơ**: xem nhật ký audit, lịch sử chuyển trạng thái và kết quả kiểm tra toàn vẹn (manifest, SHA-256 ảnh gốc, chuỗi hash audit). Có thể sao chép JSON hoặc xuất nhật ký.
- **Xuất danh sách**: ghi các hồ sơ đang hiển thị ra CSV.
- **Xuất gói hồ sơ**: đóng gói case DB, các tệp `-wal`/`-shm`/`-journal`, manifest, `audit_log.json` và hướng dẫn vào một ZIP (không chứa ảnh gốc). Hiện SHA-256 của gói sau khi tạo.
- **Xóa hồ sơ**: chỉ xóa case DB (kèm sidecar) và thư mục giải nén do chính công cụ tạo (có dấu `.zalo_analyzer_extracted`). Ảnh gốc không bị đụng tới.

Các tác vụ nặng (kiểm tra toàn vẹn, đóng gói ZIP, xuất CSV) chạy trên luồng nền, nên cửa sổ không bị đứng.

### Bằng chứng
- Sổ đăng ký vật chứng gốc: đăng ký ảnh nén hoặc thư mục (có thể kéo thả), băm SHA-256 ở luồng nền.
- Chọn một dòng rồi bấm **Phân tích bằng chứng…** để chuyển sang trang Phân tích.
- **Mở case DB…** mở hồ sơ đã phân tích trong trang Dữ liệu (không thêm vào sổ vật chứng).

### Phân tích ảnh
- Nhận file `.zip`, `.tar`, `.tar.gz`, Android Backup (`.ab`), thư mục Zalo đã giải nén, thư mục sao lưu iTunes/Finder, hoặc file `.zip` của thư mục đó.
- Tùy chọn: phục hồi bản ghi đã xóa (bật sẵn) và giải nén đầy đủ ảnh nén (chỉ áp dụng cho `.zip`/`.tar`).
- Ảnh `.ab` hoặc iTunes có mật khẩu: hộp thoại hỏi mật khẩu, kiểm tra ở luồng nền. Có nút **Dò mật khẩu…** (từ điển, PIN, mẫu ký tự, bộ ký tự; dùng GPU qua hashcat khi có).
- Có thanh tiến độ theo từng bước, thời gian chạy, nút **Hủy** và ô nhật ký.
- Kết quả là một case DB mới; ứng dụng tự mở hồ sơ sau khi xong.

### Zalo Desktop
- **Ảnh ổ cứng**: nhận ảnh NTFS thô (`.dd`, `.img`, `.raw`), ảnh E01/Ex01 (EWF, kể cả chia nhỏ và nén), thư mục đã trích xuất, hoặc ZIP/TAR. Công cụ tự tìm DB Zalo trong ảnh, không ghi vào ảnh.
- **Ảnh RAM**: chọn ảnh RAM để dò khóa và tái dựng danh sách tiến trình.
- **Khóa UIN**: dò tự động từ ảnh ổ cứng hoặc từ ảnh RAM, hoặc nhập tay. Khóa chỉ được chấp nhận khi giải mã được trang đầu DB thật.
- **Phân tích**: giải mã DB, WAL và journal bằng UIN, đọc tin nhắn, danh bạ, nhóm và cuộc gọi.
- Khóa chỉ giữ trong bộ nhớ, không ghi vào log, audit hay case DB.

Cách thu giữ và giới hạn: [`docs/quy-trinh-thu-giay-zalo-pc.md`](docs/quy-trinh-thu-giay-zalo-pc.md).

### Dữ liệu vụ việc
- Chọn hồ sơ ở danh sách phía trên. Có 3 tab: **Tin nhắn**, **Danh bạ**, **Cuộc gọi**.
- Mỗi tab có ô tìm kiếm trong bảng. Tab Tin nhắn có thêm bộ lọc trạng thái (bản ghi phục hồi, chiều gửi/nhận).
- Dữ liệu đọc theo trang từ case DB (400 dòng mỗi lần, nút **Tải thêm**) nên mở được hồ sơ lớn.
- Bấm tiêu đề cột để sắp xếp các dòng đã tải; kéo vạch phân cách để đổi độ rộng cột.
- Nhấp đúp một dòng để xem chi tiết (nội dung đầy đủ, vị trí phục hồi, ghi chú, nguồn). Tin nhắn có tệp đính kèm thì có nút **Mở tệp đính kèm**.
- Chuột phải: **Xem chi tiết** hoặc **Sao chép dòng**.
- **Xuất…** (cần tài khoản có quyền xuất dữ liệu): chọn bảng dữ liệu (Tin nhắn, Danh bạ, Cuộc gọi, Hồ sơ tài khoản, Hội thoại, Nhật ký), định dạng Excel / CSV / HTML và thư mục đích. Tab Tin nhắn có tùy chọn sao chép tệp đính kèm. Mọi lần xuất được ghi vào audit.
- Khi xuất lỗi, bấm vào dải thông báo để xem đầy đủ nhật ký lỗi.

Giới hạn hiện tại: chưa có bộ lọc theo khoảng ngày hoặc theo hội thoại. Sắp xếp chỉ áp dụng cho các dòng đã tải về.

### Phục hồi dữ liệu
- Chọn case DB để xem các bản ghi đã xóa / sửa / đổi thuộc tính.
- Thẻ thống kê theo từng trạng thái, bộ lọc trạng thái, ô tìm kiếm.
- Bảng bản ghi phục hồi (nhấp đúp xem chi tiết) và bảng **Bản kê phục hồi** cho biết đã quét gì, giới hạn ở đâu; có nút sao chép.
- Hiển thị tối đa 3.000 bản ghi khớp bộ lọc.

### Lưu trữ web & KV
- Đọc kho LevelDB của Zalo: Local Storage, Session Storage, IndexedDB và KV ứng dụng (token, cấu hình, bản ghi đã xem, hàng đợi gửi lại).
- Lọc theo loại kho, theo token/phiên đăng nhập, hoặc bản ghi đã bị xóa.
- Đây là dữ liệu phụ để đối chiếu; tin nhắn vẫn nằm trong SQLite.

### Báo cáo
- Chọn hồ sơ, chọn mẫu Word (mặc định là `Report.docx`, có thể thay bằng mẫu riêng), chọn nơi lưu.
- **Tạo báo cáo**: tạo file `.docx` ở luồng nền, có tiến độ và nhật ký.
- **Xuất PDF tóm tắt**: tạo PDF trực tiếp bằng Qt (không cần mẫu .docx, không cần thư viện PDF ngoài), gồm metadata vụ việc, trạng thái, lịch sử trạng thái, phương pháp, giới hạn và kết quả kiểm tra toàn vẹn. Cũng chạy ở luồng nền.
- Cả hai chức năng đều cần đăng nhập.

### Tài khoản & phân quyền (chỉ quản trị viên)
- Đóng ứng dụng là thoát phiên đăng nhập: lần sau mở phải đăng nhập lại.
- Danh sách tài khoản kèm vai trò, trạng thái, cột **Trực tuyến** (tài khoản nào đang mở ứng dụng) và **Online gần nhất** (lần cuối tài khoản còn hoạt động).
- Nút **Xem** ở cột **Lịch sử phân tích** hiện các lần phân tích của từng tài khoản (thời gian, tên hồ sơ, tệp hồ sơ).
- Thêm tài khoản bằng email, mật khẩu và vai trò có sẵn (dùng được ngay): quản trị viên đặt mật khẩu, người dùng đăng nhập bằng email đó. Bỏ trống mật khẩu nếu chỉ muốn gán vai trò cho tài khoản đã có trên Firebase. Đổi vai trò; khóa / mở khóa; xóa tài khoản khỏi danh sách.
- Tài khoản tự đăng ký hiện nút **Duyệt**: chỉ sau khi quản trị viên bấm Duyệt thì tài khoản mới đăng nhập được.
- Tài khoản quản trị `duc87bkhn@gmail.com` luôn ở vai trò Quản trị viên, không có nút đổi vai trò hay khóa.
- Nếu chưa phải quản trị viên, trang chỉ hiện thông báo và không cho thao tác.

### Tin nhắn
- Quản trị viên chọn một tài khoản người dùng rồi nhắn tin; người dùng nhắn tin lại quản trị viên.
- Mỗi tài khoản có một hội thoại với quản trị viên, lưu ở bộ sưu tập `zalo_messages` (mỗi email người dùng một tài liệu).
- Bấm **Tải tin nhắn mới** hoặc chờ ứng dụng tự tải (mỗi 15 giây) để nhận tin nhắn từ máy khác.
- Có tin nhắn mới: menu **Tin nhắn** hiện số tin chưa đọc và ứng dụng hiện thông báo nổi, kể cả khi đang ở trang khác. Mở trang Tin nhắn thì tin được đánh dấu đã đọc.

**Đồng bộ giữa các máy (Firestore):** danh sách tài khoản và vai trò nằm ở tài liệu `zalo_accounts/directory`
trên Firestore của dự án Firebase (cấu hình bằng `projectId` trong `config/firebase_config.json`).
- Đăng nhập / khôi phục phiên: tự tải danh sách và vai trò mới nhất; tài khoản bị khóa từ máy khác sẽ không đăng nhập được.
- Quản trị viên sửa danh sách: phải ghi được lên Firebase thì thay đổi mới có hiệu lực (lỗi mạng thì hoàn tác và báo lỗi).
- Bấm **Đồng bộ & làm mới** ở trang Tài khoản để tải thay đổi từ máy khác.
- Yêu cầu tự đăng ký được ghi vào bộ sưu tập `zalo_pending` (mỗi email một tài liệu); quản trị viên đồng bộ sẽ thấy và bấm Duyệt, sau đó yêu cầu được xóa khỏi `zalo_pending`.
- Tin nhắn giữa quản trị viên và người dùng nằm ở bộ sưu tập `zalo_messages` (mỗi email người dùng một tài liệu).
- Trạng thái trực tuyến được ghi vào bộ sưu tập `zalo_presence` (mỗi email một tài liệu, có tín hiệu cập nhật mỗi phút khi ứng dụng mở; đóng ứng dụng hoặc đăng xuất thì ghi offline). Tài khoản không gửi tín hiệu quá 2,5 phút được coi là offline.
- Lịch sử phân tích được ghi vào bộ sưu tập `zalo_history` (mỗi email một tài liệu, giữ 200 lần gần nhất). Quản trị viên bấm **Đồng bộ & làm mới** để tải trạng thái và lịch sử từ Firebase.
- Mọi lời gọi Firebase của trang Tài khoản và khôi phục phiên chạy trên luồng nền; nút được khóa trong lúc chờ.
- Mất mạng: dùng bản lưu tạm `users.json` tại máy để xem quyền hiện có.

Cài đặt một lần trên Firebase Console:
1. Vào **Firestore Database**, tạo database (chế độ Production).
2. Vào tab **Rules**, dán và Publish:

```
rules_version = '2';
service cloud.firestore {
  match /databases/{database}/documents {
    match /zalo_accounts/directory {
      allow read: if request.auth != null;
      allow write: if request.auth != null
                   && request.auth.token.email == 'duc87bkhn@gmail.com';
    }
    match /zalo_pending/{email} {
      allow read: if request.auth != null;
      allow create, update: if request.auth != null
                   && request.auth.token.email.lower() == email;
      allow delete: if request.auth != null
                   && request.auth.token.email == 'duc87bkhn@gmail.com';
    }
    match /zalo_presence/{email} {
      allow read: if request.auth != null;
      allow write: if request.auth != null
                   && request.auth.token.email.lower() == email;
    }
    match /zalo_history/{email} {
      allow read: if request.auth != null;
      allow write: if request.auth != null
                   && request.auth.token.email.lower() == email;
    }
    match /zalo_messages/{email} {
      allow read: if request.auth != null;
      allow write: if request.auth != null
                   && (request.auth.token.email == 'duc87bkhn@gmail.com'
                       || request.auth.token.email.lower() == email);
    }
  }
}
```

Không có Rules này, việc đồng bộ sẽ báo lỗi quyền (trang Tài khoản hiện thông báo tiếng Việt).

### Cài đặt
- Tài khoản đăng nhập (đăng nhập / đăng xuất), hiển thị vai trò; quản trị viên có nút mở trang quản lý tài khoản.
- Giao diện Sáng / Tối (đổi ngay, lưu tự động).
- Múi giờ hiển thị: chọn theo tên vùng hoặc nhập giờ lệch; có đồng hồ xem trước. Dữ liệu gốc luôn lưu UTC.
- Xem đường dẫn dữ liệu và mở nhanh thư mục.
- Tạo lại mẫu báo cáo, dọn cache, khôi phục mặc định.

## 3. Định dạng đầu vào và phục hồi

- **Ảnh nén `.zip` / `.tar` / `.tar.gz`**: công cụ chỉ trích các tệp cần thiết (DB Zalo, `-wal`/`-shm`/`-journal`, tệp danh bạ `.bin`, `applicationState.db`…), không giải nén cả ảnh. Tệp đính kèm chỉ được trích khi mở hoặc xuất.
- **Android Backup (`.ab`)**: đọc luồng tar/zlib, lấy phần `apps/com.zing.zalo/...` rồi chạy parser Android.
- **Sao lưu iTunes/Finder**: đọc `Manifest.db`, dựng lại hộp cát Zalo rồi chạy parser iOS.
- **Zalo Desktop**: đọc trực tiếp ảnh NTFS thô hoặc ảnh EWF (E01/Ex01) mà không cần gắn ổ.
- **Phục hồi bản ghi**: quét trang DB, WAL (kể cả khung WAL cũ), journal, freelist, freeblock và định nghĩa bảng cũ trong `sqlite_master` (trường hợp `DROP TABLE`). Phạm vi dò giới hạn theo cây b-tree của đúng bảng cần đọc.
- **Nhãn phục hồi** (khai báo một chỗ trong `core/recovery/labels.py`):
  - **Đã bị xóa**: rowid không còn trong bảng hiện hành.
  - **Đã bị sửa/thu hồi**: cùng rowid nhưng nội dung khác; bản phục hồi là nội dung trước khi đổi.
  - **Đổi thuộc tính**: nội dung giữ nguyên, chỉ cột khác nội dung thay đổi.
- Kết quả phục hồi là ứng viên; cần đối chiếu trước khi kết luận. Dữ liệu đã bị ghi đè thì không phục hồi được.

Tài liệu thêm: [`docs/anh-dien-thoai-lon.md`](docs/anh-dien-thoai-lon.md), [`docs/leveldb-zalo-di-dong.md`](docs/leveldb-zalo-di-dong.md), [`docs/recovery-comparison.md`](docs/recovery-comparison.md).

## 4. Tệp đính kèm

- Cột `LocalPath` của tin nhắn được ghép với tệp thật trong ảnh theo tên tệp (không phân biệt hoa/thường).
- Nguồn media được dò ở nhiều vị trí (xem `ANDROID_MEDIA_ROOTS`, `DESKTOP_MEDIA_ROOTS`, `IOS_MEDIA_DIRS` trong `config/constants.py`), gồm cả thư mục Zalo Desktop (`ZaloData/media`).
- So khớp chịu được tên bị công cụ pháp chứng đổi: so tên đầy đủ, phần gốc tên (`.jpg` với `.jxl`) và tên đã làm sạch dấu.
- Khi xuất kèm đính kèm, tệp được chép vào `Attachments/<nhãn>/...`; cột File đính kèm trong Excel là liên kết tương đối tới tệp đó.
- **Mở tệp đính kèm**: tệp được trích vào thư mục cache của ứng dụng rồi mở bằng ứng dụng mặc định của hệ điều hành.

## 5. Cấu trúc mã nguồn

```
main_qt.py / main_qt.pyw        điểm vào có console / không console
zalo_analyzer/
├─ core/                        lõi nghiệp vụ, không import Qt
│   ├─ db/sqlite_reader.py      đọc SQLite trên bản sao
│   ├─ evidence/                archive, selection, extractor, integrity, manifest,
│   │                           android_backup, itunes_backup, password_search, gpu_search,
│   │                           sqlcipher, desktop_key, ntfs, ewf, disk_source, leveldb, web_storage
│   ├─ parsers/                 binnet (TLV), bplist
│   ├─ platforms/               android, ios, desktop, detector, tables, contacts, common
│   ├─ recovery/                wal, journal, recover, schema, sqlite_format, coverage, labels
│   ├─ services/                analysis, export, report, attachments, calls, dataframe, xlsx
│   ├─ store/case_store.py      case DB và truy vấn theo trang
│   └─ models.py, jobs.py, reporter.py, timeutil.py
├─ qt/
│   ├─ domain/                  entity và protocol
│   ├─ application/             use case: analyze, export, report, pdf, history, package...
│   ├─ infrastructure/          repository, job_runner, auth, settings, report template/pdf
│   ├─ presentation/            main_window, pages, dialogs, components, theme
│   ├─ bootstrap/app.py         tạo QApplication, icon, logging, theme
│   └─ context.py               composition root và đường dẫn dữ liệu
└─ config/constants.py          hằng số, đường dẫn, nhãn cột
tests/                          unittest; tests/corpus/ là golden corpus đã chốt
docs/                           tài liệu kỹ thuật
tools/hashcat/                  hashcat đóng kèm (không trong Git)
Report.docx                     mẫu báo cáo mặc định
```

Quy ước: `presentation -> application -> domain`; `infrastructure` cài đặt các protocol của `domain`.
Thêm trang mới: thêm mục vào `navigation.py`, tạo page trong `presentation/pages/`, nối vào `MainWindow`.
Giao diện dùng token màu và stylesheet sinh từ `qt/presentation/theme/tokens.py` và `qss.py`.

### Tác vụ nền

Phân tích, xuất dữ liệu, tạo báo cáo, kiểm tra toàn vẹn, đóng gói hồ sơ, xuất PDF và xuất danh sách
đều chạy trên luồng công nhân qua `qt/infrastructure/job_runner.py`. Luồng nền gửi sự kiện
(`log`, `progress`, `status`, `done`, `error`, `cancelled`) về giao diện bằng Qt signal.
Lỗi trong luồng nền hiện thành thông báo, không làm treo ứng dụng.

## 6. Kiểm tra chất lượng mã

Cấu hình trong `pyproject.toml`; cài công cụ bằng `pip install -r requirements-dev.txt`.

```
myenv\Scripts\python.exe -m ruff check .                 # lint
myenv\Scripts\python.exe -m mypy                          # kiểu tĩnh cho core/
myenv\Scripts\python.exe -m coverage run -m unittest discover -s tests -t .
myenv\Scripts\python.exe -m coverage report               # ngưỡng fail_under = 75
```

GitHub Actions chạy cả ba bước cho mỗi push/PR (`.github/workflows/quality.yml`).

### Golden corpus

`tests/corpus/` giữ hai ảnh mẫu nhỏ (`android/`, `ios/`) cùng kỳ vọng `expected.json`.
`tests/test_golden_corpus.py` chạy chính `analyze_job` rồi so số liệu, cột hiển thị, từng dòng và vị trí tệp đính kèm.
Khi cố ý đổi hành vi phân tích:

```
myenv\Scripts\python.exe tests\corpus\make_corpus.py
myenv\Scripts\python.exe -m tests.test_golden_corpus --write
```

## 7. Tương thích case DB

Mỗi case DB ghi phiên bản cấu trúc ở `meta.store_schema` (`CASE_SCHEMA_VERSION` trong `core/evidence/manifest.py`).

| Trường hợp | Ứng dụng xử lý |
|---|---|
| Cùng phiên bản | Mở bình thường |
| Bản cũ hơn, hoặc không ghi phiên bản | Vẫn mở; hiện cảnh báo tương thích. Chỉ đọc thì không sửa tệp |
| Bản mới hơn | Từ chối mở kèm hộp thoại giải thích (bảng/cột có thể khác) |

Tệp cũ chỉ được nâng cấp khi ứng dụng thực sự ghi vào nó (ví dụ thêm ảnh mẫu, sửa thông tin hồ sơ).
Khi tăng `CASE_SCHEMA_VERSION`, thêm bước bổ sung trong `case_store._upgrade_store_schema()` và test trong `tests/test_case_schema.py`.

## 8. Ghi chú pháp y

- Thời gian lưu theo UTC, hiển thị theo múi giờ đã chọn; nhãn cột có ghi múi giờ.
- Ảnh đầu vào được băm SHA-256. Manifest cạnh case DB ghi hash ảnh, số liệu phân tích và mốc thời gian.
- Audit log có chuỗi hash; mỗi lần xuất, sửa thông tin, đóng/mở hồ sơ đều được ghi lại.
- DB gốc không bị sửa: được sao chép (kèm `-wal`/`-shm`) sang thư mục tạm trước khi đọc.
- Mỗi bản ghi có cột nguồn (đường dẫn DB gốc hoặc vị trí phục hồi).
- Chỉ xóa thư mục giải nén do chính công cụ tạo (có tệp đánh dấu) và chỉ sau khi có xác nhận.
