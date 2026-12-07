"""Test phục hồi tin nhắn đã xóa bằng DB / WAL / journal THẬT do SQLite sinh ra (không dùng dữ liệu mô phỏng)."""
import shutil
import sqlite3
import struct
import tempfile
import unittest
from collections import Counter
from pathlib import Path

from zalo_analyzer.core.db.sqlite_reader import SQLiteSource
from zalo_analyzer.core.platforms.contacts import recover_contacts
from zalo_analyzer.core.recovery.coverage import RecoveryCoverage
from zalo_analyzer.core.recovery.journal import MAGIC, page_checksum
from zalo_analyzer.core.recovery.labels import (
    LABELS,
    STATUS_ATTR,
    STATUS_DELETED,
    STATUS_EDITED,
    VALUE_LABELS,
    column_kind,
    describe,
)
from zalo_analyzer.core.recovery.recover import RecoveryStats, recover_deleted
from zalo_analyzer.core.recovery.sqlite_format import btree_leaf_pages
from zalo_analyzer.core.recovery.wal import WalError, WalFile
from zalo_analyzer.core.reporter import Reporter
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
        info, live = s.select_all("ChatContent")
    rows, stats = recover_deleted(db, info, "TimeStamp", live)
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

    def test_rowid_reuse_is_not_reported_as_modified(self):
        db = self.root / "reuse.db"
        c = sqlite3.connect(db)
        c.execute("PRAGMA journal_mode=WAL")
        c.execute("PRAGMA wal_autocheckpoint=0")
        c.execute(DDL)
        for i in range(1, 31):
            c.execute("INSERT INTO ChatContent VALUES (?,?,?,?,?)",
                      (1, TS + i * 1000, f"Tin nhắn số {i}", "", None))
        c.commit()
        c.execute("DELETE FROM ChatContent WHERE rowid = 20")
        c.execute("INSERT INTO ChatContent(rowid, SenderId, TimeStamp, MsgContent, LocalPath, BinNet) "
                  "VALUES (20, 9, ?, 'Dòng mới hoàn toàn', '/new/path', NULL)", (TS + 900_000,))
        c.commit()
        snap = self._snapshot_with_wal(db, "reuse_snap")
        c.close()

        _live, rows, stats = run(snap)
        old = [r for r in rows if r.rowid == 20]
        self.assertEqual(len(old), 1)
        self.assertEqual(old[0].kind, "deleted")
        self.assertTrue(old[0].rowid_reused)
        self.assertIn("tái sử dụng", old[0].origin)
        self.assertEqual(stats.rowid_reused, 1)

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

    def test_rollback_journal_recovers_deleted_row(self):
        old = self.root / "old.db"
        c = make_db(old, 30, long_text=False)          # đủ nhỏ để trang 2 còn là trang lá của ChatContent
        page_size = c.execute("PRAGMA page_size").fetchone()[0]
        pages = c.execute("PRAGMA page_count").fetchone()[0]
        c.close()
        page2 = old.read_bytes()[page_size:2 * page_size]

        new = self.root / "new.db"
        shutil.copy2(old, new)
        c = sqlite3.connect(new)
        c.execute("PRAGMA secure_delete=OFF")
        c.execute("DELETE FROM ChatContent WHERE rowid=10")
        c.commit()
        c.close()

        # Journal thật gồm header 28 byte + đệm tới sector 512 + bản ghi (số trang, trang cũ, checksum)
        header = struct.pack(">8sIIIII", MAGIC, 1, 0, pages, 512, page_size) + b"\x00" * (512 - 28)
        record = struct.pack(">I", 2) + page2 + struct.pack(">I", page_checksum(page2, 0))
        Path(str(new) + "-journal").write_bytes(header + record)

        live, rows, stats = run(new)
        self.assertEqual(len(live), 29)
        self.assertEqual([num(r) for r in rows], [10])
        self.assertIn("Journal", rows[0].origin)
        self.assertEqual((stats.journal_pages, stats.journal_valid), (1, 1))

    def test_unfinished_journal_header_is_still_read(self):
        # Giao dịch bị ngắt giữa chừng: SQLite chưa kịp ghi magic + nRec vào header, các bản ghi vẫn còn.
        db = self.root / "warm.db"
        make_db(db, 30, long_text=False).close()
        c = sqlite3.connect(db)
        c.execute("PRAGMA journal_mode=DELETE")
        c.execute("PRAGMA secure_delete=OFF")
        c.execute("BEGIN")
        c.execute("DELETE FROM ChatContent WHERE rowid=10")
        journal = Path(str(db) + "-journal")
        kept = self.root / "kept.journal"
        shutil.copyfile(journal, kept)
        self.assertEqual(kept.read_bytes()[:8], bytes(8))      # header chưa hoàn tất
        c.commit()
        c.close()
        shutil.copyfile(kept, journal)

        _live, rows, stats = run(db)
        self.assertEqual([num(r) for r in rows], [10])
        self.assertIn("Journal", rows[0].origin)
        self.assertEqual((stats.journal_pages, stats.journal_valid), (1, 1))
        self.assertTrue(any("chưa hoàn tất" in note for note in stats.notes))

    def test_freelist_trunk_pages_are_carved(self):
        path = self.root / "freelist.db"
        c = sqlite3.connect(path)
        c.execute("PRAGMA page_size=512")
        c.execute(DDL)
        for i in range(1, 401):
            c.execute("INSERT INTO ChatContent VALUES (?,?,?,?,?)",
                      (1, TS + i * 1000, f"Tin nhắn số {i} " + "x" * 40, "", None))
        c.commit()
        c.execute("PRAGMA secure_delete=OFF")
        c.execute("DELETE FROM ChatContent")
        c.commit()
        c.close()

        live, rows, stats = run(path)
        self.assertEqual(live, [])
        self.assertGreater(len(rows), 300)             # phần lớn dòng còn nguyên trong các trang đã trả về freelist
        self.assertGreaterEqual(stats.freelist_trunks, 1)
        self.assertTrue(any("trang freelist" in r.origin for r in rows))

    def test_bad_journal_is_ignored(self):
        path = self.root / "j.db"
        make_db(path, 20, long_text=False).close()
        Path(str(path) + "-journal").write_bytes(b"x" * 64)
        live, rows, stats = run(path)
        self.assertEqual((len(live), rows), (20, []))
        self.assertTrue(any("journal" in note.lower() for note in stats.notes))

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
        # Bản kê phục hồi phải đi kèm kết quả phân tích (không chỉ nằm trong DB kết quả)
        self.assertGreaterEqual(result.recovery.get("recovered_total", 0), 5)
        self.assertGreaterEqual(result.recovery.get("databases", 0), 1)
        self.assertIn("wal_frames", result.recovery)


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
                info, live = s.select_all("ChatContent")
            rows, _ = recover_deleted(db, info, "TimeStamp", live)
            labels = {"SenderId": "Người gửi", "TimeStamp": "Thời gian", "MsgContent": "Nội dung",
                      "LocalPath": "Đường dẫn", "BinNet": "BinNet"}
            cols = [r[1] for r in info]
            got = {num(r): describe(r.kind, r.rowid, cols, r.values, r.live, r.changed, "MsgContent", labels)
                   for r in rows}
            self.assertEqual({k: v[0] for k, v in got.items()},
                             {10: STATUS_DELETED, 20: STATUS_EDITED, 30: STATUS_ATTR})
            self.assertIn("không còn trong cơ sở dữ liệu", got[10][1])
            self.assertIn("TRƯỚC khi bị sửa hoặc thu hồi", got[20][1])
            self.assertIn("Tin nhắn đã được thu hồi", got[20][1])      # cho biết hiện tại tin đang là gì
            self.assertIn("rowid 20", got[20][1])
            self.assertIn("nội dung giữ nguyên", got[30][1])
            self.assertIn("Đường dẫn", got[30][1])                      # nêu rõ cột nào khác


