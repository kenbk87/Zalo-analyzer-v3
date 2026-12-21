"""Xuất tệp đính kèm của Zalo PC: từ tin nhắn (đã giải mã) tới thư mục Attachments và báo cáo Excel.

Bố cục trên đĩa lấy đúng theo ảnh thật (C of Ken.E01): `ZaloData/media/<UIN>/ZaloDownloads/...` với
`picture/<hội thoại>/z<msgId>_<mã băm>.jxl`, `video/[group/]<msgId>`, `fileNoise/<mã băm>`. DB lưu TÊN TỆP
ở cột `attachment`, và ghi "...jpg" cho ảnh mà trên đĩa lại là "...jxl" cùng gốc tên - nên phải so cả phần
gốc tên, chỉ so tên đầy đủ sẽ bỏ sót. Kiểm thử này chạy trọn chuỗi: parse -> ghi hồ sơ -> xuất.
"""
from __future__ import annotations

import csv
import json
import sqlite3
import tempfile
import unittest
import zipfile
from pathlib import Path

import zalo_analyzer.core.jobs as jobs
from zalo_analyzer.core.models import AttachmentSource
from zalo_analyzer.core.platforms.desktop import MediaIndex, media_dirs, xor_with_key
from zalo_analyzer.core.reporter import NULL_REPORTER
from zalo_analyzer.core.services.analysis_service import AnalysisService
from zalo_analyzer.core.services.attachments import (
    build_directory_index,
    keep_used_sources,
    resolve_attachment,
)
from zalo_analyzer.core.store.case_store import write_case

KEY = "0123456789abcdef0123456789abcdef"
ACCOUNT = "1506458438436634547"
PHOTO_MSG, DOC_MSG = "7416529031958", "7416529031959"
PHOTO_HASH, DOC_HASH = "a" * 32, "b" * 32
PHOTO_STEM = f"z{PHOTO_MSG}_{PHOTO_HASH}"


def _payload(title: str, **extra) -> str:
    obj = {"action": "recommened.photo", "msgId": extra.pop("msgId", 0), "title": title}
    obj.update(extra)
    return json.dumps(xor_with_key(json.dumps(obj), KEY))


def build_tree(base: Path, with_attachment_column: bool = True) -> Path:
    """ZaloData giả theo đúng bố cục thật: ba tin, hai tệp đính kèm có thật trên đĩa."""
    root = base / "ZaloData"
    folder = root / "Database" / "_production" / ACCOUNT / "Core" / "Message"
    folder.mkdir(parents=True)
    con = sqlite3.connect(str(folder / "111.db"))
    extra = ", attachment TEXT" if with_attachment_column else ""
    con.execute(f"CREATE TABLE message (msgId TEXT, toUid TEXT, msgType INTEGER, sendDttm TEXT,"
                f" message TEXT, src INTEGER, fromUid TEXT{extra})")
    rows = [
        (PHOTO_MSG, "111", 1, "1700000500000", _payload("Anh oi", msgId=int(PHOTO_MSG)), 10, "0"),
        (DOC_MSG, "111", 1, "1700000501000", _payload("bao_cao.pdf", msgId=int(DOC_MSG)), 10, "111"),
        ("7416529031960", "111", 1, "1700000502000", _payload("khong co tep", msgId=7416529031960), 10, "0"),
    ]
    if with_attachment_column:
        # Đúng như Zalo PC: cột `attachment` ghi tên tệp, ảnh ghi "...jpg" còn trên đĩa là "...jxl".
        rows = [(*r, att) for r, att in zip(rows, (PHOTO_STEM + ".jpg", DOC_HASH + ".pdf", ""), strict=True)]
    marks = ", ".join("?" * (8 if with_attachment_column else 7))
    con.executemany(f"INSERT INTO message VALUES ({marks})", rows)
    con.commit()
    con.close()
    downloads = root / "media" / ACCOUNT / "ZaloDownloads"
    (downloads / "picture" / "111").mkdir(parents=True)
    (downloads / "picture" / "111" / (PHOTO_STEM + ".jxl")).write_bytes(b"\xff\x0a jxl anh")
    (downloads / "fileNoise").mkdir(parents=True)
    (downloads / "fileNoise" / DOC_HASH).write_bytes(b"%PDF-1.4 bao cao")
    # Ảnh thu nhỏ cùng gốc tên: KHÔNG được lấy thay cho ảnh thật.
    (downloads / "richThumb").mkdir(parents=True)
    (downloads / "richThumb" / (PHOTO_STEM + ".jpg")).write_bytes(b"thumbnail")
    return root


