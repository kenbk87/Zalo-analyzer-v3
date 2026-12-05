"""Pipeline: Detect -> Locate -> Parse (Normalize). Không phụ thuộc giao diện."""
from __future__ import annotations

from pathlib import Path

from zalo_analyzer.core.evidence.android_backup import (
    extract_zalo as extract_android_backup,
)
from zalo_analyzer.core.evidence.android_backup import (
    is_android_backup,
)
from zalo_analyzer.core.evidence.archive import ArchiveReader
from zalo_analyzer.core.evidence.extractor import extract_archive, prepare_workdir
from zalo_analyzer.core.evidence.fs_index import FsIndex
from zalo_analyzer.core.evidence.integrity import AuditLog
from zalo_analyzer.core.evidence.itunes_backup import (
    extract_zalo as extract_itunes_backup,
)
from zalo_analyzer.core.evidence.itunes_backup import (
    extract_zalo_from_archive,
    is_backup_dir,
)
from zalo_analyzer.core.evidence.selection import AttachmentCollector, is_zalo_relevant
from zalo_analyzer.core.models import AttachmentSource, ParseResult
from zalo_analyzer.core.platforms.base import ParserError
from zalo_analyzer.core.platforms.detector import PlatformInfo, detect_platform
from zalo_analyzer.core.platforms.ios import IOSParser
from zalo_analyzer.core.reporter import NULL_REPORTER, Reporter
from zalo_analyzer.core.services.attachments import (
    build_directory_index,
    index_archive_names,
    keep_used_sources,
    referenced_basenames,
)


class PlatformNotFoundError(ParserError):
    pass


