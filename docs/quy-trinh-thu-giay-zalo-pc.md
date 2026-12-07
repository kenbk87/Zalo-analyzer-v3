# Thu giữ và lấy dữ liệu Zalo PC từ ảnh ổ cứng

Tài liệu này trả lời một câu hỏi thực tế: **ảnh ổ C: được tạo khi máy đang chạy và Zalo đang mở thì có chứa khóa
UIN hay không, và nếu tháo ổ hoặc tắt máy thì còn lấy được không**. Nội dung bám sát những gì mã nguồn của công cụ
đã kiểm chứng (`core/evidence/desktop_key.py`, `core/evidence/sqlcipher.py`, `core/evidence/disk_source.py`) và
những giới hạn đã đo trên ảnh thật.

## 1. Khóa "UIN" là gì và vì sao phải tìm nó

CSDL hội thoại của Zalo PC là SQLCipher 4: mỗi trang 4096 byte, khóa dẫn xuất bằng PBKDF2-HMAC-SHA512 256.000 vòng,
passphrase là **chuỗi 32 ký tự hex** (trong mã nguồn gọi là UIN). Chuỗi này do máy chủ Zalo cấp khi đăng nhập,
**không thể tính** từ UID, số điện thoại hay mật khẩu, nên chỉ có hai cách: tìm thấy nó trong dữ liệu thu giữ, hoặc
lấy lại từ phiên đăng nhập/máy chủ (chỉ khi có quyền và chấp nhận làm thay đổi dữ liệu).

Độ tin cậy của việc "tìm thấy" rất cao vì khóa được **xác minh bằng mật mã**, không phải đoán: khóa đúng phải tạo
được HMAC-SHA512 64 byte khớp với thẻ HMAC ở cuối trang 1 của một DB hội thoại thật. Một chuỗi 32 hex ngẫu nhiên
không thể qua bước này. Công cụ chỉ báo "tìm thấy" sau khi qua kiểm tra toàn vẹn.

## 2. Khóa nằm ở đâu trên máy

Ứng dụng phải mở lại được CSDL sau khi khởi động, nên khóa buộc phải **được lưu bền trên đĩa** hoặc **lấy lại từ máy
chủ sau khi đăng nhập**. Trên các bản Zalo PC đã kiểm chứng, công cụ tìm thấy khóa trong những nguồn sau (thứ tự ưu
tiên khi dò):

| Nguồn | Chứa khóa khi nào | Ghi chú |
|---|---|---|
| Tệp cấu hình/nhật ký trong `ZaloData` | Thường xuyên | Khóa nằm gần các từ khóa `uin`, `dkey`, `cipher` |
| LevelDB của Chromium (`Local Storage`, `Session Storage`, `IndexedDB`) | Thường xuyên | Dạng ASCII hoặc UTF-16LE |
| CSDL không mã hóa của Zalo (lưu thông tin đăng nhập) | Tuỳ phiên bản | Bộ lọc thư mục bỏ qua đuôi `.db`; nếu nghi ngờ thì truyền thẳng tệp qua `extra_files` |
| `pagefile.sys` | Khi khóa từng nằm trong RAM và bị hoán đổi ra đĩa | Chỉ chứa một phần bộ nhớ, có thể bị ghi đè |
| `hiberfil.sys` | Khi máy đã ngủ đông (hibernate) | Là ảnh RAM đầy đủ, giá trị cao nhất khi máy đã tắt |
| Ảnh RAM | Khi Zalo đang/vừa chạy | Chứa khóa dạng ASCII và UTF-16LE |
| Registry + DPAPI | Tuỳ phiên bản | Khóa bị bọc, cần mật khẩu/NTLM của tài khoản để giải |

Công cụ dò tự động tệp văn bản/cấu hình/LevelDB trong phạm vi `ZaloData` và các tệp `pagefile.sys`, `hiberfil.sys`,
`swapfile.sys` trên ảnh (và cả ảnh RAM); **chưa tự giải DPAPI/registry** — nếu khóa bị bọc, phải xử lý ngoài công cụ rồi
nhập khóa vào. Đây là lý do quan trọng nhất khiến "có ảnh ổ" chưa chắc "có khóa".

## 3. Đánh giá theo từng tình huống

Ký hiệu: **Có** = khả năng cao tìm được khóa trên ảnh; **Có điều kiện** = phụ thuộc yếu tố ghi trong cột điều kiện;
**Không** = ảnh ổ một mình không đủ.

