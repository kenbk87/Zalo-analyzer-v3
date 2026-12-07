# 17. Làm sao biết mã còn đúng

Một công cụ giám định sai không báo lỗi. Nó chỉ đưa ra một báo cáo trông hợp lý với một tin nhắn không tồn tại. Vì vậy phần lớn công sức trong dự án này không nằm ở chỗ viết tính năng, mà ở chỗ chứng minh tính năng vẫn đúng sau mỗi thay đổi.

## 17.1 Bốn cổng kiểm tra

| Cổng | Công cụ | Câu hỏi | Ngưỡng |
|---|---|---|---|
| Lint | ruff | Mã có mẫu lỗi/lạc hậu không? | 0 lỗi |
| Kiểu | mypy | Gán sai kiểu, quên `None`? | 0 lỗi trên `core/` |
| Hành vi | unittest | Hành vi có đổi không? | 476 bài, 0 lỗi |
| Độ phủ | coverage | Còn nhánh chưa ai chạy? | ≥ 75 % |
^ Bốn cổng kiểm tra chạy trước mỗi lần bàn giao

```toml
[tool.ruff]
target-version = "py311"
line-length = 120
src = ["zalo_analyzer", "tests"]
extend-exclude = ["myenv", ".venv", "tools", "data"]
^ Cấu hình ruff (pyproject.toml)

Cấu hình này chứa hai quyết định đáng bàn:

- `extend-exclude = ["tools"]` — thư mục `tools/` (bao gồm công cụ dựng chính cuốn sách này) **không** được lint. Đó là chủ ý: công cụ nội bộ không nằm trong sản phẩm.
- `E501` bị tắt kèm chú thích "318 dòng hiện dài hơn 120; bật lại sau khi format toàn bộ mã nguồn". Đây là một khoản nợ kỹ thuật **được ghi lại tường minh** thay vì giả vờ không có.

```toml
[tool.mypy]
python_version = "3.11"
files = ["zalo_analyzer/core"]
check_untyped_defs = true
^ Cấu hình mypy: chỉ kiểm tra lõi, nhưng kiểm tra hàm không khai báo kiểu

Lý do chỉ kiểm tra `core/` được ghi trong `pyproject.toml`: *"tầng Qt kiểm tra bằng test giao diện, kiểu tín hiệu của PySide6 chưa đủ tốt để bật mypy cho cả trình bày"*. Đây là đánh đổi thực tế, không phải né việc. `check_untyped_defs = true` bảo đảm hàm thiếu khai báo kiểu vẫn được kiểm tra bên trong.

```toml
[tool.coverage.report]
skip_covered = true
skip_empty = true
fail_under = 75
^ Ngưỡng độ phủ — đặt thấp hơn mức thực tế để không chặn oan

Độ phủ thực tế hiện khoảng 79 % trên toàn bộ mã. Ngưỡng 75 % thấp hơn vài điểm so với mức hiện tại: đủ để chặn tụt giảm, không đủ để làm phiền vì một thay đổi nhỏ.

## 17.2 Ba loại bài kiểm thử, ba mục đích

| Loại | Ví dụ tệp | Kiểm tra điều gì |
|---|---|---|
| Đơn vị | `test_archive.py`, `test_leveldb.py` | Từng hàm, từng định dạng |
| Tích hợp | `test_recovery.py`, `test_services.py` | Đường ống thật trên dữ liệu thật |
| Golden | `test_golden_corpus.py` | Không có gì được đổi mà không ai biết |
^ Ba loại bài kiểm thử

## 17.3 Golden corpus — loại kiểm thử quan trọng nhất

```py tests/test_golden_corpus.py 1-12
^ Golden corpus: chạy đúng hàm mà giao diện gọi, so toàn bộ kết quả với kỳ vọng

Ý tưởng: đóng băng một ảnh bằng chứng nhỏ (`tests/corpus/android`, `tests/corpus/ios`) và **toàn bộ kết quả** của một lần phân tích bình thường vào `expected.json`. Từ đó, mọi thay đổi làm lệch bất kỳ con số nào — số tin nhắn, thứ tự, cột hiển thị, phân giải đính kèm, bản ghi phục hồi — đều bị chặn giữa chừng vì có sai khác.

