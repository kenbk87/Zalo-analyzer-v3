import csv
import html
import io
import re
import tarfile
import tempfile
import unittest
import zipfile
from pathlib import Path
from unittest import mock

import pandas as pd

import zalo_analyzer.core.evidence.extractor as extractor
from zalo_analyzer.core.evidence.extractor import (
    EXTRACT_MARKER, WorkdirError, extract_archive, make_workdir, prepare_workdir)
from zalo_analyzer.core.evidence.integrity import AuditLog, sha256_file
from zalo_analyzer.core.models import AttachmentSource
from zalo_analyzer.core.services.export_service import ExportService


class ServiceTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)

    def tearDown(self):
        self.tmp.cleanup()

    def test_zip_blocks_traversal(self):
        z = self.root / "img.zip"
        with zipfile.ZipFile(z, "w") as zf:
            zf.writestr("data/data/com.zing.zalo/a.txt", "x")
            zf.writestr("../evil.txt", "bad")
        out = extract_archive(z, self.root / "out")
        self.assertTrue((out / "data/data/com.zing.zalo/a.txt").exists())
        self.assertTrue((out / EXTRACT_MARKER).exists())
        self.assertFalse((self.root / "evil.txt").exists())

    def test_tar_blocks_traversal(self):
        t = self.root / "img.tar"
        with tarfile.open(t, "w") as tf:
            for name in ("/data/ok.txt", "../escape.txt"):
                info = tarfile.TarInfo(name)
                info.size = 1
                tf.addfile(info, io.BytesIO(b"x"))
        out = extract_archive(t, self.root / "out")
        self.assertTrue((out / "data/ok.txt").exists())
        self.assertFalse((self.root / "escape.txt").exists())
        self.assertFalse((out.parent / "escape.txt").exists())

    def test_workdir_blocked_by_a_file_reports_actionable_error(self):
        """Chỗ đáng lẽ là thư mục làm việc bị một file chiếm: báo lỗi có hướng dẫn, không lộ WinError."""
        archive = self.root / "img.tar"
        archive.write_bytes(b"x")
        stuck = self.root / "out" / "img_zalo_files"
        stuck.parent.mkdir(parents=True)
        stuck.write_text("file chiếm chỗ", encoding="utf-8")
        with self.assertRaises(WorkdirError) as ctx:
            make_workdir(stuck, archive)
        self.assertIn(str(stuck), str(ctx.exception))
        self.assertIn("Thư mục làm việc", str(ctx.exception))

    def test_workdir_falls_back_when_the_chosen_root_is_unusable(self):
        archive = self.root / "img.tar"
        archive.write_bytes(b"x")
        blocked = self.root / "out"
        blocked.mkdir()
        (blocked / "img_zalo_files").write_text("x", encoding="utf-8")     # chiếm chỗ
        fallback = self.root / "fallback"
        with mock.patch.object(extractor, "default_work_root", lambda: fallback):
            work = prepare_workdir(blocked, archive)
        self.assertEqual(work, fallback / "img_zalo_files")
        self.assertTrue((work / EXTRACT_MARKER).is_file())

    def test_export_all_formats(self):
        df = pd.DataFrame({"Nội dung": ["0912345678", "xin chào\x01"], "Tên người gửi": ["A", "B"]},
                          index=pd.RangeIndex(1, 3, name="STT"))
        audit = AuditLog()
        svc = ExportService(audit)
        for fmt in ("xlsx", "html", "csv"):
            p = svc.export_messages(df, self.root / "exp", fmt, {"Công cụ": "test"})
            self.assertTrue(p.exists() and p.stat().st_size > 0)
        back = pd.read_excel(self.root / "exp" / "Zalo messages.xlsx", sheet_name="Messages", dtype=str)
        self.assertEqual(back["Nội dung"][0], "0912345678")      # giữ số 0 đầu
        self.assertEqual(back["Nội dung"][1], "xin chào")        # ký tự điều khiển bị loại
        csv_text = (self.root / 'exp' / 'Zalo messages.csv').read_text('utf-8-sig')
        self.assertIn('=""0912345678""', csv_text)
        self.assertEqual(len([e for e in audit.entries if e["action"] == "export"]), 3)

    def test_copy_attachments_and_hash(self):
        src = self.root / "media"
        (src / "sub").mkdir(parents=True)
        (src / "sub" / "a.jpg").write_bytes(b"123")
        svc = ExportService(AuditLog())
        n = svc.copy_attachments([AttachmentSource("Pictures/Zalo", src)], self.root / "exp")
        self.assertEqual(n, 1)
        self.assertEqual(len(sha256_file(src / "sub" / "a.jpg")), 64)


