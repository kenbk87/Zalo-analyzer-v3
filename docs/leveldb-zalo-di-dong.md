# Đọc kho LevelDB của Zalo trên thiết bị di động

Tài liệu này giải thích **khi nào LevelDB giúp ích cho việc trích xuất / phục hồi dữ liệu Zalo trên điện thoại**,
bộ đọc đã được xây dựng trong ứng dụng (`zalo_analyzer/core/evidence/leveldb.py` và
`zalo_analyzer/core/evidence/web_storage.py`) hoạt động ra sao, và những gì **không** lấy được từ đó.

## 1. Kết luận ngắn

| Câu hỏi | Trả lời |
| --- | --- |
| Tin nhắn Zalo nằm ở LevelDB? | **Không.** Phần lớn tin nhắn nằm trong SQLite (`ChatContent.db`, `chat_dbs/*.db`, `message.sqlite`…). Bộ đọc LevelDB chỉ bổ sung, không thay được bộ đọc SQLite. |
| Vậy LevelDB có ích gì? | **Có, ở vai trò dữ liệu phụ:** thông tin xác thực/phiên đăng nhập còn sót (có thể ăn theo tài khoản định danh, xác minh thiết bị có đăng nhập Zalo), cấu hình hội thoại, trạng thái đã xem/đã nhận, hàng đợi gửi lại, phiên E2EE, thống kê sticker, JSON đã cache và cả **bản ghi đã bị xoá nhưng chưa compaction** trong các tệp `.log`. |
| Có cần thiết để dựng lại tin nhắn? | Không bắt buộc, nhưng giúp đối chiếu chéo: một hội thoại “vừa đọc/vừa nhận” trong KV mà SQLite không còn dòng nào là dấu hiệu đáng chú ý. |

## 2. LevelDB xuất hiện ở đâu trong máy Zalo

### 2.1. Lớp web (WebView) — cả Android và iOS

* Android: `…/com.zing.zalo/app_webview/Default/Local Storage/leveldb/`, `Session Storage/leveldb/`, `IndexedDB/<origin>.indexeddb.leveldb/`.
* iOS: `Library/WebKit/WebsiteData/…` (WebKit). Lưu ý: **`LocalStorage` của WebKit trên iOS là SQLite**, không phải LevelDB; chỉ IndexedDB của WebKit là LevelDB (kèm tệp `.blob`).
* Trong Local Storage của Chromium mỗi khoá có dạng `_<origin>\x00<tên>`, giá trị thường là `\x00` + UTF-16LE hoặc `\x01` + UTF-8.

### 2.2. Kho KV riêng của Zalo iOS — dấu hiệu “CURRENT + MANIFEST”

Zalo iOS còn tự dùng LevelDB cho kho KV riêng, tên tệp là `*.kv` / `*.kvs` hoặc là thư mục có `CURRENT` +
`MANIFEST-*` + `*.log` + `*.ldb`. Đây mới là chỗ đáng khai thác hơn lớp web:

| Thư mục (trong container Zalo) | Ý nghĩa thực tế |
| --- | --- |
| `Documents/KVChat/ChatSeen/<uid>` | Trạng thái đã xem của hội thoại; khoá `LastMsg_<chatId>_<loại>` có khoá dạng được đánh dấu theo tin nhắn cuối. |
| `Documents/KVChat/ChatSetting`, `ChatCommon`, `LastSeen` | Cấu hình hội thoại, mốc thời gian truy cập gần nhất. |
| `Documents/KVChat/…/ChatMigrateStore`, `kItemListDBADSyncPC` | Dữ liệu di trú/đồng bộ danh sách chống trùng; có thể chứa ID hội thoại cũ. |
| `Documents/kvs/chat_retry_shared.kv` | Hàng đợi gửi lại (`ChatSending.resend_…`): tin nhắn được xếp lịch gửi nhưng chưa gửi xong. |
| `Documents/kvs/sticker_shared.kv` | Sticker đã dùng (bộ lớn nhất trong mẫu: ~15,9 MB). |
| `Documents/kvs/timeline_shared.kv`, `core_shared.kv`, `community_shared.kv`, `call_shared*.kv` | Timeline, lõi, cộng đồng, cuộc gọi. |
| `Documents/e2ee/{sessions,data}` | Phiên mã hoá đầu-cuối (giọng nói, không giải mã được nếu thiếu khoá). |
| `Documents/chat_dbs/zdb.kvs`, `zdb_ext.kvs` | Siêu dữ liệu CSDL tin nhắn (ánh xạ bảng/hội thoại). |
| `Documents/<uid>/fea_settings.kvs`, `Impressions*.kv`, `InstantExternalCacheData/prefs_<uid>.kv` | Cấu hình, bộ đệm. |
| `Documents/KVWork/*`, `GlobalSearch/<uid>/FTSKV`, `ZChannel/<uid>.kvs` | Công việc nền, chỉ mục tìm kiếm, kênh OA. |