class DeliveryStateTests(unittest.TestCase):
    """Bảng có cột trạng thái gửi/xem: chỉ cột đó đổi thì vẫn phát hiện, nhưng KHÔNG được kết luận
    tin "đã gửi"/"đã xem" chỉ vì tên cột (tên cột chỉ là gợi ý, phải nêu rõ trong ghi chú)."""

    DDL = ("CREATE TABLE ChatContent (SenderId INTEGER, TimeStamp INTEGER, MsgContent TEXT, LocalPath TEXT, BinNet BLOB,"
           " Status INTEGER, IsRead INTEGER)")

    def _make(self, d: Path) -> Path:
        a = d / "a.db"
        c = sqlite3.connect(a)
        c.execute(self.DDL)
        for i in range(1, 81):
            c.execute("INSERT INTO ChatContent VALUES (?,?,?,?,?,?,?)",
                      (i % 3 + 1, TS + i * 1000, f"Tin số {i} " + "nội dung dài để chiếm chỗ " * 4, "", None, 1, 0))
        c.commit()
        c.close()
        c = sqlite3.connect(a)
        c.execute("PRAGMA journal_mode=WAL")
        c.execute("PRAGMA wal_autocheckpoint=0")
        c.execute("UPDATE ChatContent SET IsRead = 1 WHERE rowid = 10")                  # chỉ đổi cột XEM
        c.execute("UPDATE ChatContent SET Status = 2 WHERE rowid = 20")                  # chỉ đổi cột trạng thái GỬI
        c.execute("UPDATE ChatContent SET LocalPath = '/x/y.jpg' WHERE rowid = 30")     # đổi thuộc tính khác
        c.commit()
        keep = d / "keep"
        keep.mkdir()
        shutil.copy(a, keep / "a.db")
        shutil.copy(str(a) + "-wal", keep / "a.db-wal")
        c.close()
        return keep / "a.db"

    def _recover(self, db: Path):
        with SQLiteSource(db) as s:
            info, live = s.select_all("ChatContent")
        rows, _ = recover_deleted(db, info, "TimeStamp", live)
        cols = [r[1] for r in info]
        return {int(r.values[2].split()[2]): (r, describe(r.kind, r.rowid, cols, r.values, r.live, r.changed,
                                                          "MsgContent", {})) for r in rows}

    def test_column_kind_from_names(self):
        for name, kind in (("IsRead", "seen"), ("seenStatus", "seen"), ("read_time", "seen"), ("Status", "sent"),
                           ("msgState", "sent"), ("DeliveryAck", "sent"), ("LocalPath", "other"), ("thread", "other"),
                           ("already", "other")):
            self.assertEqual(column_kind(name), kind, name)

    def test_status_columns_stay_neutral(self):
        with tempfile.TemporaryDirectory() as d:
            got = self._recover(self._make(Path(d)))
        # Cả ba đều là "bản ghi cũ": nội dung y nguyên, chỉ cột khác nội dung đổi.
        self.assertEqual({k: v[1][0] for k, v in got.items()},
                         {10: STATUS_ATTR, 20: STATUS_ATTR, 30: STATUS_ATTR})
        note10 = got[10][1][1]
        self.assertIn("«IsRead»: 0 → 1", note10)                      # nêu rõ cột và giá trị trước → hiện tại
        self.assertIn("rowid 10", note10)
        self.assertIn("chưa được kiểm chứng", note10)                  # không khẳng định tin đã được xem
        self.assertIn("«Status»: 1 → 2", got[20][1][1])
        self.assertIn("chưa được kiểm chứng", got[20][1][1])
        self.assertEqual(got[10][0].changed, ("IsRead",))
        # Không nhãn nào nằm ngoài từ vựng chung (bộ lọc/thẻ thống kê dựa vào đúng từ vựng này).
        self.assertTrue({v[1][0] for v in got.values()} <= set(LABELS))

    def test_value_labels_only_explain_note(self):
        with tempfile.TemporaryDirectory() as d:
            db = self._make(Path(d))
            VALUE_LABELS["status"] = {1: "đã gửi", 2: "đã nhận", 3: "đã xem"}
            try:
                got = self._recover(db)
            finally:
                VALUE_LABELS.clear()
        status, note = got[20][1]
        # Nhãn vẫn nằm trong từ vựng chung; bảng giá trị chỉ diễn giải trong ghi chú.
        self.assertEqual(status, STATUS_ATTR)
        self.assertIn("«Status»: 1 = đã gửi → 2 = đã nhận", note)

    def test_unchanged_rows_are_not_reported(self):
        with tempfile.TemporaryDirectory() as d:
            got = self._recover(self._make(Path(d)))
        self.assertEqual(sorted(got), [10, 20, 30])                    # 77 dòng còn lại không phát sinh bản ghi thừa




