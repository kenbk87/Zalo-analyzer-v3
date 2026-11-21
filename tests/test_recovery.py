"""Test phục hồi tin nhắn đã xóa bằng DB / WAL THẬT do SQLite sinh ra (không dùng dữ liệu mô phỏng)."""
import shutil
import sqlite3
import tempfile
import unittest
from collections import Counter
from pathlib import Path

from zalo_analyzer.core.db.sqlite_reader import SQLiteSource
from zalo_analyzer.core.recovery.labels import STATUS_ATTR, STATUS_DELETED, STATUS_EDITED, describe
from zalo_analyzer.core.recovery.recover import recover_deleted
from zalo_analyzer.core.recovery.wal import WalError, WalFile
from zalo_analyzer.core.services.analysis_service import AnalysisService
from zalo_analyzer.core.services.dataframe import build_dataframe

W = ["SenderId", "TimeStamp", "MsgContent", "LocalPath", "BinNet"]
TS = 1_700_000_000_000
DDL = "CREATE TABLE ChatContent (SenderId INTEGER, TimeStamp INTEGER, MsgContent TEXT, LocalPath TEXT, BinNet BLOB)"


def make_db(path: Path, n: int, long_text: bool = True) -> sqlite3.Connection:
    c = sqlite3.connect(path)
    c.execute(DDL)
    c.execute("CREATE TABLE Other (a INTEGER, b TEXT)")
    for i in range(1, n + 1):
        txt = f"Tin nhắn số {i} " + ("nội dung dài để chiếm chỗ trong trang " * 3 if long_text else "")
        c.execute("INSERT INTO ChatContent VALUES (?,?,?,?,?)", (i % 5 + 1, TS + i * 1000, txt, "", None))
        c.execute("INSERT INTO Other VALUES (?,?)", (i, "x" * 20))
    c.commit()
    return c


def num(row) -> int:
    return int(row.values[2].split()[3])


def run(db: Path):
    with SQLiteSource(db) as s:
        live = s.select_existing("ChatContent", W, with_rowid=True)
        info = s.table_info("ChatContent")
    rows, stats = recover_deleted(db, info, W, "TimeStamp", live)
    return live, rows, stats


class RecoveryTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)

    def tearDown(self):
        self.tmp.cleanup()

    def _snapshot_with_wal(self, db: Path, name: str) -> Path:
        d = self.root / name
        d.mkdir()
        shutil.copy(db, d / db.name)
        shutil.copy(str(db) + "-wal", d / (db.name + "-wal"))
        return d / db.name

    def test_deleted_and_modified_rows_from_wal_history(self):
        a = self.root / "a.db"
        make_db(a, 200).close()
        c = sqlite3.connect(a)
        c.execute("PRAGMA journal_mode=WAL")
        c.execute("PRAGMA wal_autocheckpoint=0")
        c.execute("DELETE FROM ChatContent WHERE rowid BETWEEN 10 AND 20")
        c.execute("UPDATE ChatContent SET MsgContent='ĐÃ SỬA' WHERE rowid=50")
        c.commit()
        db = self._snapshot_with_wal(a, "snap")   # sao chép khi WAL còn nguyên (chưa checkpoint)
        c.close()

        live, rows, stats = run(db)
        self.assertEqual(len(live), 189)
        deleted = [r for r in rows if r.kind == "deleted"]
        modified = [r for r in rows if r.kind == "modified"]
        self.assertEqual(sorted(num(r) for r in deleted), list(range(10, 21)))
        self.assertEqual([(num(r), r.rowid) for r in modified], [(50, 50)])
        self.assertGreater(stats.wal_frames, 0)
        self.assertEqual(stats.wal_stale, 0)

    def test_stale_wal_frames_after_checkpoint(self):
        b = self.root / "b.db"
        c = sqlite3.connect(b)
        c.execute("PRAGMA journal_mode=WAL")
        c.execute("PRAGMA wal_autocheckpoint=0")
        c.execute(DDL)
        for i in range(1, 301):
            c.execute("INSERT INTO ChatContent VALUES (?,?,?,?,?)", (1, TS + i * 1000, f"Tin nhắn số {i} " + "abc " * 60, "", None))
        c.commit()
        c.execute("PRAGMA wal_checkpoint(PASSIVE)")
        c.execute("DELETE FROM ChatContent WHERE rowid BETWEEN 100 AND 130")
        c.commit()
        db = self._snapshot_with_wal(b, "snap")
        c.close()

        wal = WalFile(Path(str(db) + "-wal"))
        states = Counter(f.state for f in wal.frames())
        self.assertTrue(wal.header_ok)
        self.assertGreater(states["committed"], 0)
        self.assertGreater(states["stale"], 0)        # khung của lần ghi trước còn sót lại

        live, rows, stats = run(db)
        self.assertEqual(len(live), 269)
        self.assertEqual(sorted(num(r) for r in rows), list(range(100, 131)))
        self.assertTrue(all(r.origin.startswith("WAL") for r in rows))   # ưu tiên nguồn WAL

    def test_carve_freeblocks_without_wal(self):
        for long_text, name in ((True, "long.db"), (False, "short.db")):
            path = self.root / name
            c = make_db(path, 150 if long_text else 60, long_text)
            c.execute("PRAGMA secure_delete=OFF")   # nếu bật secure_delete, dữ liệu đã bị ghi đè bằng 0
            gone = (7, 8, 9, 40, 41) if long_text else (3, 4, 5, 30)
            c.execute(f"DELETE FROM ChatContent WHERE rowid IN {gone}")
            c.commit()
            c.close()
            live, rows, _ = run(path)
            self.assertEqual(sorted(num(r) for r in rows), sorted(gone), name)
            self.assertTrue(all("vùng giải phóng" in r.origin for r in rows), name)

    def test_secure_delete_leaves_nothing_to_carve(self):
        path = self.root / "secure.db"
        c = make_db(path, 100)
        c.execute("PRAGMA secure_delete=ON")
        c.execute("DELETE FROM ChatContent WHERE rowid IN (7,8,9)")
        c.commit()
        c.close()
        self.assertEqual(run(path)[1], [])

    def test_no_false_positives_on_clean_db(self):
        path = self.root / "clean.db"
        make_db(path, 120).close()
        live, rows, stats = run(path)
        self.assertEqual((len(live), rows), (120, []))
        self.assertGreater(stats.db_pages_scanned, 0)

    def test_bad_wal(self):
        bad = self.root / "bad-wal"
        bad.write_bytes(b"x" * 64)
        with self.assertRaises(WalError):
            WalFile(bad)


class RecoveryIntegrationTests(unittest.TestCase):
    def test_android_parser_flags_recovered_messages(self):
        with tempfile.TemporaryDirectory() as d:
            root = Path(d)
            dbdir = root / "data/data/com.zing.zalo/databases"
            (dbdir / "111").mkdir(parents=True)
            z = sqlite3.connect(dbdir / "zalo")
            z.execute("CREATE TABLE contact_profile_5 (uid TEXT, dpn TEXT)")
            z.execute("INSERT INTO contact_profile_5 VALUES ('222','Bạn A')")
            z.commit()
            z.close()
            conv = dbdir / "111" / "222.db"
            make_db(conv, 60).close()
            c = sqlite3.connect(conv)
            c.execute("PRAGMA journal_mode=WAL")
            c.execute("PRAGMA wal_autocheckpoint=0")
            c.execute("DELETE FROM ChatContent WHERE rowid BETWEEN 5 AND 9")
            c.commit()
            keep = root / "keep"            # chụp DB + WAL TRƯỚC khi đóng (đóng kết nối sẽ checkpoint và ghi đè DB)
            keep.mkdir()
            shutil.copy(conv, keep / "222.db")
            shutil.copy(str(conv) + "-wal", keep / "222.db-wal")
            c.close()
            shutil.copy(keep / "222.db", conv)
            shutil.copy(keep / "222.db-wal", str(conv) + "-wal")

            plain = AnalysisService().run(root, recover=False)
            self.assertEqual(len(plain.messages), 55)
            self.assertNotIn("Trạng thái", build_dataframe(plain).columns)

            result = AnalysisService().run(root, recover=True)
            df = build_dataframe(result, 0)
            self.assertEqual(len(result.messages), 60)
            rec = df[df["Trạng thái"] != ""]
            self.assertEqual(len(rec), 5)
            self.assertTrue((rec["Trạng thái"] == STATUS_DELETED).all())
            self.assertTrue(rec["Giải thích phục hồi"].str.contains("không còn trong cơ sở dữ liệu").all())
            self.assertTrue(rec["Nguồn phục hồi"].str.len().gt(0).all())
            self.assertEqual(list(df.columns)[:6], ["Thời gian (UTC)", "Chiều", "Trạng thái", "Tên người gửi",
                                                    "Tên người nhận", "Nội dung"])

    def test_archive_flow_extracts_wal_and_recovers(self):
        import zipfile
        with tempfile.TemporaryDirectory() as d:
            root = Path(d)
            stage = root / "stage" / "EXTRACTION/data/data/com.zing.zalo/databases"
            (stage / "111").mkdir(parents=True)
            z = sqlite3.connect(stage / "zalo")
            z.execute("CREATE TABLE contact_profile_5 (uid TEXT, dpn TEXT)")
            z.commit()
            z.close()
            conv = stage / "111" / "222.db"
            make_db(conv, 60).close()
            c = sqlite3.connect(conv)
            c.execute("PRAGMA journal_mode=WAL")
            c.execute("PRAGMA wal_autocheckpoint=0")
            c.execute("DELETE FROM ChatContent WHERE rowid BETWEEN 5 AND 9")
            c.commit()
            keep = root / "keep"
            keep.mkdir()
            shutil.copy(conv, keep / "222.db")
            shutil.copy(str(conv) + "-wal", keep / "222.db-wal")
            c.close()
            shutil.copy(keep / "222.db", conv)
            shutil.copy(keep / "222.db-wal", str(conv) + "-wal")
            archive = root / "img.zip"
            with zipfile.ZipFile(archive, "w") as zf:
                for f in (root / "stage").rglob("*"):
                    if f.is_file():
                        zf.write(f, f.relative_to(root / "stage").as_posix())
            result, work = AnalysisService().run_archive(archive, root / "work", recover=True)
            self.assertTrue(any(p.name == "222.db-wal" for p in work.rglob("*")))   # WAL được trích xuất kèm DB
            self.assertEqual(sum(1 for m in result.messages if m.status), 5)


