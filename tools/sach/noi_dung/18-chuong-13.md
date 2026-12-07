# 13. Thuật toán phục hồi: đối chiếu, phân loại, chống báo nhầm

Chương 12 nói dữ liệu cũ nằm ở đâu. Chương này nói phần mềm quyết định **cái nào được coi là bản ghi phục hồi** — và quan trọng hơn, quyết định thế nào để không báo nhầm.

## 13.1 Quy trình trong sáu bước

```txt
PRAGMA table_info  ->  TableSpec (cột, cột thời gian, rowid-alias)
       |
       +--> dữ liệu hiện hành của bảng  ->  bộ chỉ mục so sánh (RAM hoặc SQLite tạm)
       |
       +--> quét 6 nguồn: WAL (3 loại), journal, trang DB, freeblock, freelist
                        |
                        v
              giải mã từng ô -> 'dòng có hợp lý không?'
                        |           (số cột, mốc thời gian, khóa dương)
                        v
              so toàn bộ cột với dữ liệu hiện hành
                        |
                        v
        không còn trong bảng  ->  'deleted'
        còn nhưng nội dung khác  ->  'modified' (+ danh sách cột đổi)
^ Sáu bước của recover_deleted

## 13.2 `TableSpec`: bảng cần tìm dòng trông như thế nào

```py zalo_analyzer/core/recovery/sqlite_format.py 59-110
^ TableSpec và phép thử "hợp lý" — bộ lọc quan trọng nhất chống nhận nhầm

Hàm `plausible` là trái tim của hệ thống chống báo nhầm. Khi dò một vùng byte ngẫu nhiên, bộ đọc dễ "tìm thấy" một dòng giả. Ba phép kiểm tra ở đây loại bỏ gần như toàn bộ:

1. **Số cột** phải nằm trong khoảng `1..ncols`.
2. **Cột thời gian** phải là số nguyên trong khoảng `TS_MIN_MS` (2008-01-01) đến `TS_MAX_MS` (2100-01-01).
3. **Cột khóa** (bảng không có thời gian) phải là số dương hoặc chuỗi số.

Khoảng 2008–2100 không phải tùy tiện: Zalo ra đời năm 2012, và không chiếc điện thoại nào có tin nhắn Zalo năm 2200. Một "mốc thời gian" nằm ngoài khoảng đó gần như chắc chắn là số ngẫu nhiên trông giống thời gian.

## 13.3 So sánh bằng băm trên **toàn bộ** cột

```py zalo_analyzer/core/recovery/recover.py 178-184
^ Băm toàn bộ dòng (che cột rowid-alias) để so khớp nhanh

Hai quyết định ở đây:

- **Băm toàn bộ cột**, không chỉ vài cột quan trọng. Nhờ vậy phát hiện được cả thay đổi nhỏ như trạng thái gửi/xem — đúng loại thay đổi mà một người xóa dấu vết muốn sửa.
- **Che cột rowid-alias** (`masked`) trước khi băm. Cột `id INTEGER PRIMARY KEY` chính *là* rowid; nếu không che, cùng một dòng ở hai phiên bản trang sẽ có giá trị `id` khác nhau tùy cách đọc và bị coi là hai dòng.

## 13.4 Chống trùng: mỗi nội dung trang chỉ quét một lần

```py zalo_analyzer/core/recovery/recover.py 186-193
^ Bỏ qua trang có nội dung y hệt đã quét

WAL thường ghi lại đúng nội dung một trang của DB chính. Không chống trùng, mỗi dòng sẽ được báo hai lần. Ở đây dùng băm nội dung trang — đơn giản và đúng: hai trang giống hệt nhau thì mọi dòng trong đó cũng giống hệt.

## 13.5 Phân loại: `deleted` hay `modified`

```py zalo_analyzer/core/recovery/recover.py 195-229
^ consider() và _classify(): quyết định cuối cùng

Ba nhánh, đọc theo thứ tự:

1. **Dòng đã có trong dữ liệu hiện hành** → bỏ (không phải bản ghi phục hồi).
2. **rowid không còn** → `deleted`. Đây là trường hợp rõ ràng nhất.
3. **rowid còn, nội dung khác** → `modified`, kèm danh sách cột đã đổi và toàn bộ giá trị hiện hành. Lớp trình bày sau đó phân loại thành "Đã bị sửa/thu hồi" hay "Đổi thuộc tính" (chương 7).
^ Ba nhánh phân loại của _classify

## 13.6 Cái bẫy `rowid` bị tái sử dụng

Đây là một trong những lỗi pháp y khó thấy nhất, và phần mềm xử lý nó một cách tường minh:

```py zalo_analyzer/core/recovery/recover.py 219-227
^ rowid trùng nhưng gần như mọi cột khác: rowid đã bị cấp lại

