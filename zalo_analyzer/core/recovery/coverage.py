"""Bản kê phục hồi (recovery coverage manifest).

Học từ cách iLEAPP/ALEAPP mô tả module: mỗi kết quả phục hồi phải nói rõ ĐÃ QUÉT GÌ,
ĐỌC ĐƯỢC GÌ và GIỚI HẠN Ở ĐÂU, để người kiểm định đánh giá được độ tin cậy thay vì
chỉ nhìn một con số tổng. Lớp này chỉ gom số liệu; việc quét vẫn do recover_deleted().
"""
from __future__ import annotations

import threading
from dataclasses import dataclass, field
from pathlib import Path

from zalo_analyzer.core.recovery.recover import RecoveryStats

MAX_NOTES = 120  # đủ giữ mọi cảnh báo thật nhưng không phình metadata của case DB

# Năng lực phục hồi của công cụ, in kèm mọi case để báo cáo tự mô tả (không phải suy đoán).
RECOVERY_CAPABILITIES = (
    "Đọc mọi trang lá của DB gốc, kể cả trang trong danh sách tự do (freelist) và vùng trống trong trang.",
    "Đọc mọi khung WAL: khung đã commit, khung chưa commit và khung của thế hệ trước còn sót lại.",
    "Đọc file journal rollback: bản cũ của trang trước khi bị sửa hoặc xóa.",
    "Đối chiếu toàn bộ cột nên phát hiện cả thay đổi trạng thái gửi/xem/thu hồi/thuộc tính.",
    "Phân biệt dòng bị sửa với trường hợp rowid được cấp lại cho dòng khác (tránh báo sai \"đã sửa\").",
    "Phát hiện bảng đã bị DROP qua sqlite_master cũ trong WAL, journal, freelist và vùng trống.",
)

RECOVERY_LIMITATIONS = (
    "Bản ghi đã bị ghi đè (secure_delete hoặc trang mới chồng lên) không thể phục hồi từ ảnh.",
    "WAL/journal phải còn đi kèm đúng DB; thiếu tệp phụ thì chỉ còn dữ liệu trong trang DB.",
    "Bản ghi dò từ vùng trống có thể thiếu cột (None) do phần đầu trang đã bị ghi đè.",
    "DB có nhiều bản sao khác nội dung trong cùng thư mục có thể cho bản ghi trùng.",
    "Bảng đã bị DROP chỉ phục hồi được khi còn định nghĩa cũ; trang đã bị tái sử dụng thì không còn dữ liệu.",
)


def _int(value) -> int:
    try:
        return int(value or 0)
    except (TypeError, ValueError):
        return 0


def _fmt(n) -> str:
    return f"{_int(n):,}".replace(",", ".")


