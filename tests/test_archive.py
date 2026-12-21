import io
import tarfile
import tempfile
import unittest
import zipfile
from pathlib import Path
from unittest import mock

from tests.test_core import SAMPLE, TS, make_db
from zalo_analyzer.core.evidence.archive import ArchiveReader, safe_relative
from zalo_analyzer.core.evidence.integrity import AuditLog
from zalo_analyzer.core.evidence.selection import AttachmentCollector, is_zalo_relevant
from zalo_analyzer.core.models import AttachmentSource
from zalo_analyzer.core.services.analysis_service import AnalysisService, PlatformNotFoundError
from zalo_analyzer.core.services.attachments import (
    _key_matches,
    _names_and_stems,
    index_archive_names,
    index_directory,
    keep_used_sources,
    resolve_attachment,
)
from zalo_analyzer.core.services.dataframe import build_dataframe
from zalo_analyzer.core.services.export_service import ExportService

PREFIX = "EXTRACTION_FFS/"
CHAT_DDL = ["CREATE TABLE ChatContent (SenderId INTEGER, TimeStamp INTEGER, MsgContent TEXT, LocalPath TEXT, BinNet BLOB)"]


def build_stage(stage: Path) -> list[Path]:
    """Cây thư mục Android giả lập kèm nhiều file rác không liên quan."""
    db = stage / PREFIX / "data/data/com.zing.zalo/databases"
    make_db(db / "zalo", ["CREATE TABLE contact_profile_5 (uid TEXT, dpn TEXT)"],
            [("INSERT INTO contact_profile_5 VALUES ('111','Chủ máy')", ()),
             ("INSERT INTO contact_profile_5 VALUES ('222','Bạn A')", ())])
    make_db(db / "111/222.db", CHAT_DDL, [("INSERT INTO ChatContent VALUES (222, ?, 'hi', '', ?)", (TS, SAMPLE))])
    (db / "111/222.db-wal").write_bytes(b"")  # sidecar phải được kèm theo
    media = stage / PREFIX / "sdcard/Android/media/com.zing.zalo/Pictures/Zalo"
    media.mkdir(parents=True)
    (media / "img1.jpg").write_bytes(b"jpg1")
    (media / "sub").mkdir()
    (media / "sub" / "img2.jpg").write_bytes(b"jpg2")
    junk = stage / PREFIX / "data/app/other/base.apk"
    junk.parent.mkdir(parents=True)
    junk.write_bytes(b"x" * 50_000)
    other = stage / PREFIX / "data/data/com.other/databases/foo.db"
    make_db(other, ["CREATE TABLE t (a)"])
    return [p for p in stage.rglob("*") if p.is_file()]


class ArchiveTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        stage = self.root / "stage"
        self.files = build_stage(stage)
        self.stage = stage

    def tearDown(self):
        self.tmp.cleanup()

    def _zip(self):
        p = self.root / "img.zip"
        with zipfile.ZipFile(p, "w") as zf:
            for f in self.files:
                zf.write(f, f.relative_to(self.stage).as_posix())
            zf.writestr("../evil.txt", "bad")
        return p

    def _tar(self, mode, name):
        p = self.root / name
        with tarfile.open(p, mode) as tf:
            for f in self.files:
                tf.add(f, f.relative_to(self.stage).as_posix())
        return p

    def _check(self, archive: Path):
        result, work = AnalysisService().run_archive(archive, self.root / "work")
        extracted = {p.name for p in work.rglob("*") if p.is_file()}
        self.assertIn("222.db", extracted)
        self.assertIn("222.db-wal", extracted)
        self.assertNotIn("base.apk", extracted)   # file rác không được giải nén
        self.assertNotIn("img1.jpg", extracted)   # tệp đính kèm chưa giải nén
        self.assertNotIn("foo.db", extracted)     # DB của app khác bị loại
        self.assertEqual(len(result.messages), 1)
        self.assertEqual(build_dataframe(result, 0).iloc[0]["Tên người gửi"], "Bạn A")

        att = result.attachments[0]
        self.assertIsNone(att.path)
        out = self.root / "export"
        n = ExportService(AuditLog()).copy_attachments(result.attachments, out)
        self.assertEqual(n, 2)
        self.assertEqual((out / "Attachments/Pictures/Zalo/sub/img2.jpg").read_bytes(), b"jpg2")
        self.assertFalse((self.root / "evil.txt").exists())

    def test_zip(self):
        self._check(self._zip())

    def test_tar(self):
        self._check(self._tar("w", "img.tar"))

    def test_tar_gz(self):
        self._check(self._tar("w:gz", "img.tar.gz"))

    def test_no_zalo_data(self):
        p = self.root / "empty.zip"
        with zipfile.ZipFile(p, "w") as zf:
            zf.writestr("data/app/x.apk", "x")
        with self.assertRaises(PlatformNotFoundError):
            AnalysisService().run_archive(p, self.root / "work")