class DesktopAttachmentExportTest(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.base = Path(self._tmp.name)
        self.root = build_tree(self.base)

    def _parse(self, root: Path | None = None):
        # Đi trọn đường của ứng dụng: parser -> đối chiếu tệp đính kèm với ảnh.
        return AnalysisService().run_source(root or self.root, self.base / "work", secret=KEY)[0]

    def test_parser_links_messages_to_their_files(self):
        result = self._parse()
        self.assertEqual([a.label for a in result.attachments], ["ZaloData/media"])
        paths = sorted(m.local_path for m in result.messages if m.local_path)
        self.assertEqual(paths, sorted([PHOTO_STEM + ".jpg", DOC_HASH + ".pdf"]))
        # Tin không có tệp phải để trống, không đoán bừa.
        self.assertEqual(sum(1 for m in result.messages if not m.local_path), 1)

    def test_case_export_copies_the_files_and_fills_the_report(self):
        case = self.base / "case.sqlite"
        write_case(case, self._parse())
        dest = self.base / "xuat"
        out = jobs.export_job(NULL_REPORTER, {"case_path": str(case), "fmt": "xlsx", "dest": str(dest),
                                              "with_attachments": True, "tz": 7.0, "audit": []})
        copied = sorted(p.relative_to(dest).as_posix() for p in (dest / "Attachments").rglob("*") if p.is_file())
        self.assertEqual(copied, sorted([
            f"Attachments/ZaloData/media/{ACCOUNT}/ZaloDownloads/picture/111/{PHOTO_STEM}.jxl",
            f"Attachments/ZaloData/media/{ACCOUNT}/ZaloDownloads/fileNoise/{DOC_HASH}",
        ]))
        with zipfile.ZipFile(out["file"]) as zf:
            sheet = zf.read("xl/worksheets/sheet1.xml").decode("utf-8")
        self.assertIn("File đính kèm", sheet)
        self.assertIn(PHOTO_STEM, sheet)

    def test_csv_lists_the_attachment_and_the_link(self):
        case = self.base / "case.sqlite"
        write_case(case, self._parse())
        dest = self.base / "csv"
        out = jobs.export_job(NULL_REPORTER, {"case_path": str(case), "fmt": "csv", "dest": str(dest),
                                              "with_attachments": True, "tz": 7.0, "audit": [],
                                              "dataset": "messages"})
        with open(out["file"], encoding="utf-8-sig", newline="") as f:
            rows = list(csv.reader(f))
        col = rows[0].index("File đính kèm")
        self.assertEqual(sorted(r[col] for r in rows[1:] if r[col]),
                         sorted([PHOTO_STEM + ".jpg", DOC_HASH + ".pdf"]))

    def test_old_case_without_attachment_column_still_exports(self):
        """Hồ sơ ghi bằng bản trước khi có cột `attachment_path` vẫn phải xuất được.

        Lỗi thật đã gặp: xuất trên hồ sơ Zalo PC cũ (265k tin) ném "sqlite3.OperationalError:
        no such column: attachment_path", nhưng giao diện chỉ hiện "Xuất dữ liệu thất bại".
        """
        case = self.base / "old.sqlite"
        write_case(case, self._parse())
        con = sqlite3.connect(case)                   # giả lập hồ sơ do bản cũ ghi ra: không có cột này
        try:
            con.execute("ALTER TABLE messages DROP COLUMN attachment_path")
            con.commit()
        finally:
            con.close()                               # Windows: để mở thì tearDown không xóa được thư mục
        dest = self.base / "xuat_cu"
        out = jobs.export_job(NULL_REPORTER, {"case_path": str(case), "fmt": "csv", "dest": str(dest),
                                              "with_attachments": True, "tz": 7.0, "audit": [],
                                              "dataset": "messages"})
        with open(out["file"], encoding="utf-8-sig", newline="") as f:
            rows = list(csv.reader(f))
        col = rows[0].index("File đính kèm")
        self.assertEqual(sorted(r[col] for r in rows[1:] if r[col]),
                         sorted([PHOTO_STEM + ".jpg", DOC_HASH + ".pdf"]))

    def test_parser_finds_files_by_msg_id_when_the_db_has_no_attachment_column(self):
        """DB không có cột `attachment`: vẫn nối được ảnh nhờ msgId nằm trong tên tệp.

        Tệp tải về chỉ có mã băm trong tên (`fileNoise/<mã băm>`) nên không có gì để nối với tin: đúng là
        phải bỏ trống chứ không đoán bừa.
        """
        root = build_tree(self.base / "khong_cot", with_attachment_column=False)
        result = self._parse(root)
        found = sorted(Path(m.local_path).name for m in result.messages if m.local_path)
        self.assertEqual(found, [PHOTO_STEM + ".jxl"])      # ảnh thật, KHÔNG phải ảnh thu nhỏ


class MediaLayoutTest(unittest.TestCase):
    def test_media_dirs_accepts_the_lowercase_name_on_disk(self):
        """Ảnh thật dùng `ZaloData/media` (chữ thường); bản cũ dùng `Media`. Cả hai phải nhận ra."""
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "media").mkdir()
            self.assertEqual([label for label, _ in media_dirs(root)], ["ZaloData/media"])
            (root / "media").rmdir()
            (root / "Media").mkdir()
            self.assertEqual([label for label, _ in media_dirs(root)], ["ZaloData/media"])
            (root / "Media").rmdir()
            (root / "Database").mkdir()
            self.assertEqual(media_dirs(root), [])          # không có media: không bịa nguồn đính kèm

    def test_index_finds_pictures_videos_and_downloads_by_msg_id(self):
        """Bố cục thật: `z<msgId>_<mã băm>.jxl`, video đặt tên bằng msgId, tệp tải về bằng mã băm."""
        with tempfile.TemporaryDirectory() as tmp:
            folder = Path(tmp)
            (folder / "picture" / "111").mkdir(parents=True)
            (folder / "picture" / "111" / (PHOTO_STEM + ".jxl")).write_bytes(b"x")
            (folder / "richThumb").mkdir()
            (folder / "richThumb" / (PHOTO_STEM + ".jpg")).write_bytes(b"t")
            (folder / "video" / "group").mkdir(parents=True)
            (folder / "video" / "group" / "6746415338672").write_bytes(b"v")
            (folder / "fileNoise").mkdir()
            (folder / "fileNoise" / DOC_HASH).write_bytes(b"f")
            index = MediaIndex()
            self.assertEqual(index.add_dir(folder), 4)
            # Ảnh thật thắng ảnh thu nhỏ dù same gốc tên.
            self.assertEqual(index.file_for(PHOTO_MSG).name, PHOTO_STEM + ".jxl")
            self.assertEqual(index.file_for("6746415338672").name, "6746415338672")
            self.assertEqual(index.file_for(DOC_HASH).name, DOC_HASH)
            self.assertIsNone(index.file_for("khong_ton_tai"))