| # | Tình huống | Khóa trong ảnh? | Điều kiện / việc cần làm |
|---|---|---|---|
| 1 | Ảnh tạo khi máy đang chạy, Zalo đang mở (trường hợp hiện tại) | **Có** | Khóa chắc chắn có trong RAM; khả năng cao đã có bản trong `pagefile.sys` và tệp cấu hình/LevelDB. Dò ảnh trước, chụp RAM nếu còn cơ hội |
| 2 | Tắt máy bình thường rồi tháo ổ | **Có điều kiện** | Có nếu khóa được lưu bền dạng đọc được. Nếu chỉ nằm trong RAM và `pagefile.sys` đã bị xóa lúc tắt máy (chính sách *Clear virtual memory pagefile*) thì không |
| 3 | Ngủ đông (hibernate) rồi tháo ổ | **Có** | `hiberfil.sys` là ảnh RAM đầy đủ; dò khóa trong đó, xác minh bằng trang 1 DB trên ảnh đĩa |
| 4 | Sleep (S3) rồi rút điện/tháo ổ | **Có điều kiện** | RAM mất; chỉ còn `hiberfil.sys` nếu bật Fast Startup/hybrid sleep. Không có thì như tình huống 2 |
| 5 | Mất điện/tắt cưỡng bức | **Có điều kiện** | Như tình huống 2; thêm rủi ro NTFS dirty và DB đang ghi dở (WAL giúp đọc phần đã commit) |
| 6 | Rút ổ khi máy đang chạy (hot-remove) | **Có điều kiện** | Khóa vẫn nằm trên đĩa (pagefile/cấu hình), nhưng ảnh có thể không nhất quán; nên chụp lại hoặc dùng bản ảnh trước đó |
| 7 | Khóa bị bọc DPAPI (gắn tài khoản Windows) | **Có điều kiện** | Cần mật khẩu hoặc NTLM hash + SID + masterkey của tài khoản; không có thì không giải được, dù ảnh còn nguyên |
| 8 | Ổ bật BitLocker/TPM, không có khóa khôi phục | **Không** | Ảnh là dữ liệu mã hóa; phải có recovery key/PIN và quyền hợp lệ mới đọc được |
| 9 | Chỉ sao chép thư mục `ZaloData` (ảnh luận lý) | **Có điều kiện** | Mất `pagefile.sys`, `hiberfil.sys`, registry; chỉ còn cấu hình/LevelDB nếu đã sao chép đủ |
| 10 | Chỉ có ảnh RAM, không có DB mẫu | **Chưa xác minh** | Dò được nhiều ứng viên nhưng phải có ít nhất trang 1 của một DB mã hóa để biết khóa nào đúng |
| 11 | Đã đăng xuất Zalo trước khi thu giữ | **Có điều kiện** | Khóa/phiên có thể bị xóa; DB cũ có thể còn trong vùng chưa cấp phát (cần carve), rủi ro cao |
| 12 | Nhiều tài khoản Zalo trên một máy | **Có điều kiện** | Mỗi tài khoản một khóa; phải xác minh lần lượt với DB của từng thư mục `_production/<UID>` |
| 13 | SSD có TRIM/secure erase đã chạy | **Có điều kiện** | Không ảnh hưởng khóa đang dùng, nhưng làm mất dữ liệu cũ (DB đã xóa, bản ghi cũ) |
| 14 | Máy ảo/VHDX đang chạy | **Có điều kiện** | Ảnh VHDX không chứa RAM của máy ảo; cần snapshot hoặc ảnh RAM của máy ảo |

**Kết luận cho câu hỏi trực tiếp:** với ảnh chụp lúc Zalo đang mở, khả năng tìm thấy khóa rất cao — không phải vì
Zalo "ghi khóa ra đĩa" theo cách cố định, mà vì khóa từng nằm trong RAM, bị hoán đổi vào `pagefile.sys`, và thường
có bản sao trong cấu hình/LevelDB. Việc tháo ổ hay tắt máy **không xóa** những gì đã ghi xuống đĩa; nó chỉ xóa phần
còn trong RAM. Rủi ro thật nằm ở: khóa bị bọc DPAPI, ổ bị mã hóa, pagefile bị xóa khi tắt máy, hoặc ảnh không nhất
quán vì chụp lúc hệ thống đang ghi.

