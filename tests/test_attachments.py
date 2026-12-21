import sqlite3
import tempfile
import unittest
import zipfile
from pathlib import Path

import pandas as pd

from tests.test_archive import PREFIX, build_stage
from tests.test_core import TS
from zalo_analyzer.core.evidence.archive import ArchiveReader
from zalo_analyzer.core.evidence.integrity import AuditLog
from zalo_analyzer.core.models import AttachmentSource, Message
from zalo_analyzer.core.services.analysis_service import AnalysisService
from zalo_analyzer.core.services.attachments import (
    basename_of,
    direction_of,
    index_archive_names,
    keep_used_sources,
    referenced_basenames,
    resolve_attachment,
)
from zalo_analyzer.core.services.dataframe import build_dataframe
from zalo_analyzer.core.services.export_service import ExportService
from zalo_analyzer.core.store.case_store import CaseStore, write_case

PHONE = "/storage/emulated/0/Android/media/com.zing.zalo/Zalo/Pictures/IMG1.JPG"


class ResolveTests(unittest.TestCase):
    def test_basename_handles_both_separators(self):
        self.assertEqual(basename_of(PHONE), "IMG1.JPG")
        self.assertEqual(basename_of("C:\\a\\b\\x.png"), "x.png")
        self.assertEqual(basename_of("  "), "")

    def test_found_missing_and_unknown(self):
        files = {"img1.jpg": (0, "sub/IMG1.JPG")}
        self.assertEqual(resolve_attachment(PHONE, files, True), ("IMG1.JPG", "0\tsub/IMG1.JPG"))        # không phân biệt hoa/thường
        self.assertEqual(resolve_attachment("/x/other.mp4", files, True), ("other.mp4 (không có trong ảnh)", None))
        self.assertEqual(resolve_attachment("/x/other.mp4", {}, False), ("other.mp4", None))            # chưa có nguồn: không kết luận
        self.assertEqual(resolve_attachment("", files, True), ("", None))

    def test_direction(self):
        m = Message(5, 9, 9, TS, account_id=5)
        self.assertEqual(direction_of(m), "Gửi")
        m.sender_id = 9
        self.assertEqual(direction_of(m), "Nhận")
        self.assertEqual(direction_of(Message(None, 9, 9, TS, account_id=5)), "")

    def test_index_archive_names(self):
        out = {}
        src = [AttachmentSource("Pictures/Zalo", archive=Path("/i.zip"), archive_prefix="A/Zalo")]
        index_archive_names(["A/Zalo/x/Photo.JPG", "A/other/y.jpg", "a/zalo/z.mp4"], src, out)
        # Kèm khóa theo phần gốc tên như khi quét thư mục: DB ghi "...jpg" còn đĩa giữ "...jxl" vẫn phải khớp.
        self.assertEqual(out, {"photo.jpg": (0, "x/Photo.JPG"), "\x00stem:photo": (0, "x/Photo.JPG"),
                                "z.mp4": (0, "z.mp4"), "\x00stem:z": (0, "z.mp4")})


class UsedSourceTests(unittest.TestCase):
    """Chỉ xuất thư mục media có tệp được tin nhắn nhắc tới."""

    def test_referenced_basenames_ignores_empty_paths(self):
        msgs = [Message(1, 2, 2, TS, local_path="/a/B/X.JPG"),
                Message(1, 2, 2, TS, local_path=""),
                Message(1, 2, 2, TS, local_path="C:\\y\\z.mp4")]
        self.assertEqual(referenced_basenames(msgs), {"x.jpg", "z.mp4"})

    def test_prunes_sources_and_reindexes_files(self):
        srcs = [AttachmentSource("Pictures/Zalo", path=Path("/a")), AttachmentSource("Zalo/Pictures", path=Path("/b"))]
        files = {"1.jpg": (0, "1.jpg"), "2.jpg": (1, "sub/2.jpg")}
        kept, out = keep_used_sources(srcs, files, {"2.jpg"})
        self.assertEqual([s.label for s in kept], ["Zalo/Pictures"])
        self.assertEqual(out, {"2.jpg": (0, "sub/2.jpg")})   # chỉ số nguồn được đánh lại từ 0

    def test_keeps_everything_when_nothing_matches(self):
        srcs = [AttachmentSource("A", path=Path("/a")), AttachmentSource("B", path=Path("/b"))]
        files = {"1.jpg": (0, "1.jpg")}
        self.assertEqual(keep_used_sources(srcs, files, set()), (srcs, files))
        self.assertEqual(keep_used_sources(srcs, files, {"missing.jpg"}), (srcs, files))


class EndToEndTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)

    def tearDown(self):
        self.tmp.cleanup()

    def _with_attachment_message(self, stage: Path) -> list[Path]:
        build_stage(stage)
        conv = stage / PREFIX / "data/data/com.zing.zalo/databases/111/222.db"
        con = sqlite3.connect(conv)
        con.execute("INSERT INTO ChatContent VALUES (222, ?, 'ảnh', '/sdcard/Pictures/Zalo/IMG1.jpg', NULL)", (TS + 5000,))
        con.execute("INSERT INTO ChatContent VALUES (111, ?, 'file mất', '/sdcard/Pictures/Zalo/GONE.jpg', NULL)", (TS + 6000,))
        con.commit()
        con.close()
        media = stage / PREFIX / "sdcard/Android/media/com.zing.zalo/Pictures/Zalo"
        # build_stage đã tạo img1.jpg (chữ thường); trên Windows/tệp hệ không phân biệt hoa-thường thì ghi đè
        # "IMG1.jpg" lên chính tệp đó sẽ giữ nguyên tên cũ, nên xoá trước để tên trên đĩa khớp đúng chữ hoa.
        (media / "img1.jpg").unlink(missing_ok=True)
        (media / "IMG1.jpg").write_bytes(b"jpg-main")
        return [p for p in stage.rglob("*") if p.is_file()]

    def _check_result(self, result, case: Path):
        df = build_dataframe(result, 0)
        att = df["File đính kèm"]
        self.assertEqual(sorted(att[att != ""]), ["GONE.jpg (không có trong ảnh)", "IMG1.jpg"])
        self.assertIn("Chiều", df.columns)
        row = df[df["Nội dung"] == "ảnh"].iloc[0]
        self.assertEqual((row["Chiều"], row["File đính kèm"]), ("Nhận", "IMG1.jpg"))
        self.assertEqual(df[df["Nội dung"] == "file mất"].iloc[0]["Chiều"], "Gửi")

        meta = write_case(case, result)
        self.assertEqual((meta["attachment_total"], meta["attachment_found"]), (2, 1))
        store = CaseStore(case)
        try:
            pd.testing.assert_frame_equal(store.to_dataframe(0).astype(str), df.astype(str), check_dtype=False)
            ids = {r["Nội dung"]: r["STT"] for r in (store.row(i, 0) for i in range(1, meta["message_count"] + 1))}
            found = store.row(int(ids["ảnh"]), 0)
            self.assertEqual(found["File đính kèm - vị trí trong ảnh"], "Pictures/Zalo/IMG1.jpg")
            self.assertIsNotNone(store.attachment_ref(int(ids["ảnh"])))
            self.assertIsNone(store.attachment_ref(int(ids["file mất"])))
            links = [link for link in store.attachment_links() if link]
            self.assertEqual(links, ["Attachments/Pictures/Zalo/IMG1.jpg"])
            self.assertNotIn("BinNet - tham số", store.visible_keys())
            out = store.extract_attachment(int(ids["ảnh"]), self.root / "open" / case.stem)
            self.assertIsNotNone(out)
            self.assertEqual(out.read_bytes(), b"jpg-main")
            self.assertIsNone(store.extract_attachment(int(ids["file mất"]), self.root / "open"))
        finally:
            store.close()
        return df

    def test_folder_mode(self):
        stage = self.root / "stage"
        self._with_attachment_message(stage)
        result = AnalysisService().run(stage)
        self._check_result(result, self.root / "c1.sqlite")

    def test_archive_mode_and_open_single_member(self):
        stage = self.root / "stage"
        files = self._with_attachment_message(stage)
        archive = self.root / "img.zip"
        with zipfile.ZipFile(archive, "w") as zf:
            for f in files:
                zf.write(f, f.relative_to(stage).as_posix())
        result, work = AnalysisService().run_archive(archive, self.root / "work")
        self.assertFalse(any(p.name == "IMG1.jpg" for p in work.rglob("*")))         # đính kèm chưa giải nén
        self._check_result(result, self.root / "c2.sqlite")

        src = result.attachments[0]
        out = self.root / "cache" / "IMG1.jpg"
        self.assertTrue(ArchiveReader(archive).extract_member(f"{src.archive_prefix}/IMG1.jpg", out))
        self.assertEqual(out.read_bytes(), b"jpg-main")
        self.assertFalse(ArchiveReader(archive).extract_member("khong/co.jpg", self.root / "x.bin"))
        self.assertFalse(ArchiveReader(archive).extract_member("../evil", self.root / "y.bin"))

    def test_xlsx_has_attachment_hyperlinks(self):
        from openpyxl import load_workbook
        df = pd.DataFrame({"File đính kèm": ["a.jpg", "", "b.jpg (không có trong ảnh)"], "Nội dung": ["x", "y", "z"]},
                          index=pd.RangeIndex(1, 4, name="STT"))
        links = ["Attachments/Pictures/Zalo/a.jpg", None, None]
        path = ExportService(AuditLog()).export_messages(df, self.root / "exp", "xlsx", {}, links=links)
        ws = load_workbook(path)["Messages"]
        self.assertEqual(ws["B2"].hyperlink.target if ws["B2"].hyperlink else None, "Attachments/Pictures/Zalo/a.jpg")
        self.assertIsNone(ws["B4"].hyperlink)


if __name__ == "__main__":
    unittest.main()
