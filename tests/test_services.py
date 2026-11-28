import io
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


if __name__ == "__main__":
    unittest.main()