## 3. Bộ đọc đã xây dựng

* `core/evidence/leveldb.py` — bộ đọc LevelDB thuần Python (không thư viện ngoài):
  * tệp log (32 KiB/khối, 7 byte header: CRC + độ dài + kiểu), ghép bản ghi nhiều mảnh (`FIRST/MIDDLE/LAST`);
  * `WriteBatch` bên trong log: `seq u64 + count u32 + (kiểu, key, value)`, hiểu cả bản ghi **xoá** (kiểu 0);
  * bảng `.ldb/.sst`: footer 48 byte, khối dữ liệu giải nén Snappy (Snappy viết tay), bảng restart;
  * giải mã khoá Local Storage của Chromium và giá trị `\x00/\x01`;
  * khối nén zstd (hiếm, của bản LevelDB mới) ⇒ báo `LevelDbError` chứ không đoán bừa.
* `core/evidence/web_storage.py` — bộ thu:
  * tìm thư mục LevelDB qua tệp `CURRENT` (kèm cửa sổ dự phòng theo đuôi `.log/.ldb/.sst` cho kho web);
  * phân loại `local_storage`, `session_storage`, `indexeddb`, `app_kv` theo đường dẫn;
  * `decode_blob` tự chọn ASCII/UTF-16LE/Latin-1 theo tỉ lệ ký tự đọc được — tránh đúng lỗi “mojibake” khi giá trị
    protobuf là ASCII nhưng bị giải như UTF-16;
  * gộp bản ghi theo (loại, origin, khoá): số thứ tự LevelDB quyết định, nên một bản **ghi xoá ở số lớn hơn** thì
    giữ đúng nghĩa là đã xoá (không “hồi sinh” giá trị cũ), còn giá trị ghi sau thời điểm xoá thì thắng;
  * phạm vi quét là **toàn bộ thư mục nguồn đã quét** (container iOS nằm ngoài `base_dir` mà parser iOS nhận),
    nên kho KV `Documents/KVChat`, `Documents/kvs`… vẫn được tìm thấy;
  * khoá `token` chỉ được gắn khi tên khoá gợi ý (token/cookie/auth/session/…) **và** giá trị trông như chuỗi xác thực,
    nhờ vậy `CleanSession…cleanTs` loại mốc thời gian không bị báo nhầm thành token;
  * giới hạn kích thước tệp 256 MiB, 50.000 bản ghi, 4.000 ký tự/giá trị; vượt giới hạn hay tệp hỏng đều được
    báo ở “Ghi chú” thay vì im lặng;
  * khi mở từ tệp nén (zip/tar/iTunes), bước chọn tệp giữ lại đúng tệp LevelDB (`CURRENT`, `MANIFEST-*`,
    `*.log`, `*.ldb`, `*.sst`, `*.kv`, `*.kvs`) bên trong thư mục Zalo — xem `is_zalo_relevant`.

Kết quả vào giai đoạn *“Thu kho LevelDB của Zalo”* của luồng phân tích, ghi bảng `web_storage` trong case DB
(schema **5**) và xem ở trang **Lưu trữ web** của giao diện (lọc theo loại kho, token, bản ghi đã xoá).

## 4. Kiểm chứng thực tế trên ảnh `IOS-AGENT-00008020-000364AC3C82002E`

Ảnh gồm `00008020-000364AC3C82002E.tar` (73,5 GB). Đoạn thử chỉ trích phần Documents/Library cần thiết
(KHÔNG ghi vào ảnh, chỉ đọc):