class CoverageTests(unittest.TestCase):
    """Bản kê phục hồi: gộp số liệu, tự mô tả, đọc lại được từ metadata case DB."""

    def test_add_and_roundtrip(self):
        cov = RecoveryCoverage()
        stats = RecoveryStats(db_pages_scanned=12, wal_frames=7, wal_stale=2, wal_uncommitted=1,
                              journal_pages=3, journal_valid=2, freelist_trunks=1,
                              deleted=5, modified=2, notes=['trang 4: không có cột ngày'])
        cov.scanned('a.db')
        cov.add(stats, 'a.db')
        cov.add(stats, 'a.db')  # cùng một DB không được đếm hai lần
        self.assertEqual(cov.databases, 1)
        self.assertEqual((cov.deleted, cov.modified, cov.recovered), (10, 4, 14))
        back = RecoveryCoverage.from_meta(cov.to_meta())
        self.assertEqual(back.to_meta(), cov.to_meta())

    def test_legacy_meta_has_zeroes_and_limitations(self):
        cov = RecoveryCoverage.from_meta(None)
        self.assertEqual((cov.databases, cov.recovered, cov.notes), (0, 0, []))
        pairs = cov.info_pairs()
        self.assertIn('Giới hạn phục hồi', pairs)
        self.assertTrue(any('secure_delete' in line for line in cov.ui_lines()))

    def test_skipped_sources_are_reported(self):
        cov = RecoveryCoverage()
        cov.scanned('a.db')
        cov.skipped_source('big.db', 'quá lớn')
        self.assertEqual(cov.skipped, 1)
        self.assertIn('big.db', cov.notes_line())
        self.assertIn('DB bỏ qua khi phục hồi', cov.info_pairs())

    def test_duplicate_notes_are_collapsed(self):
        cov = RecoveryCoverage()
        stats = RecoveryStats(notes=['lỗi đọc'])
        cov.add(stats, 'x.db')
        cov.add(stats, 'x.db')
        self.assertEqual(len([n for n in cov.notes if 'lỗi đọc' in n]), 1)

    def test_parse_result_defaults_to_empty_manifest(self):
        from pathlib import Path

        from zalo_analyzer.core.models import ParseResult
        self.assertEqual(ParseResult(platform='android', source_dir=Path('.')).recovery, {})


