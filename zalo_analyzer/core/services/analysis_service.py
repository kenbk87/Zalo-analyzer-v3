"""Pipeline: Detect -> Locate -> Parse (Normalize). Không phụ thuộc giao diện."""
from __future__ import annotations

from pathlib import Path

from zalo_analyzer.core.evidence.archive import ArchiveReader
from zalo_analyzer.core.evidence.extractor import prepare_workdir
from zalo_analyzer.core.evidence.fs_index import FsIndex
from zalo_analyzer.core.evidence.integrity import AuditLog
from zalo_analyzer.core.evidence.selection import AttachmentCollector, is_zalo_relevant
from zalo_analyzer.core.models import AttachmentSource, ParseResult
from zalo_analyzer.core.services.attachments import build_directory_index, index_archive_names
from zalo_analyzer.core.platforms.base import ParserError
from zalo_analyzer.core.platforms.detector import detect_platform
from zalo_analyzer.core.reporter import NULL_REPORTER, Reporter


class PlatformNotFoundError(ParserError):
    pass


class AnalysisService:
    def __init__(self, reporter: Reporter = NULL_REPORTER, audit: AuditLog | None = None):
        self.reporter = reporter
        self.audit = audit or AuditLog()

    def run(self, folder: str | Path, recover: bool = False, sink=None) -> ParseResult:
        """Phân tích thư mục. sink(messages): nếu có, tin nhắn được chuyển đi ngay theo từng hội thoại
        (ghi thẳng xuống case DB) thay vì giữ tất cả trong RAM."""
        folder = Path(folder)
        if not folder.is_dir():
            raise FileNotFoundError(f"Thư mục không tồn tại: {folder}")

        self.reporter.log("Đang quét cấu trúc thư mục...")
        index = FsIndex(folder)
        self.audit.add("scan_folder", {"folder": str(folder), "files": index.file_count})

        info = detect_platform(index)
        if info is None:
            raise PlatformNotFoundError("Không tìm thấy dữ liệu ứng dụng Zalo (Android hoặc iOS) trong thư mục")
        self.reporter.log(f"Hệ điều hành: {info.name} - {info.base_dir}")

        seen = {"messages": 0, "recovered": 0}

        def feed(msgs) -> None:
            seen["messages"] += len(msgs)
            seen["recovered"] += sum(1 for m in msgs if m.status)
            sink(msgs)

        result = info.parser_cls(index, info.base_dir, self.reporter, recover, feed if sink else None).parse()
        result.attachment_files = build_directory_index(result.attachments)
        n_messages = seen["messages"] if sink else len(result.messages)
        n_recovered = seen["recovered"] if sink else sum(1 for m in result.messages if m.status)
        self.audit.add("parse", {
            "platform": result.platform,
            "accounts": [a.id for a in result.accounts],
            "conversations": result.conversation_count,
            "messages": n_messages,
            "contacts": len(result.contacts),
            "recovery_enabled": recover,
            "recovered_messages": n_recovered,
        })
        self.reporter.log(f"Đã phân tích {result.conversation_count} hội thoại, {n_messages} tin nhắn")
        if recover:
            self.reporter.log(f"Phục hồi được {n_recovered} tin nhắn đã xóa/đã sửa (đã gắn nhãn trong cột Trạng thái)")
        return result

    def run_archive(self, archive: str | Path, work_root: str | Path,
                    recover: bool = False, sink=None) -> tuple[ParseResult, Path]:
        """Phân tích trực tiếp từ file ảnh nén: chỉ trích xuất DB/file cần thiết, không giải nén cả ảnh.

        Trả về (kết quả, thư mục làm việc chứa các file đã trích xuất).
        """
        archive = Path(archive)
        reader = ArchiveReader(archive)
        work = prepare_workdir(work_root, archive, self.reporter)
        self.reporter.log(f"Đang quét {archive.name} và chỉ trích xuất file cần thiết...")

        collector = AttachmentCollector()
        stats = reader.extract_selected(is_zalo_relevant, work, self.reporter, collector.feed)
        self.audit.add("selective_extract", {
            "archive": str(archive), "to": str(work), "entries": stats.entries,
            "selected": stats.selected, "bytes_selected": stats.bytes_selected,
        })
        if stats.selected == 0:
            raise PlatformNotFoundError("Không tìm thấy file dữ liệu Zalo nào trong file ảnh")

        result = self.run(work, recover, sink)

        # Tệp đính kèm không được giải nén; chỉ ghi nhớ vị trí trong archive để lấy khi xuất
        if result.platform == "android" and collector.android_media:
            result.attachments.append(AttachmentSource("Pictures/Zalo", archive=archive,
                                                       archive_prefix=collector.android_media))
        for acct in result.accounts:
            prefix = collector.ios_documents.get(acct.id)
            if result.platform == "ios" and prefix:
                result.attachments.append(AttachmentSource(f"Documents/{acct.id}", archive=archive,
                                                           archive_prefix=prefix))
        index_archive_names(collector.media_names, result.attachments, result.attachment_files)
        return result, work