Đã kiểm chứng trên ảnh E01 thật của vụ việc mẫu (máy đang chạy, Zalo đang mở): ảnh mở được 1.937 DB hội thoại của
một tài khoản, và khóa 32 hex nằm nguyên dạng **trong LevelDB** (`.../Partitions/zalo/Local Storage/leveldb/*.ldb`)
— tức chỉ với ảnh ổ, không cần RAM, vẫn lấy được khóa khi máy đã tắt hoặc ổ đã tháo. `hiberfil.sys` trong ảnh đó
(6,3 GB) không chứa khóa này, cho thấy pagefile/LevelDB mới là nguồn quyết định chứ không phải ảnh RAM. Trên máy
khác, vị trí này có thể thay đổi theo phiên bản nên vẫn phải dò toàn bộ chứ không chỉ đọc một tệp.

## 4. Quy trình thu giữ

### Giai đoạn A — Chuẩn bị và ghi nhận hiện trường (trước khi chạm vào máy)

1. Kiểm tra thẩm quyền: quyết định/giấy tờ, phạm vi thu giữ, người chứng kiến; ghi rõ ai yêu cầu, ai thực hiện.
2. Chụp ảnh hiện trường: tổng thể máy, tem niêm phong, serial, ổ đĩa, màn hình đang mở Zalo (nếu được phép),
   đồng hồ hệ thống so với giờ thực (ghi cả hai), tình trạng nguồn (đang chạy/ngủ đông/tắt).
3. Ghi nhận: phiên bản Zalo, tài khoản đang đăng nhập, số tài khoản trên máy, BitLocker/TPM, chế độ ngủ đông,
   dung lượng/thương hiệu ổ, chính sách xóa pagefile khi tắt máy, thời điểm bắt đầu và kết thúc.
4. Chuẩn bị: write blocker, ổ đích đủ dung lượng, công cụ băm (SHA-256), bộ thu RAM (WinPmem/DumpIt), USB sạch,
   nhãn niêm phong, biên bản.

### Giai đoạn B — Khi máy còn chạy (ưu tiên cao nhất)

1. **Không** thoát Zalo, không đăng xuất, không cập nhật, không chạy dọn dẹp/khôi phục hệ thống.
2. **Chụp RAM trước** nếu có thể (RAM chứa khóa; mất RAM là mất cơ hội chắc chắn nhất). Băm ảnh RAM ngay sau khi
   tạo, ghi thời điểm và dung lượng.
3. Sao lưu riêng: `pagefile.sys`, `hiberfil.sys`, `swapfile.sys`, toàn bộ `ZaloData`, registry hive
   (`SAM`, `SECURITY`, `SYSTEM`, `SOFTWARE`, `NTUSER.DAT` của tài khoản), `$MFT`, `$LogFile`, `$UsnJrnl`, Event Logs.
4. Tạo ảnh vật lý (E01) hoặc ảnh luận lý thư mục ZaloData — ảnh live chấp nhận không nhất quán, phải ghi rõ trong
   biên bản; nếu được, tạo VSS snapshot trước rồi ảnh từ snapshot.
5. Ghi nhật ký thao tác: lệnh, thời điểm, công cụ, phiên bản, hash đầu ra; giữ nguyên thiết bị gốc.

### Giai đoạn C — Khi máy đã tắt / tháo ổ

1. Nếu máy còn bật và có quyền: **ngủ đông thay vì tắt hẳn** để giữ `hiberfil.sys`; sau đó tháo ổ.
2. Tháo ổ theo quy trình chống phóng điện; nối qua write blocker, không mount ghi.
3. Tạo ảnh E01 hoặc raw; băm nguồn và ảnh; niêm phong ổ gốc; lưu hash trong biên bản.
4. Nếu không tháo được (ổ hàn, TPM chặt): khởi động bằng USB giám định, tạo ảnh; chấp nhận RAM đã mất.

### Giai đoạn D — Phân tích

1. Kiểm tra hash, mount chỉ đọc, xác định phân vùng và thư mục `ZaloData`.
2. Trích DB hội thoại cùng `-wal`, `-shm`, `-journal` (thiếu WAL là mất các giao dịch gần nhất).
3. Dò khóa trên ảnh: quét chuỗi 32 hex quanh `uin/dkey/cipher` trong cấu hình/LevelDB/nhật ký, trong pagefile và
   hiberfil; xác minh bằng trang 1 của DB thật. Nếu có ảnh RAM, dò riêng và xác minh bằng DB trên ảnh đĩa.
4. Nếu chưa thấy khóa: kiểm tra registry/DPAPI (cần mật khẩu/NTLM), kiểm tra token đăng nhập chỉ khi được phép và
   ghi rõ đây là thao tác làm thay đổi dữ liệu.
5. Giải mã trên bản sao, đọc WAL/journal, phục hồi, tạo hồ sơ, xuất báo cáo kèm giới hạn.

### Giai đoạn E — Báo cáo và lưu trữ