class TableScopeTests(unittest.TestCase):
    """Phục hồi chỉ quét cây b-tree của CHÍNH bảng: trang của bảng khác cùng số cột không sinh bản ghi giả."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)

    def tearDown(self):
        self.tmp.cleanup()

    def _contacts_db(self) -> Path:
        db = self.root / "profile.sqlite"
        c = sqlite3.connect(db)
        c.execute("CREATE TABLE BuddyEntity (zaloid INTEGER, displayname TEXT, phoneNumber TEXT)")
        c.execute("CREATE TABLE ProfileEntity (userid INTEGER, displayname TEXT, phone TEXT)")
        c.execute("INSERT INTO BuddyEntity VALUES (222, 'Bạn A', '+84912223344')")
        c.execute("INSERT INTO ProfileEntity VALUES (111, 'Chủ máy', '0901111222')")
        c.commit()
        c.close()
        return db

    def _roots(self, db: Path) -> dict[str, int]:
        with SQLiteSource(db) as s:
            return {name.lower(): root for name, root in s.root_pages().items()}

    def test_contact_recovery_ignores_other_tables(self):
        db = self._contacts_db()
        with SQLiteSource(db) as s:
            info, live = s.select_all("BuddyEntity")
        cols = [r[1] for r in info]
        roots = self._roots(db)
        rows, stats = recover_deleted(db, info, None, live, key_column=cols[0],
                                      root_page=roots["buddyentity"],
                                      other_roots={n: r for n, r in roots.items() if n != "buddyentity"})
        self.assertEqual(rows, [])
        self.assertEqual(stats.db_pages_scanned, 1)      # chỉ trang lá của BuddyEntity
        self.assertEqual(recover_contacts(db, Reporter()), [])

    def test_leaf_pages_follow_interior_pages(self):
        db = self.root / "big.db"
        make_db(db, 400).close()
        with open(db, "rb") as f:
            head = f.read(100)
        page_size = struct.unpack(">H", head[16:18])[0] or 65536

        def read_page(pgno: int) -> bytes | None:
            with open(db, "rb") as f:
                f.seek((pgno - 1) * page_size)
                data = f.read(page_size)
            return data if len(data) == page_size else None

        root = self._roots(db)["chatcontent"]
        self.assertEqual(read_page(root)[0], 0x05)       # bảng lớn: trang gốc là trang TRONG
        leaves = btree_leaf_pages(read_page, root)
        self.assertGreater(len(leaves), 1)
        self.assertNotIn(root, leaves)
        self.assertTrue(all(read_page(p)[0] == 0x0D for p in leaves))

    def test_deleted_row_still_recovered_with_scope(self):
        db = self.root / "chat.db"
        con = make_db(db, 400)
        con.execute("PRAGMA journal_mode=WAL")
        con.execute("PRAGMA wal_autocheckpoint=0")
        con.execute("DELETE FROM ChatContent WHERE rowid = 200")
        con.commit()
        snap = self.root / "snap"
        snap.mkdir()
        shutil.copy(db, snap / db.name)
        shutil.copy(str(db) + "-wal", snap / (db.name + "-wal"))
        con.close()
        with SQLiteSource(snap / db.name) as s:
            info, live = s.select_all("ChatContent")
        roots = self._roots(snap / db.name)
        rows, _ = recover_deleted(snap / db.name, info, "TimeStamp", live,
                                  root_page=roots["chatcontent"],
                                  other_roots={n: r for n, r in roots.items() if n != "chatcontent"})
        self.assertIn(200, {r.rowid for r in rows})


if __name__ == "__main__":
    unittest.main()

