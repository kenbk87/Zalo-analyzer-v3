"""Pipeline: Detect -> Locate -> Parse (Normalize). Không phụ thuộc giao diện."""
from __future__ import annotations

import hashlib
import json
from dataclasses import asdict
from pathlib import Path

from zalo_analyzer.core.evidence.android_backup import (
    extract_zalo as extract_android_backup,
)
from zalo_analyzer.core.evidence.android_backup import (
    is_android_backup,
)
from zalo_analyzer.core.evidence.archive import ArchiveReader
from zalo_analyzer.core.evidence.disk_source import is_disk_image, open_evidence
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
from zalo_analyzer.core.evidence.web_storage import (
    collect as collect_web_storage,
)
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


def _has_manifest_db(reader: ArchiveReader) -> bool:
    """Ảnh nén có Manifest.db của sao lưu iTunes?

    Chỉ dùng cho nhánh "giải nén toàn bộ"; đường phân tích thường dò Manifest.db ngay trong lượt quét
    để không phải liệt kê cả ảnh trước (ảnh điện thoại 68 GB: liệt kê tốn thêm hàng chục phút).
    """
    for name in reader.member_names():
        low = name.replace("\\", "/").lower()
        if low == "manifest.db" or low.endswith("/manifest.db"):
            return True
    return False