* Trong container Zalo có **33 thư mục LevelDB** (~28,8 MB) cùng **190 tệp SQLite** (~11,2 MB).
* Thử đọc 28 tệp thuộc 6 nhóm `KVChat`, `KVWork`, `kvs`, `chat_dbs`, `GlobalSearch`,
  `InstantExternalCacheData` (22,7 MB):
  * **2.960 bản ghi** (sau khi gộp), **23 bản ghi đã bị xoá** vẫn còn trong `.log`;
  * khoá tiêu biểu: `LastMsg_<chatId>_<loại>` (2.586), `recent_emoticon`, `sticker_info.*`, `ChatSending.resend_<uid>_<g|s>_<msgId>`
    (7 bản ghi, **tất cả đang là bản ghi đã xoá** → hàng đợi gửi lại đã được xử lý, nhưng ID tin nhắn vẫn còn),
    `Settings.<uid>_s_*`, `129481103_single_<uid>`, `CleanSession.<uid>`;
  * giá trị là `NSKeyedArchiver` (bplist) hoặc protobuf; phần đọc được đã tách thành chuỗi ASCII/UTF-16.
* Nội dung **không** thấy được: không có trường `msgId`/`content` dạng JSON như kỳ vọng, không có mốc thời gian
  dạng 10^12 trong các bản ghi đã đọc; **không có nội dung tin nhắn** trong 6 nhóm này.
* Phân loại sau khi thu: 2.937 mục dạng văn bản, 23 mục rỗng (chính là 23 bản ghi đã xoá), **0 mục được xếp là token** —
  ba khoá có chữ `Session` (`Settings.<uid>_g_cleanSession`, `Settings.<uid>_s_cleanSession`, `CleanSession.<uid>`)
  giữ giá trị bplist là mốc thời gian, không phải thông tin đăng nhập. Vì vậy với ảnh này, LevelDB **không** cho thêm
  nội dung tin nhắn hay thông tin xác thực; giá trị chính nằm ở danh sách hội thoại/người dùng (`LastMsg_*`, `0_<peer>_<uid>`)
  và hàng đợi gửi lại để đối chiếu với SQLite.
* Thư mục `Library/WebKit/WebsiteData` trong ảnh gần như rỗng (chỉ có `salt`), nên phần Local Storage/IndexedDB
  của WebView chưa kiểm chứng được trên ảnh này.

## 5. Giới hạn và lưu ý chứng cứ

1. **Không phải bảng tin nhắn.** Dữ liệu KV chỉ dùng để đối chiếu; không được ghi thành dòng tin nhắn trong báo cáo.
2. **Không đọc `.blob`** của IndexedDB (IndexedDB lưu giá trị lớn ngoài LevelDB) và **không đọc `.localstorage`** (SQLite của WebKit).
3. **Token/phiên là thông tin xác thực:** hiển thị được nhưng nên hạn chế sao chép, không đưa vào báo cáo công khai, không dùng để đăng nhập.
4. **Bản ghi đã xoá chỉ là ứng viên:** chúng nằm trong `.log` chưa compaction; giá trị có thể bị ghi một nửa. Bộ đọc giữ nguyên
   cờ “đã xoá” và tên tệp nguồn để người dùng tự đánh giá.
5. **Sự có mặt không chứng minh hành vi:** có bản ghi KV không có nghĩa là tin nhắn đã được gửi/nhận; phải đối chiếu SQLite.
6. **Ảnh phải còn đủ tệp:** nếu công cụ trích xuất chỉ chép `*.log` mà thiếu `CURRENT`/`MANIFEST-*`, bộ đọc vẫn đọc được tệp log
   nhưng việc nhận diện kho `app_kv` dựa vào `CURRENT`, nên hãy thu cả thư mục.

## 6. Xử lý sự cố

* Trang Lưu trữ web báo “không có bản ghi”: kiểm tra ảnh có `app_webview/` hoặc `Documents/KVChat` không, và thư mục LevelDB có tệp `CURRENT`.
* Số bản ghi ít hơn mong đợi: tệp `.ldb` lớn có thể nén zstd → ứng dụng bỏ qua và ghi chú; dùng `strings`/`ileapp` để đối chiếu.
* Case tạo bằng bản cũ: bảng `web_storage` được thêm tự động khi mở hồ sơ để ghi (thêm ảnh mẫu, sửa thông tin); để có dữ liệu, phân tích lại ảnh.
