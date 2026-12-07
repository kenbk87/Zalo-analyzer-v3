# 10. Sao lưu và ảnh khác: Android Backup, iTunes, NTFS, E01, RAM

Không phải lúc nào cũng có ảnh Full File System. Trong thực tế, bằng chứng đến dưới năm dạng khác nhau, và mỗi dạng đòi hỏi một bộ đọc riêng. Nguyên tắc chung của phần mềm: **mọi bộ đọc đều đưa dữ liệu về cùng một cây thư mục quen thuộc**, để bộ phân tích Zalo không cần biết nguồn gốc là gì.

| Nguồn | Dạng | Dấu hiệu nhận biết | Bộ đọc |
|---|---|---|---|
| Android Backup | một tệp `.ab` | dòng đầu `ANDROID BACKUP` | `android_backup.py` |
| Sao lưu iTunes/Finder | thư mục | có `Manifest.db` + `Manifest.plist` | `itunes_backup.py` |
| Ảnh ổ cứng thô | `.dd`, `.img`, `.raw` | chữ ký `NTFS    ` | `ntfs.py` |
| Ảnh EnCase | `.E01`, `.Ex01` (+ phân đoạn) | tệp phân đoạn EWF | `ewf.py` |
| Ảnh RAM | `.raw`, `.mem`, `.dmp` | không có cấu trúc tệp | `ram_processes.py` |
^ Năm dạng nguồn bằng chứng và bộ đọc tương ứng

## 10.1 Android Backup (`adb backup`)

```py zalo_analyzer/core/evidence/android_backup.py 1-13
^ Định dạng .ab và cách đổi đường dẫn về cây quen thuộc

Điểm hay nhất của thiết kế này là quy đổi đường dẫn. Sao lưu Android dùng lược đồ `apps/<gói>/<miền>/...`, còn ảnh Full File System dùng `data/data/com.zing.zalo/...`. Thay vì viết một bộ đọc Android thứ hai, phần mềm đổi tên đường dẫn trong lúc trích xuất:

| Đường dẫn trong `.ab` | Đường dẫn sau khi quy đổi |
|---|---|
| `apps/com.zing.zalo/db/...` | `data/data/com.zing.zalo/databases/...` |
| `apps/com.zing.zalo/f/...` | `data/data/com.zing.zalo/files/...` |
| `apps/com.zing.zalo/ef/...` | `sdcard/Android/data/com.zing.zalo/files/...` |
| `apps/com.zing.zalo/sp/...` | `data/data/com.zing.zalo/shared_prefs/...` |
^ Quy đổi miền sao lưu Android sang cây Full File System

Nhờ đó `AndroidParser` chạy nguyên vẹn. Đây là nguyên tắc thiết kế lặp lại nhiều lần trong phần mềm: *chuẩn hóa đầu vào, không nhân bản mã xử lý*.

Ảnh `.ab` có mật khẩu dùng AES-256; phần mềm nhận diện trước và chỉ hỏi mật khẩu khi cần. Mật khẩu "chỉ tồn tại trong tiến trình, không ghi log".

## 10.2 Sao lưu iTunes/Finder

```py zalo_analyzer/core/evidence/itunes_backup.py 1-11
^ Sao lưu iTunes: tên tệp là SHA-1, đường dẫn thật ở Manifest.db

Điểm cốt lõi: trong thư mục sao lưu, tệp vật lý có tên là `fileID` = SHA-1 của `"domain-relativePath"`, xếp trong thư mục hai chữ số đầu (`ab/abcdef...`). Không có `Manifest.db` thì không biết tệp nào là gì.

Ba tệp cần đọc, và ba câu hỏi chúng trả lời:

| Tệp | Trả lời câu hỏi |
|---|---|
| `Manifest.plist` | Sao lưu có mã hóa không (`IsEncrypted`), và keybag giải mã |
| `Status.plist` | Trạng thái, ngày sao lưu, định danh thiết bị |
| `Manifest.db` | Bảng `Files`: fileID, domain, relativePath, cờ mã hóa |
^ Ba tệp điều khiển của sao lưu iTunes

Quy trình: ghép các `fileID` của ứng dụng Zalo thành cây `Documents/`, `Library/` quen thuộc, rồi trích xuất vào thư mục làm việc. Một lần nữa, `IOSParser` chạy được mà không cần sửa.

> Một chi tiết quan trọng của phần mềm: dấu hiệu "ảnh là sao lưu iTunes" được phát hiện trong *chính lượt quét trích xuất* (`stats.saw_manifest`, chương 9). Nhưng nó chỉ được dùng để chuyển hướng khi số tệp Zalo chọn được bằng 0 — nếu không, một ảnh Full File System có kèm `Manifest.db` (hiếm nhưng có) sẽ bị xử lý nhầm.