class AnalysisService:
    def __init__(self, reporter: Reporter = NULL_REPORTER, audit: AuditLog | None = None):
        self.reporter = reporter
        self.audit = audit or AuditLog()
        self.last_source_kind = ""

    def run(self, folder: str | Path, recover: bool = False, sink=None,
            platform_hint: str | None = None,
            base_dir: str | Path | None = None) -> ParseResult:
        """Phân tích thư mục. sink(messages): nếu có, tin nhắn được chuyển đi ngay theo từng hội thoại
        (ghi thẳng xuống case DB) thay vì giữ tất cả trong RAM."""
        folder = Path(folder)
        if not folder.is_dir():
            raise FileNotFoundError(f"Thư mục không tồn tại: {folder}")

        with self.reporter.stage("Quét cấu trúc thư mục", 0, 5):
            self.reporter.log("Đang quét cấu trúc thư mục...")
            index = FsIndex(folder)
            self.audit.add("scan_folder", {"folder": str(folder), "files": index.file_count})

            info = detect_platform(index)
            if info is None and platform_hint == "ios":
                # Ảnh sao lưu iTunes có thể không có applicationState.db toàn cục: vẫn ép đúng parser iOS.
                info = PlatformInfo("ios", Path(base_dir) if base_dir else folder, IOSParser)
            if info is None:
                raise PlatformNotFoundError("Không tìm thấy dữ liệu ứng dụng Zalo (Android hoặc iOS) trong thư mục")
            self.reporter.log(f"Hệ điều hành: {info.name} - {info.base_dir}")

        seen = {"messages": 0, "recovered": 0}
        refs: set[str] = set()

        def feed(msgs) -> None:
            seen["messages"] += len(msgs)
            seen["recovered"] += sum(1 for m in msgs if m.status)
            refs.update(referenced_basenames(msgs))
            sink(msgs)

        with self.reporter.stage("Đọc danh bạ và tin nhắn Zalo", 5, 90):
            result = info.parser_cls(index, info.base_dir, self.reporter, recover, feed if sink else None).parse()

        with self.reporter.stage("Đối chiếu tệp đính kèm với ảnh", 90, 100):
            if sink is None:
                refs.update(referenced_basenames(result.messages))
            result.referenced_names = refs
            result.attachment_files = build_directory_index(result.attachments)
            result.attachments, result.attachment_files = keep_used_sources(
                result.attachments, result.attachment_files, refs)
            self.reporter.emit(100)
        n_messages = result.message_count or seen["messages"]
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
                    recover: bool = False, sink=None, backup_password: str = "") -> tuple[ParseResult, Path]:
        """Phân tích trực tiếp từ file ảnh nén: chỉ trích xuất DB/file cần thiết, không giải nén cả ảnh.

        Trả về (kết quả, thư mục làm việc chứa các file đã trích xuất).
        """
        archive = Path(archive)
        reader = ArchiveReader(archive)
        work = prepare_workdir(work_root, archive, self.reporter)
        self.reporter.log(f"Đang quét {archive.name} và chỉ trích xuất file cần thiết...")

        collector = AttachmentCollector()
        with self.reporter.stage("Trích xuất dữ liệu Zalo từ ảnh", 0, 35):
            stats = reader.extract_selected(is_zalo_relevant, work, self.reporter, collector.feed)
        self.audit.add("selective_extract", {
            "archive": str(archive), "to": str(work), "entries": stats.entries,
            "selected": stats.selected, "bytes_selected": stats.bytes_selected,
        })
        if stats.selected == 0:
            raise PlatformNotFoundError("Không tìm thấy file dữ liệu Zalo nào trong file ảnh")

        with self.reporter.stage("Đọc dữ liệu Zalo", 35, 88):
            result = self.run(work, recover, sink)

        # Tệp đính kèm không được giải nén; chỉ ghi nhớ vị trí trong archive để lấy khi xuất. Ảnh có thể có
        # nhiều thư mục media (bản Zalo cũ/mới); thư mục nào không có tệp được tin nhắn nhắc tới sẽ bị bỏ.
        with self.reporter.stage("Lập chỉ mục tệp đính kèm trong ảnh", 90, 100):
            if result.platform == "android":
                for label, prefix in collector.media_roots():
                    result.attachments.append(AttachmentSource(label, archive=archive, archive_prefix=prefix))
            for acct in result.accounts:
                doc_prefix = collector.ios_documents.get(acct.id)
                if result.platform == "ios" and doc_prefix:
                    result.attachments.append(AttachmentSource(f"Documents/{acct.id}", archive=archive,
                                                               archive_prefix=doc_prefix))
            index_archive_names(collector.media_names, result.attachments, result.attachment_files)
            result.attachments, result.attachment_files = keep_used_sources(
                result.attachments, result.attachment_files, result.referenced_names)
            if result.attachments:
                self.reporter.log(f"Tệp đính kèm: dùng {len(result.attachments)} thư mục trong ảnh ("
                                  + ", ".join(a.label for a in result.attachments[:6])
                                  + ("..." if len(result.attachments) > 6 else "") + ")")
            self.reporter.emit(100)
        return result, work

    # ------------------------------------------------------------ mọi nguồn
    def run_source(self, source: str | Path, work_root: str | Path,
                   recover: bool = False, full_extract: bool = False,
                   sink=None, backup_password: str = "") -> tuple[ParseResult, Path]:
        """Phân tích mọi nguồn bằng chứng: thư mục, ảnh nén, Android Backup hoặc iTunes Backup.

        Với ảnh sao lưu, dữ liệu Zalo được trích xuất vào thư mục làm việc theo cấu trúc của ảnh
        Full File System rồi mới chạy parser hiện có, nhờ vậy phần phục hồi WAL/journal dùng lại
        nguyên vẹn. Trả về (kết quả, thư mục chứa dữ liệu đã trích xuất).
        """
        source = Path(source)
        self.last_source_kind = ""
        if source.is_dir():
            if is_backup_dir(source):
                work = prepare_workdir(work_root, source, self.reporter)
                with self.reporter.stage("Trích xuất ảnh sao lưu iTunes", 0, 25):
                    scan = extract_itunes_backup(source, work, self.reporter,
 password=backup_password)
                self.audit.add("itunes_backup", {
                    "source": str(source), "to": str(work),
                    "files": len(scan.files), "domains": scan.domains,
                })
                with self.reporter.stage("Đọc dữ liệu Zalo", 25, 88):
                    result = self.run(work, recover, sink, platform_hint="ios",
                                      base_dir=work / "private/var/mobile/Library/FrontBoard")
                self.last_source_kind = "itunes_backup"
                return result, work
            self.last_source_kind = "folder"
            return self.run(source, recover, sink), source

        if not source.is_file():
            raise FileNotFoundError(f"Không tìm thấy nguồn bằng chứng: {source}")

        if is_android_backup(source):
            work = prepare_workdir(work_root, source, self.reporter)
            with self.reporter.stage("Trích xuất Android Backup", 0, 25):
                stats = extract_android_backup(source, work, self.reporter,
 password=backup_password)
            self.audit.add("android_backup", {
                "source": str(source), "to": str(work),
                "entries": stats["entries"], "files": stats["selected"],
            })
            with self.reporter.stage("Đọc dữ liệu Zalo", 25, 88):
                result = self.run(work, recover, sink)
            self.last_source_kind = "android_backup"
            return result, work

        reader = ArchiveReader(source)
        names = reader.member_names()
        lower = [n.replace(chr(92), "/").lower() for n in names]
        if any(n == "manifest.db" or n.endswith("/manifest.db") for n in lower):
            work = prepare_workdir(work_root, source, self.reporter)
            with self.reporter.stage("Trích xuất ảnh sao lưu iTunes", 0, 25):
                scan = extract_zalo_from_archive(reader, work, work, self.reporter,
 password=backup_password)
            self.audit.add("itunes_backup", {
                "source": str(source), "to": str(work),
                "files": len(scan.files), "domains": scan.domains,
            })
            with self.reporter.stage("Đọc dữ liệu Zalo", 25, 88):
                result = self.run(work, recover, sink, platform_hint="ios",
                                  base_dir=work / "private/var/mobile/Library/FrontBoard")
            self.last_source_kind = "itunes_backup"
            return result, work

        if full_extract:
            with self.reporter.stage("Giải nén ảnh", 0, 35):
                folder = extract_archive(source, work_root, self.reporter)
            self.audit.add("extract", {"archive": str(source), "to": str(folder)})
            self.last_source_kind = "archive"
            with self.reporter.stage("Đọc dữ liệu Zalo", 35, 88):
                result = self.run(folder, recover, sink)
            return result, folder

        self.last_source_kind = "archive"
        return self.run_archive(source, work_root, recover, sink)