- Ghi rõ khóa tìm thấy ở nguồn nào (tệp, vùng, thời điểm), cách xác minh, và những nguồn đã quét không có kết quả.
- Khóa là bí mật mở toàn bộ tài khoản: chỉ ghi trong phụ lục hạn chế, không đưa vào báo cáo phát hành rộng.
- Nêu giới hạn: không có khóa thì không giải mã; ảnh live có thể lệch; pagefile bị xóa/TRIM làm mất dấu cũ.
- Lưu hash, nhật ký, bản sao theo thời hạn hồ sơ.

## 5. Việc cần làm ngay với ảnh đã có

1. Kiểm tra ảnh có `pagefile.sys`/`hiberfil.sys` không. Nếu ảnh tạo lúc máy đang chạy, `pagefile.sys` gần như chắc
   chắn có; `hiberfil.sys` chỉ có khi bật ngủ đông.
2. Dò khóa trên ảnh (quét cấu hình/LevelDB/pagefile) và xác minh bằng trang 1 của một DB hội thoại.
   Kinh nghiệm từ ảnh mẫu: khóa nằm trong `Partitions/zalo/Local Storage/leveldb/*.ldb`, quét cấu hình/LevelDB là
   đủ; không cần RAM. Nhưng không được bỏ qua pagefile/hiberfil vì bản Zalo khác có thể không lưu khóa ra tệp.
3. Nếu chưa thấy: nếu máy vẫn đang chạy, **chụp RAM ngay**; nếu đã tắt, kiểm tra `hiberfil.sys` trước khi làm bất cứ
   thao tác ghi nào lên ổ.
4. Nếu khóa bị bọc DPAPI: thu thập hive + masterkey, đối chiếu mật khẩu/NTLM của tài khoản; không có thì ghi rõ
   "không giải được" thay vì kết luận "không có dữ liệu".
5. Luôn giải mã trên **bản sao**; không mở DB trực tiếp trên ảnh bằng công cụ có thể ghi (SQLite có thể tạo `-wal`,
   `-shm`, làm thay đổi vật chứng).

## 6. Sai sót thường gặp

- Tắt máy ngay khi thấy Zalo đang mở: mất RAM, mất khóa nếu khóa không lưu bền.
- Chỉ copy thư mục `ZaloData` mà bỏ `pagefile.sys`/`hiberfil.sys`/registry.
- Quên `-wal`: DB mở thấy nhưng thiếu tin mới nhất, thậm chí lỗi toàn vẹn.
- Mount ổ gốc ở chế độ ghi, hoặc mở DB trực tiếp bằng SQLite browser (tạo file phụ, đổi thời gian truy cập).
- Kết luận "không có khóa" khi thực ra khóa bị bọc DPAPI hoặc nằm trong ảnh RAM chưa thu.
- Không ghi hash/không niêm phong: mất giá trị chứng cứ dù dữ liệu đúng.

## 7. Mẫu ghi nhận tối thiểu

```
Vụ việc: ..............  Người thực hiện: ..............  Người chứng kiến: ..............
Thời gian bắt đầu/kết thúc (giờ máy + giờ thực): ..............
Thiết bị: model/serial/ổ (hãng, dung lượng, số sê-ri): ..............
Trạng thái: đang chạy / ngủ đông / tắt; Zalo: phiên bản, tài khoản, đang mở hay không.
Bảo vệ ổ: BitLocker/TPM (bật/tắt), có recovery key hay không.
Đã thu: ảnh RAM (tên tệp, dung lượng, SHA-256), pagefile.sys, hiberfil.sys, ZaloData, registry hive, ảnh ổ (E01/raw).
Hash nguồn / hash ảnh: ..............
Ghi chú sai lệch: ảnh live, NTFS dirty, tệp đang mở, ...
```

## 8. Liên hệ với mã nguồn

- Dò khóa: `core/evidence/desktop_key.py` — `find_uin()`, `find_uin_in_memory()`, `check_page()`.
- Xác minh/giải mã: `core/evidence/sqlcipher.py` — `verify_page1()`, `prepare_plain()`.
- Mở ảnh/ảnh nén/thư mục và dò nguồn chứa khóa: `core/evidence/disk_source.py` — `open_evidence()`,
  `text_sources()`, `find_key()`, `materialize()`.
- Đọc NTFS/E01: `core/evidence/ntfs.py`, `core/evidence/ewf.py`.
- Phân tích dữ liệu sau khi có khóa: `core/platforms/desktop.py` (DB hội thoại, XOR nội dung, WAL/journal).
