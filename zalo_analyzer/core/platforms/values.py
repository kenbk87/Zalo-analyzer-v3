"""Chuyển kiểu và tiện ích giá trị thô dùng chung cho mọi parser nền tảng."""
from __future__ import annotations

from pathlib import Path

from zalo_analyzer.core.db.sqlite_reader import SQLiteReadError, SQLiteSource
from zalo_analyzer.core.reporter import Reporter


def to_int(value) -> int | None:
    try:
        if value is None or isinstance(value, bool):
            return None
        if isinstance(value, bytes):
            value = value.decode("utf-8", "ignore")
        return int(str(value).strip())
    except (ValueError, TypeError):
        return None


def to_text(value) -> str:
    if value is None:
        return ""
    if isinstance(value, bytes):
        return value.decode("utf-8", "replace")
    return str(value)


def ts_to_ms(value) -> int | None:
    """Timestamp mili-giây (Zalo). Giá trị hỏng hoặc ngoài khoảng hợp lý (trước năm 3000) -> None."""
    try:
        ms = int(float(value))
    except (TypeError, ValueError, OverflowError):
        return None
    return ms if 0 < ms < 32_503_680_000_000 else None


def conversation_id_from_filename(path: Path) -> int | None:
    """'group_123.db' -> 123 ; '456.db' -> 456."""
    stem = path.stem
    if stem.startswith("group_"):
        stem = stem[len("group_"):]
    return to_int(stem)


def resolve_receiver(sender: int | None, conversation: int | None, owner: int | None) -> int | None:
    """Đối tác gửi đến chủ máy -> người nhận là chủ máy; ngược lại là hội thoại/nhóm."""
    if sender is not None and sender == conversation:
        return owner
    return conversation


def relative_source(path: Path, root: Path) -> str:
    try:
        return path.relative_to(root).as_posix()
    except ValueError:
        return str(path)


def safe_query(db: SQLiteSource, sql: str, reporter: Reporter, label: str, params=()) -> list[tuple]:
    """Chạy truy vấn; nếu lỗi/thiếu bảng thì ghi log và trả về danh sách rỗng."""
    try:
        return db.query(sql, params)
    except SQLiteReadError as exc:
        reporter.log(f"Bỏ qua {label}: {exc}")
        return []