class XlsxExportTests(unittest.TestCase):
    """Tệp Excel do chương trình tự ghi: máy thiếu openpyxl vẫn xuất được, dòng thấp, cột thẳng hàng."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)

    def tearDown(self):
        self.tmp.cleanup()

    @staticmethod
    def _sheet(path, row):
        with zipfile.ZipFile(path) as zf:
            xml = zf.read("xl/worksheets/sheet1.xml").decode("utf-8")
        block = re.search(rf'<row r="{row}"[^>]*>(.*?)</row>', xml, re.S).group(1)
        return [html.unescape(v) for v in re.findall(r"<(?:t|v)(?: [^>]*)?>(.*?)</(?:t|v)>", block, re.S)]

    def test_xlsx_needs_no_third_party_engine(self):
        from zalo_analyzer.core.services import xlsx
        source = Path(xlsx.__file__).read_text(encoding="utf-8")
        for engine in ("openpyxl", "pandas", "import xlwt"):
            self.assertNotIn(f"import {engine}", source)
        df = pd.DataFrame({"Nội dung": ["0912345678", "xin chào\x01"]}, index=pd.RangeIndex(1, 3, name="STT"))
        path = ExportService(AuditLog()).export_messages(df, self.root / "exp", "xlsx")
        with zipfile.ZipFile(path) as zf:
            self.assertIsNone(zf.testzip())
            sheet = zf.read("xl/worksheets/sheet1.xml").decode("utf-8")
            styles = zf.read("xl/styles.xml").decode("utf-8")
        self.assertIn('ht="15" customHeight="1"', sheet)        # dòng thấp: nhìn được nhiều dòng
        self.assertNotIn("wrapText", sheet)
        self.assertIn("1F2A37", styles)                            # tiêu đề nền đậm chữ trắng
        self.assertEqual(self._sheet(path, 1), ["STT", "Nội dung"])
        self.assertEqual(self._sheet(path, 3)[1], "xin chào")      # ký tự điều khiển bị loại

    def test_batch_export_has_stt_column_and_lines_up(self):
        from zalo_analyzer.core.models import Account, Message, ParseResult
        from zalo_analyzer.core.store.case_store import write_case
        import zalo_analyzer.core.jobs as jobs
        from zalo_analyzer.core.reporter import NULL_REPORTER
        msgs = [Message(1, 7, 7, 1_700_000_000_000 + i * 1000, f"tin {i}", "", account_id=1) for i in range(5)]
        case = self.root / "c.sqlite"
        write_case(case, ParseResult("android", self.root, [Account(1, "Chủ máy")], {7: "Nhóm A"}, msgs, 1))
        dest = self.root / "exp"
        with mock.patch.object(jobs, "SMALL_EXPORT", 1):            # ép ghi theo lô (đường của vụ việc lớn)
            out = jobs.export_job(NULL_REPORTER, {"case_path": str(case), "fmt": "xlsx", "dest": str(dest),
                                                 "with_attachments": False, "tz": 7.0, "audit": []})
        head, first = self._sheet(out["file"], 1), self._sheet(out["file"], 2)
        self.assertEqual(head[0], "STT")                             # trước đây thiếu -> lệch hết một cột
        self.assertEqual(len(head), len(first))
        self.assertEqual(first[0], "1")


    def test_export_uses_the_active_tab_dataset(self):
        """Mỗi tab xuất đúng bảng của tab đó, không phải lúc nào cũng xuất tin nhắn."""
        from zalo_analyzer.core.models import Account, Message, ParseResult
        from zalo_analyzer.core.store.case_store import write_case
        import zalo_analyzer.core.jobs as jobs
        from zalo_analyzer.core.reporter import NULL_REPORTER
        msgs = [
            Message(1, 2, 2, 1_700_000_000_000, "xin chào", account_id=1),
            Message(1, 2, 2, 1_700_000_001_000, "", account_id=1,
                    binnet_detail="[recommened.calltime] calltype=0; duration=90"),
        ]
        result = ParseResult("android", self.root, [Account(1, "Chủ máy")], {2: "Bạn A"}, msgs, 1)
        case = self.root / "tabs.sqlite"
        write_case(case, result)
        cases = {
            "contacts": ("Zalo contacts.csv", ["Zalo ID", "Tên"]),
            "profile": ("Zalo profile 2.csv", ["Thời gian", "Loại"]),
            "calls": ("Zalo calls.csv", ["Thời gian", "Hướng"]),
            "conversations": ("Zalo conversations.csv", ["Zalo ID", "Hội thoại"]),
            "logs": ("Zalo audit_log.csv", ["STT", "Nội dung nhật ký"]),
        }
        for dataset, (filename, head) in cases.items():
            dest = self.root / dataset
            out = jobs.export_job(NULL_REPORTER, {
                "case_path": str(case), "fmt": "csv", "dest": str(dest), "with_attachments": True,
                "tz": 7.0, "audit": [], "dataset": dataset, "log_text": "dòng một\ndòng hai\n",
                "profile_uid": "2"})
            self.assertEqual(Path(out["file"]).name, filename)
            with open(out["file"], encoding="utf-8-sig", newline="") as f:
                rows = list(csv.reader(f))
            self.assertEqual(rows[0][:len(head)], head)
            self.assertTrue(rows[1:], dataset)
            self.assertFalse((dest / "Attachments").exists(), dataset)   # chỉ tab Tin nhắn mới kèm tệp
        dest = self.root / "calls_xlsx"
        out = jobs.export_job(NULL_REPORTER, {
            "case_path": str(case), "fmt": "xlsx", "dest": str(dest), "with_attachments": False,
            "tz": 7.0, "audit": [], "dataset": "calls"})
        self.assertEqual(self._sheet(out["file"], 1),
                         ["Thời gian", "Hướng", "Liên hệ", "Zalo ID", "Loại", "Thời lượng", "Kết quả", "Nguồn"])

if __name__ == "__main__":
    unittest.main()