Ưu điểm lớn nhất: nó kiểm tra **hàm thật** (`analyze_job`) chứ không phải một phiên bản rút gọn của nó. Đó chính là hàm mà giao diện gọi khi người dùng bấm "Phân tích".

Giá phải trả: mỗi khi cố ý đổi hành vi, phải chạy `python -m tests.test_golden_corpus --write` và **xem diff** trước khi chấp nhận. Nếu chấp nhận mà không xem diff, bài kiểm thử golden mất hết giá trị — nó chỉ còn ghi lại lỗi.

## 17.4 Vật chứng tổng hợp thay cho vật chứng thật

```py tests/ewf_fixture.py 1-6
^ Dựng ảnh E01 tổng hợp theo đặc tả — đủ để kiểm thử mọi nhánh đọc

Không thể commit ảnh ổ cứng thật vào Git. Cách làm ở đây: dựng ảnh **theo đúng đặc tả** (header 13 byte, các section, chunk nén) — đủ nhỏ để commit, đủ thật để kiểm tra bộ đọc. Cùng cách đó áp dụng cho NTFS (`ntfs_fixture.py`), RAM (`ram_fixture.py`), LevelDB (`leveldb_fixture.py`).

Điều này còn kiểm tra được nhiều nhánh khó: `ewf_fixture` dựng cả ba kiểu ghi offset (tương đối, tuyệt đối, `base_offset`) — đúng những biến thể đã phải xử lý ở chương 10.

## 17.5 Kiểm thử phục hồi bằng dữ liệu SQLite thật

```py tests/test_recovery.py 1-1
^ Nguyên tắc: dùng DB/WAL/journal do SQLite thật sinh ra, không mô phỏng

Dòng 1 là một cam kết kỹ thuật quan trọng: bài kiểm thử phục hồi không tự dựng byte giả lập mà **để SQLite sinh ra WAL và journal thật**. Lý do: phần mềm phải đọc đúng định dạng do SQLite tạo ra, không phải định dạng mà người viết kiểm thử tưởng tượng. Một bài kiểm thử mô phỏng sai định dạng sẽ "xác nhận" một bộ đọc cũng sai.

## 17.6 Độ phủ 79 % nói gì

Độ phủ đo dòng lệnh nào đã được chạy, không đo hành vi nào đã được kiểm tra. 79 % là con số tốt cho một dự án cỡ này, nhưng phải hiểu nó theo đúng nghĩa:

- Nhánh **không** được phủ thường là xử lý lỗi (tệp hỏng, khóa sai, ảnh không đọc được). Đó chính là những nhánh khó kiểm thử nhất — và cũng là nơi lỗi nguy hiểm nhất ẩn náu.
- Vì vậy trong dự án này, các nhánh lỗi quan trọng được kiểm thử **tường minh** bằng dữ liệu hỏng có chủ đích (tệp bị cắt cụt, HMAC sai, salt lạc), chứ không trông vào coverage.

## 17.7 Vì sao không `ruff format`

Một quyết định quy trình: mã **không** được format tự động toàn bộ. Lý do: mỗi lần format lại toàn bộ làm diff của mọi thay đổi sau đó khó đọc — và với một công cụ mà lịch sử thay đổi quan trọng ngang kết quả, việc đọc diff là kỹ năng cần bảo toàn.

## 17.8 Tóm tắt chương

- Bốn cổng: ruff (0 lỗi), mypy trên `core/`, 476 bài kiểm thử, coverage ≥ 75 % (thực tế ~79 %).
- Golden corpus chạy đúng `analyze_job` và so toàn bộ kết quả — bắt mọi thay đổi im lặng.
- Vật chứng tổng hợp được dựng theo đặc tả; phục hồi được kiểm thử bằng WAL/journal do SQLite thật sinh ra.
- Các ngoại lệ (E501, chỉ mypy `core/`, không format) đều được ghi lý do ngay tại cấu hình.