class AnalysisService:
    def __init__(self, reporter: Reporter = NULL_REPORTER, audit: AuditLog | None = None):
        self.reporter = reporter
        self.audit = audit or AuditLog()
        self.last_source_kind = ""

    def _sha256_file(self, path: Path) -> str:
        h = hashlib.sha256()
        with path.open("rb") as f:
            for chunk in iter(lambda: f.read(1024 * 1024), b""):
                h.update(chunk)
        return h.hexdigest()

    def _write_extraction_manifest(self, folder: Path, reporter: Reporter) -> None:
        files = []
        for p in sorted(folder.rglob("*")):
            if p.is_file() and p.name != "extraction_manifest.json":
                files.append({"path": str(p.relative_to(folder)).replace("\\", "/"),
                             "sha256": self._sha256_file(p), "size": p.stat().st_size})
        manifest = folder / "extraction_manifest.json"
        manifest.write_text(json.dumps({"files": files}, ensure_ascii=False, indent=2), encoding="utf-8")
        reporter.log(f"Đã lưu manifest trích xuất: {len(files)} tệp")

    def _verify_extraction_manifest(self, folder: Path) -> None:
        manifest = folder / "extraction_manifest.json"
        if not manifest.is_file():
            return
        try:
            data = json.loads(manifest.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            return
        for item in data.get("files", []):
            p = folder / item["path"]
            if not p.is_file() or self._sha256_file(p) != item.get("sha256"):
                raise RuntimeError(f"Tệp đã trích xuất bị thay đổi hoặc thiếu: {p}")

    def run(self, folder: str | Path, recover: bool = False, sink=None,
            platform_hint: str | None = None,
            base_dir: str | Path | None = None, secret: str = "") -> ParseResult:
        """Phân tích thư mục. sink(messages): nếu có, tin nhắn được chuyển đi ngay theo từng hội thoại
        (ghi thẳng xuống case DB) thay vì giữ tất cả trong RAM."""
        folder = Path(folder)
        if not folder.is_dir():
            raise FileNotFoundError(f"Thư mục không tồn tại: {folder}")
        self._verify_extraction_manifest(folder)

        with self.reporter.stage("Quét cấu trúc thư mục", 0, 5):
            self.reporter.log("Đang quét cấu trúc thư mục...")
            index = FsIndex(folder)
            self.audit.add("scan_folder", {"folder": str(folder), "files": index.file_count})

            info = detect_platform(index, folder)
            if info is None and platform_hint == "ios":
                # Ảnh sao lưu iTunes có thể không có applicationState.db toàn cục: vẫn ép đúng parser iOS.
                info = PlatformInfo("ios", Path(base_dir) if base_dir else folder, IOSParser)
            if info is None:
                raise PlatformNotFoundError(
                    "Không tìm thấy dữ liệu Zalo (Android, iOS hoặc Zalo Desktop) trong thư mục")
            self.reporter.log(f"Hệ điều hành: {info.name} - {info.base_dir}")

        seen = {"messages": 0, "recovered": 0}
        refs: set[str] = set()

        def feed(msgs) -> None:
            seen["messages"] += len(msgs)
            seen["recovered"] += sum(1 for m in msgs if m.status)
            refs.update(referenced_basenames(msgs))
            sink(msgs)

        with self.reporter.stage("Đọc danh bạ và tin nhắn Zalo", 5, 90):
            result = info.parser_cls(index, info.base_dir, self.reporter, recover, feed if sink else None,
                                     secret=secret).parse()

        with self.reporter.stage("Thu kho LevelDB của Zalo (Local Storage, IndexedDB, KV)", 90, 95):
            # Phạm vi là toàn bộ thư mục đã quét: container iOS nằm ngoài base_dir của parser (Library/FrontBoard).
            storage = collect_web_storage(index, index.root)
            result.web_storage = [asdict(item) for item in storage.records]
            result.web_storage_summary = storage.summary()
            if storage.records:
                self.reporter.log(f"Kho LevelDB: {len(storage.records)} mục trong {len(storage.dirs)} thư mục")
            self.audit.add("web_storage", storage.summary()["counts"])

        with self.reporter.stage("Đối chiếu tệp đính kèm với ảnh", 95, 100):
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
                    recover: bool = False, sink=None, backup_password: str = "",
                    secret: str = "") -> tuple[ParseResult, Path]:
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
        # Ảnh sao lưu iTunes (có Manifest.db) chứa tệp theo domain băm, nên phải đọc theo Manifest.
        # Dò luôn trong lượt quét trên thay vì liệt kê toàn bộ ảnh (ảnh 68 GB: liệt kê tốn thêm hàng
        # chục phút đọc đĩa mà không trích xuất được gì).
        if stats.saw_manifest and stats.selected == 0:
            return self._run_itunes_from_archive(reader, work, recover, sink,
                                                 backup_password, secret)
        if stats.selected == 0:
            raise PlatformNotFoundError("Không tìm thấy file dữ liệu Zalo nào trong file ảnh")

        self._write_extraction_manifest(work, self.reporter)

        with self.reporter.stage("Đọc dữ liệu Zalo", 35, 88):
            result = self.run(work, recover, sink, secret=secret)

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
            if result.platform == "ios":
                # Ảnh/video/tệp trong hộp cát ứng dụng (Documents/<uid>/image...): chưa đọc được mã tài khoản
                # nào thì vẫn phải lấy, vì mọi LocalPath trỏ vào đây.
                for label, prefix in collector.media_roots():
                    if not label.startswith("Documents/"):
                        continue
                    result.attachments.append(AttachmentSource(label, archive=archive, archive_prefix=prefix))
            index_archive_names(collector.media_names, result.attachments, result.attachment_files)
            result.attachments, result.attachment_files = keep_used_sources(
                result.attachments, result.attachment_files, result.referenced_names)
            if result.attachments:
                self.reporter.log(f"Tệp đính kèm: dùng {len(result.attachments)} thư mục trong ảnh ("
                                  + ", ".join(a.label for a in result.attachments[:6])
                                  + ("..." if len(result.attachments) > 6 else "") + ")")
            self.reporter.emit(100)
        return result, work

    def _run_itunes_from_archive(self, reader: ArchiveReader, work: Path, recover: bool,
                                 sink, backup_password: str, secret: str
                                 ) -> tuple[ParseResult, Path]:
        """Ảnh nén của một sao lưu iTunes: đọc theo Manifest.db rồi chạy parser như nguồn iOS."""
        with self.reporter.stage("Trích xuất ảnh sao lưu iTunes", 0, 25):
            scan = extract_zalo_from_archive(reader, work, work, self.reporter,
                                             password=backup_password)
        self._write_extraction_manifest(work, self.reporter)
        self.audit.add("itunes_backup", {
            "source": str(reader.path), "to": str(work),
            "files": len(scan.files), "domains": scan.domains,
        })
        with self.reporter.stage("Đọc dữ liệu Zalo", 25, 88):
            result = self.run(work, recover, sink, platform_hint="ios", secret=secret,
                              base_dir=work / "private/var/mobile/Library/FrontBoard")
        self.last_source_kind = "itunes_backup"
        return result, work

    def _run_disk_image(self, image: Path, work_root: str | Path, recover: bool,
                        sink, secret: str) -> tuple[ParseResult, Path]:
        """Ảnh ổ cứng (NTFS thô/E01): dò ZaloData trong bảng MFT, chép DB hội thoại ra thư mục làm việc.

        Chép cả thư mục `media` (ảnh/video/tệp tải về) chứ không chỉ DB: thiếu tệp thì báo cáo không kèm
        được tệp đính kèm nào. Phần giải mã SQLCipher, giải XOR và dựng hồ sơ do pipeline thường đảm nhiệm
        nên kết quả giống hệt nguồn dạng thư mục.
        """
        work = prepare_workdir(work_root, image, self.reporter)
        self.reporter.log(f"Ảnh ổ cứng {image.name}: đọc hệ thống tệp (NTFS/E01) để dò ZaloData…")
        try:
            evidence = open_evidence(image)
        except (ValueError, OSError) as exc:
            raise PlatformNotFoundError(f"Không đọc được ảnh ổ cứng {image.name}: {exc}") from exc
        try:
            with self.reporter.stage("Trích xuất dữ liệu Zalo từ ảnh ổ cứng", 0, 30):
                # Kèm thư mục `media`: thiếu nó thì hồ sơ có 0 tệp đính kèm dù ảnh có sẵn ảnh/video/tài liệu.
                tree = evidence.materialize(work, with_media=True)
            databases, accounts = evidence.databases, list(evidence.accounts)
            media_files = evidence.media_copied
        finally:
            evidence.close()
        if tree is not None:
            self._write_extraction_manifest(tree, self.reporter)
        if tree is None or not databases:
            raise PlatformNotFoundError(
                "Không thấy ZaloData/Database/_production/…/Core/Message trong ảnh ổ cứng")
        self.audit.add("desktop_image", {
            "source": str(image), "to": str(tree), "databases": databases, "accounts": accounts,
        })
        self.reporter.log(f"Tìm thấy {databases} DB hội thoại của {len(accounts)} tài khoản trong ảnh")
        if media_files:
            self.reporter.log(f"Đã chép {media_files} tệp ảnh/tài liệu đính kèm từ thư mục media của ảnh")
        else:
            self.reporter.log("Ảnh không có thư mục media (ZaloData/media): báo cáo sẽ không kèm tệp đính kèm")
        with self.reporter.stage("Đọc dữ liệu Zalo", 30, 88):
            result = self.run(tree, recover, sink, secret=secret)
        self.last_source_kind = "desktop_image"
        return result, tree

    # ------------------------------------------------------------ mọi nguồn
    def run_source(self, source: str | Path, work_root: str | Path,
                   recover: bool = False, full_extract: bool = False,
                   sink=None, backup_password: str = "", secret: str = "") -> tuple[ParseResult, Path]:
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
                self._write_extraction_manifest(work, self.reporter)
                self.audit.add("itunes_backup", {
                    "source": str(source), "to": str(work),
                    "files": len(scan.files), "domains": scan.domains,
                })
                with self.reporter.stage("Đọc dữ liệu Zalo", 25, 88):
                    result = self.run(work, recover, sink, platform_hint="ios", secret=secret,
                                      base_dir=work / "private/var/mobile/Library/FrontBoard")
                self.last_source_kind = "itunes_backup"
                return result, work
            self.last_source_kind = "folder"
            return self.run(source, recover, sink, secret=secret), source

        if not source.is_file():
            raise FileNotFoundError(f"Không tìm thấy nguồn bằng chứng: {source}")

        if is_android_backup(source):
            work = prepare_workdir(work_root, source, self.reporter)
            with self.reporter.stage("Trích xuất Android Backup", 0, 25):
                stats = extract_android_backup(source, work, self.reporter,
 password=backup_password)
            self._write_extraction_manifest(work, self.reporter)
            self.audit.add("android_backup", {
                "source": str(source), "to": str(work),
                "entries": stats["entries"], "files": stats["selected"],
            })
            with self.reporter.stage("Đọc dữ liệu Zalo", 25, 88):
                result = self.run(work, recover, sink, secret=secret)
            self.last_source_kind = "android_backup"
            return result, work

        if is_disk_image(source):
            return self._run_disk_image(source, work_root, recover, sink, secret)

        reader = ArchiveReader(source)
        if full_extract:
            # Giải nén toàn bộ (người dùng chủ động): phải biết trước là sao lưu iTunes hay ảnh hệ thống,
            # vì sao lưu iTunes chứa tệp theo domain băm nên giải nén nguyên cấu trúc là vô ích.
            if _has_manifest_db(reader):
                work = prepare_workdir(work_root, source, self.reporter)
                return self._run_itunes_from_archive(reader, work, recover, sink,
                                                     backup_password, secret)
            with self.reporter.stage("Giải nén ảnh", 0, 35):
                folder = extract_archive(source, work_root, self.reporter)
            self._write_extraction_manifest(folder, self.reporter)
            self.audit.add("extract", {"archive": str(source), "to": str(folder)})
            self.last_source_kind = "archive"
            with self.reporter.stage("Đọc dữ liệu Zalo", 35, 88):
                result = self.run(folder, recover, sink, secret=secret)
            return result, folder

        self.last_source_kind = "archive"
        return self.run_archive(source, work_root, recover, sink,
                                backup_password=backup_password, secret=secret)
