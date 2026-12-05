# hashcat đi kèm (bộ nhị phân phát hành)

Ứng dụng dùng hashcat để dò mật khẩu Android Backup (mode `18900`) và iTunes/Finder
keybag (mode `14800`) trên GPU. hashcat **không** là mã nguồn của dự án và **không** được
đưa vào Git: đó là bản phát hành chính thức, đóng gói thành ZIP gắn kèm mỗi bản phát hành
của Zalo Analyzer.

## Gói phát hành

| Mục | Giá trị |
|---|---|
| Tệp | `hashcat-8.1.0-win64.zip` |
| Kích thước | ~35 MB (2 784 mục) |
| SHA-256 | `2C94FCA86BCB30F943BCA0E5644CACBD54B963F3EBA74B46C4FBFD280E743A9F` |
| Nguồn gốc | `hashcat-8.1.0.7z` từ https://hashcat.net/files/hashcat-8.1.0.7z |
| Cấu trúc | mọi mục nằm dưới tiền tố `hashcat\` |
| Giấy phép | MIT (`LICENSE.txt`); thư viện đi kèm trong `docs/license_libs/` |

Trang chủ: https://hashcat.net/hashcat/ — mã nguồn: https://github.com/hashcat/hashcat.

## Giải nén

ZIP chứa thư mục `hashcat\`, nên giải nén trực tiếp vào `tools\`:

```powershell
Expand-Archive hashcat-8.1.0-win64.zip -DestinationPath tools -Force
# kiểm tra: tools\hashcat\hashcat.exe
Get-FileHash tools\hashcat\hashcat.exe -Algorithm SHA256   # phải là DCD55FBCD6E91F5A572FAA6C4AA03E2B87328D8539CD82A218508B29796E63C0
```

Phải giữ nguyên cấu trúc: `hashcat.exe`, `hashcat-8.1.dll`, các `*.dll` đi kèm,
`hashcat.hcstat2`, cùng các thư mục `modules\` (`module_18900.dll`, `module_14800.dll`),
`OpenCL\` (`m18900-pure.cl`, `m14800-pure.cl`), `rules\`, `charsets\`, `masks\`, `tunings\`,
`bridges\`, `feeds\`, `tables\`, `pcfg\`, `tokensets\`, `extra\`, `tools\`, `docs\`, `Python\`,
`Rust\`, và `LICENSE.txt` (bản gốc của hashcat đổi tên thành `README-upstream.md`).
Thiếu `modules\` hoặc `OpenCL\` thì hashcat không nạp được mode và ứng dụng quay về CPU.

## Tạo lại ZIP khi phát hành

```powershell
Compress-Archive -Path tools\hashcat -DestinationPath hashcat-8.1.0-win64.zip -Force
Get-FileHash hashcat-8.1.0-win64.zip -Algorithm SHA256
```

Ghi mã SHA-256 của ZIP vào mô tả bản phát hành để người dùng kiểm tra sau khi tải.

## Thứ tự tìm kiếm

1. Đường dẫn người dùng chọn (nút **Đổi…** trong hộp thoại dò mật khẩu, lưu ở `gpu/hashcat_path`).
2. Biến môi trường `HASHCAT_PATH`.
3. Bản kèm sẵn `tools\hashcat\` (cạnh `.exe` khi đóng gói, hoặc trong `sys._MEIPASS`).
4. `PATH`, `%USERPROFILE%\hashcat`, `C:\hashcat`, `C:\Program Files\hashcat`.

Không tìm thấy hashcat hoặc không có GPU: hộp thoại tự quay lại dò bằng CPU (chậm hơn
nhưng cho cùng kết quả), và danh sách dưới 10 000 ứng viên luôn dò bằng CPU vì thời gian
khởi động hashcat lớn hơn lợi ích.

## Khi cập nhật hashcat

1. Giải nén bản mới vào `tools\hashcat\` (giữ nguyên cấu trúc thư mục).
2. Chạy `tools\hashcat\hashcat.exe -I` để chắc chắn hashcat thấy GPU.
3. Chạy `tests\test_gpu_search.py` và, nếu có mẫu thật, đặt `HASHCAT_TEST_PATH` rồi chạy
   hai test GPU.
4. Tạo lại ZIP, thay tệp trong release và cập nhật mã SHA-256 ở trên.

Ứng dụng không gửi dữ liệu ra ngoài: ứng viên được ghi vào thư mục tạm, hashcat đọc từ đó
và trả kết quả qua tệp tạm; thư mục tạm bị xóa sau khi dò.