class RecoveryClassificationTests(unittest.TestCase):
    """Ba loại phải phân biệt rõ: xóa / sửa-thu hồi nội dung / chỉ đổi thuộc tính."""

    def test_three_kinds_with_explanations(self):
        with tempfile.TemporaryDirectory() as d:
            a = Path(d) / "a.db"
            make_db(a, 80).close()
            c = sqlite3.connect(a)
            c.execute("PRAGMA journal_mode=WAL")
            c.execute("PRAGMA wal_autocheckpoint=0")
            c.execute("DELETE FROM ChatContent WHERE rowid = 10")                                   # bị xóa
            c.execute("UPDATE ChatContent SET MsgContent='Tin nhắn đã được thu hồi' WHERE rowid = 20")   # thu hồi/sửa nội dung
            c.execute("UPDATE ChatContent SET LocalPath='/sdcard/new.jpg' WHERE rowid = 30")            # chỉ đổi thuộc tính
            c.commit()
            keep = Path(d) / "keep"
            keep.mkdir()
            shutil.copy(a, keep / "a.db")
            shutil.copy(str(a) + "-wal", keep / "a.db-wal")
            c.close()
            db = keep / "a.db"
            with SQLiteSource(db) as s:
                live = s.select_existing("ChatContent", W, with_rowid=True)
                info = s.table_info("ChatContent")
            rows, _ = recover_deleted(db, info, W, "TimeStamp", live)
            labels = {"SenderId": "Người gửi", "TimeStamp": "Thời gian", "MsgContent": "Nội dung",
                      "LocalPath": "Đường dẫn", "BinNet": "BinNet"}
            got = {num(r): describe(r.kind, r.rowid, W, r.values, r.live, r.changed, "MsgContent", labels)
                   for r in rows}
            self.assertEqual({k: v[0] for k, v in got.items()},
                             {10: STATUS_DELETED, 20: STATUS_EDITED, 30: STATUS_ATTR})
            self.assertIn("không còn trong cơ sở dữ liệu", got[10][1])
            self.assertIn("TRƯỚC khi bị sửa hoặc thu hồi", got[20][1])
            self.assertIn("Tin nhắn đã được thu hồi", got[20][1])      # cho biết hiện tại tin đang là gì
            self.assertIn("rowid 20", got[20][1])
            self.assertIn("Nội dung giữ nguyên", got[30][1])
            self.assertIn("Đường dẫn", got[30][1])                      # nêu rõ cột nào khác


if __name__ == "__main__":
    unittest.main()