@dataclass
class RecoveryCoverage:
    """Tổng hợp nhiều RecoveryStats của một lần phân tích (thread-safe)."""

    databases: int = 0
    db_pages_scanned: int = 0
    wal_frames: int = 0
    wal_stale: int = 0
    wal_uncommitted: int = 0
    journal_pages: int = 0
    journal_valid: int = 0
    freelist_trunks: int = 0
    deleted: int = 0
    modified: int = 0
    dropped_tables: int = 0
    skipped: int = 0
    notes: list[str] = field(default_factory=list)
    notes_dropped: int = 0
    _seen: set[str] = field(default_factory=set, repr=False, compare=False)
    _lock: threading.Lock = field(default_factory=threading.Lock, repr=False, compare=False)

    # -- ghi nhận ---------------------------------------------------------
    def scanned(self, source) -> None:
        """Đếm một DB đã xét (kể cả khi tắt phục hồi): phạm vi quét luôn được báo cáo."""
        key = str(source)
        with self._lock:
            if key not in self._seen:
                self._seen.add(key)
                self.databases = len(self._seen)

    def skipped_source(self, source, reason: str) -> None:
        with self._lock:
            self.skipped += 1
            self._note(f"{Path(source).name}: bỏ qua - {reason}")

    def add(self, stats: RecoveryStats, source: str = "") -> None:
        """Gộp số liệu của một DB (gọi được từ nhiều luồng đọc hội thoại)."""
        with self._lock:
            self.db_pages_scanned += stats.db_pages_scanned
            self.wal_frames += stats.wal_frames
            self.wal_stale += stats.wal_stale
            self.wal_uncommitted += stats.wal_uncommitted
            self.journal_pages += stats.journal_pages
            self.journal_valid += stats.journal_valid
            self.freelist_trunks += stats.freelist_trunks
            self.deleted += stats.deleted
            self.modified += stats.modified
            self.dropped_tables += stats.dropped_tables
            for note in stats.notes:
                self._note(f"{source}: {note}" if source else note)

    def note(self, text: str) -> None:
        """Thêm ghi chú hiển thị trong bản kê phục hồi (vd. đặc điểm xóa dữ liệu của nền tảng)."""
        self._note(text)

    def _note(self, text: str) -> None:
        if not text or text in self.notes:
            return
        if len(self.notes) >= MAX_NOTES:
            self.notes_dropped += 1
            return
        self.notes.append(text)

    # -- xuất -------------------------------------------------------------
    @property
    def recovered(self) -> int:
        return self.deleted + self.modified

    def to_meta(self) -> dict:
        return {
            "databases": self.databases,
            "db_pages_scanned": self.db_pages_scanned,
            "wal_frames": self.wal_frames,
            "wal_stale": self.wal_stale,
            "wal_uncommitted": self.wal_uncommitted,
            "journal_pages": self.journal_pages,
            "journal_valid": self.journal_valid,
            "freelist_trunks": self.freelist_trunks,
            "deleted": self.deleted,
            "modified": self.modified,
            "dropped_tables": self.dropped_tables,
            "recovered_total": self.recovered,
            "skipped": self.skipped,
            "notes": list(self.notes),
            "notes_dropped": self.notes_dropped,
            "capabilities": list(RECOVERY_CAPABILITIES),
            "limitations": list(RECOVERY_LIMITATIONS),
        }

    @classmethod
    def from_meta(cls, data: dict | None) -> RecoveryCoverage:
        """Dựng lại từ metadata case DB; thiếu khóa (case do bản cũ tạo) coi như 0."""
        data = data or {}
        notes = data.get("notes") or []
        if isinstance(notes, str):
            notes = [notes]
        notes = [str(n) for n in notes if str(n)]
        return cls(
            databases=_int(data.get("databases")),
            db_pages_scanned=_int(data.get("db_pages_scanned")),
            wal_frames=_int(data.get("wal_frames")),
            wal_stale=_int(data.get("wal_stale")),
            wal_uncommitted=_int(data.get("wal_uncommitted")),
            journal_pages=_int(data.get("journal_pages")),
            journal_valid=_int(data.get("journal_valid")),
            freelist_trunks=_int(data.get("freelist_trunks")),
            deleted=_int(data.get("deleted")),
            modified=_int(data.get("modified")),
            dropped_tables=_int(data.get("dropped_tables")),
            skipped=_int(data.get("skipped")),
            notes=notes,
            notes_dropped=_int(data.get("notes_dropped")),
        )

    def summary_line(self) -> str:
        """Một dòng cho báo cáo/Excel: phạm vi quét và số bản ghi phục hồi."""
        if not self.databases and not self.recovered:
            return "Không có dữ liệu phục hồi (chưa bật phục hồi hoặc không có DB phù hợp)."
        parts = [f"{_fmt(self.databases)} DB",
                 f"{_fmt(self.db_pages_scanned)} trang DB",
                 f"{_fmt(self.wal_frames)} khung WAL ({_fmt(self.wal_stale)} khung cũ, "
                 f"{_fmt(self.wal_uncommitted)} chưa commit)",
                 f"{_fmt(self.journal_pages)} trang journal ({_fmt(self.journal_valid)} hợp lệ)",
                 f"{_fmt(self.freelist_trunks)} trang freelist",
                 f"{_fmt(self.deleted)} bản ghi đã xóa, {_fmt(self.modified)} bản ghi đã sửa"]
        if self.dropped_tables:
            parts.append(f"{_fmt(self.dropped_tables)} bảng đã bị xóa")
        return " · ".join(parts)

    def notes_line(self) -> str:
        if not self.notes:
            return ""
        text = " | ".join(self.notes)
        if self.notes_dropped:
            text += f" | (+{self.notes_dropped} ghi chú khác)"
        return text

    def info_pairs(self) -> dict[str, str]:
        """Các dòng thêm vào sheet Thông tin của Excel và metadata báo cáo."""
        pairs = {"Bản kê phục hồi": self.summary_line()}
        if self.dropped_tables:
            pairs["Bảng đã bị xóa"] = _fmt(self.dropped_tables)
        if self.skipped:
            pairs["DB bỏ qua khi phục hồi"] = _fmt(self.skipped)
        if self.notes:
            pairs["Ghi chú phục hồi"] = self.notes_line()
        pairs["Giới hạn phục hồi"] = " ".join(RECOVERY_LIMITATIONS)
        return pairs

    def ui_lines(self) -> list[str]:
        """Nội dung hiển thị trong tab Phục hồi dữ liệu."""
        lines = ["Phạm vi đã quét: " + self.summary_line()]
        if self.notes:
            lines.append("Ghi chú: " + self.notes_line())
        lines.append("Giới hạn: " + " ".join(RECOVERY_LIMITATIONS))
        return lines