## 10.3 NTFS: đọc thẳng bằng bảng MFT

```py zalo_analyzer/core/evidence/ntfs.py 1-10
^ Bộ đọc NTFS tối thiểu: chỉ đọc, không thư viện ngoài

Trong NTFS, mọi tệp là một bản ghi trong bảng MFT. Bộ đọc lấy đường dẫn từ thuộc tính `FILE_NAME` (`0x30`), dữ liệu từ thuộc tính `DATA` (`0x80`) — và quan trọng: dữ liệu **nhỏ** được lưu ngay trong bản ghi MFT (resident), còn dữ liệu lớn nằm ở các cụm rời (non-resident).

Phạm vi được ghi rõ trong docstring: bỏ qua tệp nén NTFS/EFS, **không dựng lại tệp đã xóa**. Đây là một giới hạn có chủ đích và trung thực — việc dựng lại tệp đã xóa trên NTFS đòi hỏi phân tích `$Bitmap`, dữ liệu dòng và journal, và dễ cho kết quả sai nếu không có công cụ chuyên dụng.

## 10.4 Ảnh EnCase E01: đọc chunk theo yêu cầu

```py zalo_analyzer/core/evidence/ewf.py 1-20
^ Định dạng EWF: header 13 byte, section descriptor 76 byte, chunk 32 KiB nén zlib

Đoạn docstring này nói rõ lý do thiết kế: đọc *theo yêu cầu*, có bộ nhớ đệm vài chunk, nên mở được ảnh vài trăm GB mà chỉ tốn vài chục MB RAM.

Chi tiết đáng học nằm ở ba dòng cuối: *"Một số công cụ ghi offset tuyệt đối thay vì tương đối, nên reader thử lần lượt các cách hiểu và chọn cách đọc được chunk đầu tiên."* Đây là kỹ thuật pháp y thực dụng: khi đặc tả bị diễn giải khác nhau giữa các công cụ, hãy thử và **kiểm chứng bằng chính dữ liệu** thay vì tin vào một cách đọc.

## 10.5 Ảnh RAM: tìm tiến trình và khóa

RAM là nguồn manh mối đặc biệt: nó chứa khóa đang dùng, mật khẩu đã nhập, và tiến trình đang chạy. Phần mềm dùng hai cách:

```py zalo_analyzer/core/evidence/ram_processes.py 1-11
^ Tái dựng tiến trình từ ảnh RAM: dò pool tag, tự học offset theo phiên bản Windows

Bài học lớn ở đây là về **độ tin cậy của kết quả**: docstring viết rõ kết quả "chỉ là danh sách tiến trình còn dấu vết trong ảnh", không phải "trạng thái hệ thống tại thời điểm thu ảnh". Một kết luận kiểu "lúc thu ảnh Zalo đang chạy" chỉ đứng được khi có thêm bằng chứng khác, ví dụ thời gian tạo tiến trình và thời điểm thu ảnh.

`disk_source.py` gom các thao tác trên thành một giao diện thống nhất — dò thư mục `ZaloData`, lấy trang đầu một DB hội thoại để xác minh khóa, và dựng cây tối thiểu cho pipeline phân tích:

```py zalo_analyzer/core/evidence/disk_source.py 1-15
^ Nguồn bằng chứng thực tế: ảnh ổ cứng và ảnh RAM

## 10.6 Bảng so sánh: mất gì khi dùng nguồn nào

| Nguồn | Được | Không được |
|---|---|---|
| Full File System | Mọi tệp Zalo, WAL/journal, LevelDB | Không có dữ liệu đã xóa ngoài DB |
| Android Backup | DB + files + shared_prefs | Không có DB ngoài `com.zing.zalo` |
| iTunes (không mã hóa) | Documents/Library của Zalo | Thiếu tệp ngoài sandbox |
| Ảnh ổ cứng | Dữ liệu đã xóa ở mức tệp (nếu có công cụ), WAL/journal, RAM | Cần thời gian và kỹ thuật đọc FS |
| Ảnh RAM | Khóa, mật khẩu, tiến trình | Không có tin nhắn lịch sử |
^ So sánh khả năng của năm loại nguồn

## 10.7 Tóm tắt chương

- Mọi nguồn đều được quy đổi về cây thư mục quen thuộc, để một bộ phân tích Zalo dùng chung.
- `.ab` và iTunes không lưu đường dẫn thật; phải quy đổi qua bảng/tiền tố.
- NTFS và EWF được đọc trực tiếp bằng Python thuần, không cần thư viện ngoài.
- Ảnh RAM cho khóa và tiến trình, nhưng kết quả phải được đọc với giới hạn rõ ràng.