class AttachmentIndexTest(unittest.TestCase):
    """Chỉ mục tệp đính kèm: khớp theo phần gốc tên và ưu tiên ảnh thật trước ảnh thu nhỏ."""

    def test_keeps_a_media_folder_that_matches_only_by_stem(self):
        """Zalo PC ghi "...jpg" trong DB còn đĩa giữ "...jxl": thư mục đó vẫn phải được giữ lại.

        Trước đây `keep_used_sources` chỉ đếm tên đầy đủ nên loại oan cả thư mục, và hồ sơ mất hết
        tệp đính kèm dù tệp có thật trong ảnh.
        """
        with tempfile.TemporaryDirectory() as tmp:
            folder = Path(tmp)
            (folder / (PHOTO_STEM + ".jxl")).write_bytes(b"x")
            sources = [AttachmentSource("media", folder)]
            files = build_directory_index(sources)
            kept, links = keep_used_sources(sources, files, {PHOTO_STEM + ".jpg"})
            self.assertEqual([s.label for s in kept], ["media"])
            _text, ref = resolve_attachment(PHOTO_STEM + ".jpg", links, True)
            self.assertIsNotNone(ref)
            self.assertEqual(ref.split("\t")[1], PHOTO_STEM + ".jxl")

    def test_real_image_wins_over_its_thumbnail(self):
        """Bản thu nhỏ trùng gốc tên và đúng đuôi "...jpg" của DB, nhưng ảnh thật mới là tệp phải lấy."""
        with tempfile.TemporaryDirectory() as tmp:
            folder = Path(tmp)
            (folder / "richThumb").mkdir()
            (folder / "richThumb" / (PHOTO_STEM + ".jpg")).write_bytes(b"thumbnail")
            (folder / "picture").mkdir()
            (folder / "picture" / (PHOTO_STEM + ".jxl")).write_bytes(b"anh that")
            files = build_directory_index([AttachmentSource("media", folder)])
            _text, ref = resolve_attachment(PHOTO_STEM + ".jpg", files, True)
            self.assertIsNotNone(ref)
            self.assertEqual(ref.split("\t")[1], "picture/" + PHOTO_STEM + ".jxl")
            # Không có bản thật thì mới dùng ảnh thu nhỏ.
            (folder / "picture" / (PHOTO_STEM + ".jxl")).unlink()
            files = build_directory_index([AttachmentSource("media", folder)])
            _text, ref = resolve_attachment(PHOTO_STEM + ".jpg", files, True)
            self.assertIsNotNone(ref)
            self.assertEqual(ref.split("\t")[1], "richThumb/" + PHOTO_STEM + ".jpg")


if __name__ == "__main__":
    unittest.main()