Vì sao phải xử lý: SQLite cấp lại rowid đã giải phóng. Một dòng mới có thể mang đúng rowid của dòng cũ đã xóa. Nếu chỉ so rowid, phần mềm sẽ báo "dòng này bị sửa: nội dung trước là X, hiện là Y" — sai nghiêm trọng, và người đọc không có cách nào phát hiện.

Phép thử ở đây thực dụng: nếu `comparable >= 3` và số cột khác `>= comparable - 1` (tức là *hầu như mọi cột* đều khác), thì đó gần như chắc chắn **không** phải cùng một dòng bị sửa. Khi đó bản cũ được giữ nguyên là `deleted`, cờ `rowid_reused` bật, và `origin` được ghi thêm "rowid có thể đã được tái sử dụng". Người đọc thấy được cả bản ghi lẫn lý do.

## 13.7 Bảng không có cột thời gian

Danh bạ không có mốc thời gian. Nếu dùng phép thử "cột thời gian phải hợp lệ", mọi dòng danh bạ sẽ bị loại. Vì vậy `TableSpec` cho phép thay bằng **cột khóa**:

```py zalo_analyzer/core/recovery/recover.py 79-97
^ build_spec: cột thời gian hoặc cột khóa; rowid-alias chỉ khi khóa là INTEGER đơn

Nhờ đó phần mềm phục hồi được cả dòng danh bạ đã bị xóa — hữu ích khi đối tác đã bị xóa khỏi danh bạ nhưng tin nhắn vẫn còn.

> Cột khóa được kiểm tra "là số dương". Phép thử này yếu hơn phép thử thời gian rất nhiều, nên số dòng giả ngẫu nhiên có thể lọt vào cao hơn. Đó là lý do khi đọc bản ghi phục hồi của danh bạ, nên kiểm tra thêm tên và số điện thoại có hợp lý không.

## 13.8 Bộ chỉ mục trên đĩa khi bảng quá lớn

```py zalo_analyzer/core/recovery/recover.py 100-141
^ _LiveIndex: dùng SQLite tạm thay cho hai bản sao trong RAM

Bài toán: bảng có 500.000 dòng, cần trả lời hai câu hỏi cho mỗi ứng viên — "nội dung này còn sống không?" và "dòng hiện hành của rowid này là gì?". Cách ngây thơ giữ hai cấu trúc trong RAM, tốn hàng trăm MB.

Cách ở đây: ghi mọi dòng hiện hành vào **một CSDL SQLite tạm** (`live.sqlite`) và để SQLite trả lời hai câu hỏi đó qua chỉ mục. Ngưỡng `_LIVE_INDEX_ROWS = 50_000` quyết định khi nào dùng: bảng nhỏ thì giữ trong RAM cho nhanh, bảng lớn thì chuyển ra đĩa.

Đây là một mẫu thiết kế đáng nhớ: **dùng chính công cụ đã có làm cấu trúc dữ liệu của mình**, thay vì tự viết và tự tối ưu một cấu trúc mới.

## 13.9 Vì sao phải biết "trang này thuộc bảng nào"

Một cái bẫy tinh vi được xử lý trong `recover_deleted`: nếu quét mọi trang lá trong tệp mà không biết trang thuộc bảng nào, một trang của **bảng khác cùng số cột** sẽ được giải mã thành dòng của bảng này — sinh ra bản ghi "đã xóa" giả. Vì vậy tham số `root_page` (lấy từ `sqlite_master`) giới hạn phạm vi quét đúng cây b-tree của bảng, và `other_roots` đánh dấu những trang đang thuộc bảng khác để bỏ qua khung WAL/journal của chúng.

## 13.10 Tóm tắt chương

- `plausible()` lọc dòng giả bằng số cột, mốc thời gian 2008–2100, hoặc khóa dương.
- Băm toàn bộ cột (che rowid-alias) để phát hiện mọi thay đổi, kể cả trạng thái gửi/xem.
- Dedupe theo nội dung trang; ưu tiên bản ghi chính xác từ WAL/journal hơn bản dò từ freeblock.
- `rowid_reused` chặn kết luận sai "bị sửa" khi rowid đã bị cấp lại.
- `_LiveIndex` giữ bộ nhớ phẳng với bảng lớn; `root_page` chặn bản ghi giả từ bảng khác.