class ManifestScanTests(unittest.TestCase):
    """Ảnh 68 GB: Manifest.db phải được dò ngay trong lượt quét, không liệt kê cả ảnh trước."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        stage = self.root / "stage"
        self.files = build_stage(stage)
        self.stage = stage

    def tearDown(self):
        self.tmp.cleanup()

    def _tar(self, name: str, extra: dict[str, bytes]) -> Path:
        p = self.root / name
        with tarfile.open(p, "w") as tf:
            for key, data in extra.items():
                info = tarfile.TarInfo(key)
                info.size = len(data)
                tf.addfile(info, io.BytesIO(data))
        return p

    def test_scan_flags_manifest_db(self):
        p = self._tar("backup.tar", {"Manifest.db": b"sqlite", "Info.plist": b"x"})
        dest = self.root / "out"
        stats = ArchiveReader(p).extract_selected(is_zalo_relevant, dest)
        self.assertTrue(stats.saw_manifest)
        self.assertEqual(stats.selected, 0)

    def test_zalo_tar_does_not_list_all_members(self):
        p = self.root / "img.tar"
        with tarfile.open(p, "w") as tf:
            for f in self.files:
                tf.add(f, f.relative_to(self.stage).as_posix())
        boom = mock.patch.object(ArchiveReader, "member_names",
                                 side_effect=AssertionError("không được liệt kê cả ảnh"))
        with boom:
            result, work = AnalysisService().run_archive(p, self.root / "work")
        self.assertEqual(len(result.messages), 1)
        self.assertTrue((work / PREFIX / "data/data/com.zing.zalo/databases/111/222.db").is_file())

    def test_backup_tar_routes_to_itunes_path(self):
        p = self._tar("backup.tar", {"Manifest.db": b"sqlite", "00/aa": b"data"})
        svc = AnalysisService()
        itunes = mock.patch.object(AnalysisService, "_run_itunes_from_archive",
                                   autospec=True, return_value=("BACKUP", self.root))
        listing = mock.patch.object(ArchiveReader, "member_names",
                                    side_effect=AssertionError("không được liệt kê cả ảnh"))
        with itunes as patched, listing:
            self.assertEqual(svc.run_archive(p, self.root / "work"), ("BACKUP", self.root))
        self.assertEqual(patched.call_count, 1)


class SelectionTests(unittest.TestCase):
    def test_predicate(self):
        yes = ["x/data/data/com.zing.zalo/databases/zalo", "data/data/com.zing.zalo/databases/1/2.db-wal",
               "a/data/data/com.zing.zalo/files/phonecontactlist.bin",
               "private/var/mobile/library/frontboard/applicationstate.db",
               "private/var/mobile/containers/data/application/u/documents/chat_dbs/1/2.db",
               "private/var/mobile/containers/data/application/u/documents/chat.sqlite"]
        no = ["data/data/com.other/databases/a.db", "data/data/com.zing.zalo/cache/a.jpg",
              "private/var/mobile/library/frontboard/other.plist", "sdcard/a.db"]
        for k in yes:
            self.assertTrue(is_zalo_relevant(k), k)
        for k in no:
            self.assertFalse(is_zalo_relevant(k), k)


    def test_leveldb_evidence_is_selected(self):
        # Kho LevelDB của Zalo (KV ứng dụng iOS) và Lưu trữ web của WebView phải được giữ lại.
        yes = ["private/var/mobile/containers/data/application/u/documents/kvchat/chatseen/129481103/current",
               "private/var/mobile/containers/data/application/u/documents/kvchat/chatseen/129481103/000003.log",
               "private/var/mobile/containers/data/application/u/documents/kvchat/chatseen/129481103/manifest-000012",
               "private/var/mobile/containers/data/application/u/documents/kvs/sticker_shared.kv/000004.ldb",
               "private/var/mobile/containers/data/application/u/documents/chat_dbs/zdb.kvs/current",
               "data/data/com.zing.zalo/app_webview/default/local storage/leveldb/000003.ldb",
               "data/data/com.zing.zalo/app_webview/default/indexeddb/https_zalo.me_0.indexeddb.leveldb/000005.log"]
        no = ["private/var/mobile/containers/data/application/u/documents/kvchat/chatseen/129481103/lock",
              "private/var/mobile/library/webkit/websitedata/x/0/blob",
              "data/data/com.other/app_webview/default/local storage/leveldb/000003.ldb",
              "data/data/com.zing.zalo/app_webview/default/local storage/leveldb/000003.tmp"]
        for k in yes:
            self.assertTrue(is_zalo_relevant(k), k)
        for k in no:
            self.assertFalse(is_zalo_relevant(k), k)

    def test_collects_several_media_roots(self):
        c = AttachmentCollector()
        for rel in ("sdcard/Zalo/Pictures/a.jpg",
                    "sdcard/Android/media/com.zing.zalo/Pictures/Zalo/b.jpg",
                    "sdcard/Android/data/com.zing.zalo/files/zalo/voice/c.m4a",
                    "sdcard/Movies/Zalo/d.mp4",
                    "sdcard/DCIM/Camera/khong-phai-zalo.jpg"):
            c.feed(rel)
        self.assertEqual(c.media_roots(), [
            ("Pictures/Zalo", "sdcard/Android/media/com.zing.zalo/Pictures/Zalo"),
            ("Movies/Zalo", "sdcard/Movies/Zalo"),
            ("Zalo/Pictures", "sdcard/Zalo/Pictures"),
            ("Zalo/Voice", "sdcard/Android/data/com.zing.zalo/files/zalo/voice"),
        ])
        self.assertEqual(c.android_media, "sdcard/Android/media/com.zing.zalo/Pictures/Zalo")
        self.assertIn("sdcard/Android/data/com.zing.zalo/files/zalo/voice/c.m4a", c.media_names)
        self.assertFalse(any("DCIM/Camera" in n for n in c.media_names))   # thư mục không phải của Zalo

    def test_same_root_twice_gets_distinct_label(self):
        c = AttachmentCollector()
        c.feed("a/Pictures/Zalo/1.jpg")
        c.feed("b/Pictures/Zalo/2.jpg")
        self.assertEqual([label for label, _ in c.media_roots()], ["Pictures/Zalo", "Pictures/Zalo (2)"])

    def test_ios_documents_dir_is_an_attachment_source(self):
        c = AttachmentCollector()
        c.feed("private/var/mobile/Containers/Data/Application/U/Documents/111/IMG_1.JPG")
        self.assertEqual(c.ios_documents, {111: "private/var/mobile/Containers/Data/Application/U/Documents/111"})
        self.assertEqual(c.media_names, ["private/var/mobile/Containers/Data/Application/U/Documents/111/IMG_1.JPG"])

    def test_safe_relative(self):
        self.assertEqual(safe_relative("/a/./b\\c"), "a/b/c")
        self.assertIsNone(safe_relative("../x"))
        self.assertIsNone(safe_relative("a/../../x"))



class ArchiveAttachmentIndexTests(unittest.TestCase):
    """Chỉ mục đính kèm của file ảnh nén phải cho kết quả y như thư mục đã giải nén."""

    def _source(self, prefix: str) -> AttachmentSource:
        return AttachmentSource("Pictures/Zalo", archive=Path("anh.zip"), archive_prefix=prefix)

    def test_stem_fallback_when_the_extension_differs(self):
        """DB điện thoại ghi "...jpg" còn trong ảnh giữ "...jxl": vẫn phải tìm ra tệp."""
        out = {}
        index_archive_names(["sdcard/Pictures/Zalo/photo.jxl"], [self._source("sdcard/Pictures/Zalo")], out)
        self.assertEqual(resolve_attachment("photo.jpg", out, True), ("photo.jpg", "0\tphoto.jxl"))

    def test_real_image_wins_over_its_thumbnail(self):
        """Ảnh thu nhỏ trùng gốc tên và đúng đuôi "...jpg" của DB, nhưng bản thật phải được chọn."""
        out = {}
        names = ["sdcard/Pictures/Zalo/Thumb/z9_ab.jpg", "sdcard/Pictures/Zalo/z9_ab.jxl"]
        index_archive_names(names, [self._source("sdcard/Pictures/Zalo")], out)
        self.assertEqual(resolve_attachment("z9_ab.jpg", out, True), ("z9_ab.jpg", "0\tz9_ab.jxl"))
        # Thư mục chỉ có ảnh thu nhỏ thì mới dùng ảnh thu nhỏ.
        only_thumb = {}
        index_archive_names(["sdcard/Pictures/Zalo/Thumb/z9_ab.jpg"],
                            [self._source("sdcard/Pictures/Zalo")], only_thumb)
        self.assertEqual(resolve_attachment("z9_ab.jpg", only_thumb, True)[1], "0\tThumb/z9_ab.jpg")

    def test_keeps_a_media_folder_whose_files_match_only_by_stem(self):
        """Zalo tải sẵn video về /sdcard/zalo/video: DB ghi tên đó còn ảnh giữ tên khác đuôi."""
        with tempfile.TemporaryDirectory() as tmp:
            folder = Path(tmp)
            (folder / "CONVERT_abc123.mp4").write_bytes(b"video")
            out = {}
            index_directory(folder, 0, out)
            kept, files = keep_used_sources([AttachmentSource("Zalo/Video", folder)], out,
                                             {"CONVERT_abc123.mov"})
            self.assertEqual([s.label for s in kept], ["Zalo/Video"])
            self.assertEqual(resolve_attachment("CONVERT_abc123.mov", files, True)[1],
                             "0\tCONVERT_abc123.mp4")

    def test_matches_names_sanitised_by_other_forensic_tools(self):
        """UFED/XRY lưu tệp đính kèm dưới tên "(root)storage_emulated_0_DCIM_Camera_<tên gốc>"."""
        used, stems = _names_and_stems({"20200604_152545.jpg"})
        self.assertEqual(used, {"20200604_152545.jpg"})
        self.assertIn("20200604_152545", stems)
        # Tên đã bị công cụ khác làm sạch: vẫn khớp theo phần gốc tên.
        self.assertTrue(_key_matches("(root)storage_emulated_0_dcim_camera_20200604_152545", used, stems))
        self.assertTrue(_key_matches("\x00stem:20200604_152545", used, stems))
        self.assertFalse(_key_matches("\x00stem:20200722_211547", used, stems))

    def test_names_outside_the_prefix_are_ignored(self):
        out = {}
        index_archive_names(["sdcard/DCIM/Camera/photo.jpg"], [self._source("sdcard/Pictures/Zalo")], out)
        self.assertEqual(out, {})


class IOSArchiveTests(unittest.TestCase):
    """Ảnh iPhone: tệp đính kèm nằm trong hộp cát ứng dụng (Documents/<uid>/image...), không ở /sdcard."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)

    def tearDown(self):
        self.tmp.cleanup()

    def _stage(self, media_dir: str, local: str) -> list[Path]:
        stage = self.root / "stage"
        app = stage / PREFIX / "private/var/mobile/Containers/Data/Application/UUID-1"
        # applicationState.db là thứ duy nhất nhận ra ảnh iOS: thiếu nó, Zalo nằm trong hộp cát bị coi là
        # "không có dữ liệu" dù còn nguyên DB hội thoại và thư mục ảnh.
        make_db(stage / PREFIX / "private/var/mobile/Library/FrontBoard/applicationState.db",
                ["CREATE TABLE application_identifier_tab (id INTEGER, application_identifier TEXT)",
                 "CREATE TABLE kvs (application_identifier INTEGER, key INTEGER, value BLOB)"],
                [("INSERT INTO application_identifier_tab VALUES (5, 'vn.com.vng.zingalo')", ())])
        make_db(app / "Documents/chat_dbs/222.db", CHAT_DDL,
                [("INSERT INTO ChatContent VALUES (222, ?, 'anh', ?, ?)", (TS, local, SAMPLE))])
        media = app / "Documents/111" / media_dir
        media.mkdir(parents=True)
        (media / "photo.jpg").write_bytes(b"anh")
        (media / "ghi-chu.txt").write_bytes(b"tep")
        return [p for p in stage.rglob("*") if p.is_file()]

    def _zip(self, stage: Path) -> Path:
        archive = self.root / f"ios-{len(list(self.root.iterdir()))}.zip"
        with zipfile.ZipFile(archive, "w") as zf:
            for f in sorted(stage.rglob("*")):
                if f.is_file():
                    zf.write(f, f.relative_to(stage).as_posix())
        return archive

    def _run(self, archive: Path):
        result, _work = AnalysisService().run_archive(archive, self.root / "work")
        labels = [s.label for s in result.attachments]
        files = {rel for _idx, rel in result.attachment_files.values()}
        return labels, files

    def test_ios_media_folder_is_exported(self):
        # LocalPath trỏ vào Documents/<uid>/image: cả thư mục ảnh này (kể cả tệp không được nhắc tới) phải được lấy.
        self._stage("image", "/var/mobile/Containers/Data/Application/UUID-1/Documents/111/image/photo.jpg")
        labels, kept = self._run(self._zip(self.root / "stage"))
        self.assertEqual(labels, ["Documents/111/image"])
        self.assertEqual(kept, {"photo.jpg", "ghi-chu.txt"})

    def test_ios_media_folder_without_uid(self):
        # Bản sao lưu iTunes lược bớt đoạn <uid>: cây là Documents/image/... và vẫn phải được lấy.
        self._stage("image", "/var/mobile/Containers/Data/Application/UUID-1/Documents/111/image/photo.jpg")
        stage = self.root / "stage"
        # Documents/chat_dbs/111 (không có <uid> ngoài chat_dbs) + tệp nằm ngay Documents/image
        make_db(stage / PREFIX / "private/var/mobile/Containers/Data/Application/UUID-2/Documents/chat_dbs/111/222.db",
                CHAT_DDL, [("INSERT INTO ChatContent VALUES (222, ?, 'anh', ?, ?)",
                            (TS, "/Documents/image/khac.jpg", SAMPLE))])
        flat = stage / PREFIX / "private/var/mobile/Containers/Data/Application/UUID-2/Documents/image"
        flat.mkdir(parents=True)
        (flat / "khac.jpg").write_bytes(b"anh2")
        labels, _kept = self._run(self._zip(stage))
        self.assertIn("Documents/image", labels)
if __name__ == "__main__":
    unittest.main()
