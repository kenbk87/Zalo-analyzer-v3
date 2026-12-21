"""Domain entities cho lớp Qt.

Đây là những đối tượng độc lập với Qt và với zalo_analyzer.core. Use case và
adapter trao đổi qua các thực thể này để:
- presentation không cần biết chi tiết core;
- core có thể được thay bằng engine khác mà UI không phải đổi.

Các thực thể đều là dataclass bất biến (frozen=True) trừ khi có lý do chính
đáng. Trường chuỗi dùng "" thay cho None để tránh phải kiểm tra None ở UI.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from enum import Enum
from pathlib import Path
from typing import Any


# --------------------------------------------------------------------------- #
# Trạng thái tác vụ nền
# --------------------------------------------------------------------------- #
class JobStatus(str, Enum):
    """Vòng đời của một tác vụ nền: phân tích, trích xuất, xuất dữ liệu, báo cáo."""
    QUEUED = "queued"
    RUNNING = "running"
    DONE = "done"
    FAILED = "failed"
    CANCELLED = "cancelled"
    INTERRUPTED = "interrupted"  # tác vụ bị gián đoạn khi đóng ứng dụng


# --------------------------------------------------------------------------- #
# Bằng chứng (file ảnh nén / thư mục giải nén / case DB)
# --------------------------------------------------------------------------- #
@dataclass(frozen=True)
class Evidence:
    """Một mục bằng chứng được nạp vào hệ thống."""
    path: Path
    kind: str = ""           # 'archive' | 'folder' | 'case_db'
    sha256: str = ""
    size_bytes: int = 0
    added_at: str = ""       # ISO timestamp


# --------------------------------------------------------------------------- #
# Hồ sơ vụ việc
# --------------------------------------------------------------------------- #
def case_state_label(state: str) -> str:
    # Nhãn hiển thị thống nhất giữa dashboard, bảng hồ sơ và panel chi tiết.
    return "Đã đóng" if state in ("closed", "archived") else "Đang mở"


@dataclass(frozen=True)
class CaseSummary:
    """Tóm tắt một vụ việc trên dashboard."""
    case_path: Path
    name: str
    platform: str = ""        # Android | iOS
    messages: int = 0
    recovered: int = 0       # số bản ghi phục hồi (xóa / sửa / đổi thuộc tính)
    conversations: int = 0
    contacts: int = 0
    calls: int = 0
    sha256: str = ""
    created_at: str = ""
    updated_at: str = ""
    state: str = "" # 'active' | 'closed' | 'archived'
    note: str = ""
    officer: str = ""
    case_number: str = ""
    device: str = ""
    owner: str = ""
    closed_at: str = ""
    closed_by: str = ""
    close_reason: str = ""
    edit_locked: bool = False
    state_history: tuple[dict, ...] = ()
    tags: tuple[str, ...] = ()
    priority: str = "normal"
    sample_images: tuple[dict, ...] = ()
    thumbnail: bytes = b""     # PNG đại diện của ảnh mẫu đầu tiên (nếu có)
    schema_state: str = "ok"   # ok | older | missing | newer (xem CaseStore.schema)
    schema_warning: str = ""   # câu ngắn khi tệp do bản khác tạo ("" = bình thường)

    @property
    def is_closed(self) -> bool:
        # Hồ sơ đã kết thúc nhưng vẫn còn nguyên dữ liệu để tra cứu.
        return self.state in ("closed", "archived")

    @property
    def state_label(self) -> str:
        return case_state_label(self.state)

    @property
    def priority_label(self) -> str:
        return {"high": "Cao", "urgent": "Khẩn"}.get(self.priority or "", "Bình thường")

    @property
    def display_name(self) -> str:
        return (self.name or "").strip() or self.case_path.stem

    @property
    def info_rows(self) -> list[tuple[str, str]]:
        # Chỉ trả về trường đã điền để panel không hiện dòng trống.
        rows = [
            ("Số hồ sơ", self.case_number),
            ("Chủ thiết bị", self.owner),
            ("Thiết bị", self.device),
            ("Giám định viên", self.officer),
            ("Người đóng", self.closed_by),
            ("Đóng lúc", self.closed_at),
            ("Lý do đóng", self.close_reason),
            ("Nhãn", ", ".join(self.tags)),
            ("Ưu tiên", self.priority_label if self.priority != "normal" else ""),
            ("Ảnh mẫu", f"{len(self.sample_images)} ảnh" if self.sample_images else ""),
            ("Tương thích tệp", self.schema_warning),
        ]
        return [(label, value.strip()) for label, value in rows
                if value and value.strip()]


@dataclass(frozen=True)
class DashboardStats:
    """Số liệu tổng hợp cho màn hình chính."""
    total_cases: int = 0
    active_cases: int = 0
    closed_cases: int = 0
    total_messages: int = 0
    recovered_messages: int = 0
    total_calls: int = 0
    total_contacts: int = 0
    messages_7d: list[int] = field(default_factory=list)   # 7 số nguyên cho sparkline
    calls_7d: list[int] = field(default_factory=list)
    last_activities: list[dict[str, Any]] = field(default_factory=list)


# --------------------------------------------------------------------------- #
# Tin nhắn / danh bạ / cuộc gọi (dạng đã chuẩn hóa cho UI)
# --------------------------------------------------------------------------- #
@dataclass(frozen=True)
class MessageRow:
    """Một dòng trong bảng tin nhắn."""
    row_id: int
    time: str = ""
    direction: str = ""      # 'Gửi' | 'Nhận'
    status: str = ""         # nhãn trong core.recovery.labels (STATUSES): 'Đã bị xóa',
                             # 'Đã bị sửa/thu hồi', 'Đổi thuộc tính'; nhãn cũ đã được quy đổi khi đọc
    sender_name: str = ""
    receiver_name: str = ""
    content: str = ""
    attachment: str = ""
    conversation_name: str = ""
    sender_id: str = ""
    note: str = ""
    origin: str = ""


@dataclass(frozen=True)
class ContactRow:
    """Một dòng trong bảng danh bạ."""
    uid: str
    name: str = ""
    phone: str = ""
    messages: int = 0
    sent: int = 0
    last_ts: str = ""
    source: str = ""


@dataclass(frozen=True)
class CallRow:
    """Một dòng trong bảng lịch sử cuộc gọi."""
    ts: str = ""
    direction: str = ""
    peer_name: str = ""
    peer_id: str = ""
    call_type: str = ""
    duration: str = ""
    outcome: str = ""
    source: str = ""


@dataclass(frozen=True)
class PageResult:
    """Kết quả phân trang từ repository."""
    rows: list[tuple] = field(default_factory=list)
    total: int = 0
    offset: int = 0


# --------------------------------------------------------------------------- #
# Cấu hình tác vụ
# --------------------------------------------------------------------------- #
@dataclass(frozen=True)
class AnalyzeRequest:
    """Yêu cầu phân tích một mục bằng chứng."""
    source: Path
    work_dir: Path
    case_dir: Path
    recover: bool = True
    full_extract: bool = False # với archive: giải nén đầy đủ
    backup_password: str = "" # mật khẩu giải mã ảnh sao lưu; không ghi log/audit
    desktop_uin: str = ""     # khóa UIN của Zalo Desktop; không ghi log/audit, không lưu vào case DB
    # Thông tin hồ sơ do người dùng nhập ở biểu mẫu "Tạo hồ sơ".
    case_name: str = ""
    case_number: str = ""
    owner: str = ""
    device: str = ""
    officer: str = ""
    note: str = ""
    tags: tuple[str, ...] = ()
    priority: str = "normal"
    sample_images: tuple[Path, ...] = ()


@dataclass(frozen=True)
class ExportRequest:
    """Yêu cầu xuất dữ liệu một tab của case."""
    case_path: Path
    dest: Path
    fmt: str = "xlsx"            # 'xlsx' | 'html' | 'csv'
    dataset: str = "messages"    # messages | contacts | calls | profile | conversations | logs
    tz_hours: float = 7.0
    with_attachments: bool = False
    profile_uid: str = ""
    log_text: str = ""
    user: str = ""  # email người xuất (ghi vào audit log của vụ việc)
    owner_dir: Path | None = None  # thư mục hồ sơ của tài khoản đang đăng nhập


@dataclass(frozen=True)
class ReportRequest:
    """Yêu cầu tạo báo cáo .docx."""
    case_path: Path
    output: Path
    template: str = ""  # rỗng = dùng mẫu báo cáo trong dự án
    tz_hours: float = 7.0
    user: str = ""  # email người tạo báo cáo
    owner_dir: Path | None = None  # thư mục hồ sơ của tài khoản đang đăng nhập


# --------------------------------------------------------------------------- #
# Loại nền tảng (chỉ để hiển thị UI; logic nằm ở core)
# --------------------------------------------------------------------------- #
PLATFORM_LABELS = {
    "android": "Android",
    "ios": "iOS",
    "desktop": "Zalo Desktop",
}
