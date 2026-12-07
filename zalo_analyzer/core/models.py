"""Mô hình dữ liệu chuẩn hóa, dùng chung cho mọi nền tảng."""
from __future__ import annotations

from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path


@dataclass(frozen=True)
class Account:
    """Tài khoản Zalo (chủ thiết bị)."""
    id: int
    name: str = ""
    source_dir: Path | None = None


@dataclass(slots=True)  # slots: giảm mạnh bộ nhớ khi có hàng triệu tin nhắn
class Message:
    sender_id: int | None
    conversation_id: int | None      # ID đối tác (chat 1-1) hoặc ID nhóm
    receiver_id: int | None          # người/nhóm nhận thực tế
    timestamp_ms: int | None         # mili-giây kể từ epoch, luôn là UTC
    content: str = ""
    local_path: str = ""
    binnet: str = ""                 # BinNet đã giải mã thành văn bản
    metadata: str = ""
    source_file: str = ""            # file DB nguồn, để truy vết trong báo cáo
    account_id: int | None = None
    status: str = ""                 # "" = còn trong DB; khác rỗng = tin nhắn phục hồi (đã xóa / bản cũ)
    origin: str = ""                 # vị trí tìm thấy (WAL khung #, trang DB...) của tin phục hồi
    note: str = ""                   # lời giải thích dành cho tin phục hồi (xóa? sửa? nội dung hiện tại?)
    binnet_detail: str = ""          # tham số kỹ thuật của BinNet (tách khỏi cột hiển thị chính)
    binnet_raw: bytes | None = None  # dữ liệu BinNet gốc, để kiểm tra cấu trúc khi cần

    @property
    def timestamp_utc(self) -> datetime | None:
        if self.timestamp_ms is None:
            return None
        return datetime.fromtimestamp(self.timestamp_ms / 1000, tz=UTC)


@dataclass(frozen=True)
class AttachmentSource:
    """Nguồn tệp đính kèm cần sao chép khi xuất: thư mục thật HOẶC một thư mục con trong file ảnh nén."""
    label: str                              # đường dẫn tương đối trong thư mục xuất, ví dụ 'Pictures/Zalo'
    path: Path | None = None                # chế độ thư mục
    archive: Path | None = None             # chế độ archive: file ảnh nén...
    archive_prefix: str | None = None       # ...và đường dẫn thư mục bên trong nó


@dataclass
class ParseResult:
    platform: str
    source_dir: Path
    accounts: list[Account] = field(default_factory=list)
    contacts: dict[int, str] = field(default_factory=dict)
    messages: list[Message] = field(default_factory=list)
    conversation_count: int = 0
    attachments: list[AttachmentSource] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)
    # tên tệp (chữ thường) -> (chỉ số nguồn đính kèm, đường dẫn tương đối): dùng để biết tệp đính kèm có trong ảnh không
    attachment_files: dict[str, tuple[int, str]] = field(default_factory=dict)
    # Tên tệp (chữ thường) mà tin nhắn nhắc tới qua LocalPath: chỉ giữ những nguồn đính kèm thật sự có tệp
    # được nhắc tới, nhờ đó có thể quét nhiều thư mục media mà không xuất thừa cả thư mục không liên quan.
    referenced_names: set[str] = field(default_factory=set)
    group_ids: set[int] = field(default_factory=set)      # ID nhóm: có tên trong danh bạ nhưng không phải liên hệ
    message_count: int = 0  # đếm ngay khi phát ra (có sink thì result.messages rỗng)
    recovery: dict = field(default_factory=dict)  # bản kê phục hồi (RecoveryCoverage.to_meta)
    phones: dict[int, str] = field(default_factory=dict)   # uid -> số điện thoại lấy từ danh bạ máy
    # Kho LevelDB của Zalo (Local Storage/IndexedDB của WebView và KV của ứng dụng): dữ liệu phụ, không
    # phải tin nhắn — giữ để đối chiếu và phục hồi bản ghi đã bị ghi đè.
    web_storage: list[dict] = field(default_factory=list)
    web_storage_summary: dict = field(default_factory=dict)

    def name_of(self, uid: int | None) -> str:
        return "" if uid is None else self.contacts.get(uid, "")
