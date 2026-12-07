"""Phát hiện và phục hồi bảng SQLite đã bị DROP (schema còn trong WAL/journal/freeblock)."""
import shutil
import sqlite3
import tempfile
import unittest
from pathlib import Path

from zalo_analyzer.core.platforms.contacts import recover_contacts
from zalo_analyzer.core.platforms.tables import read_chatcontent_db
from zalo_analyzer.core.recovery.recover import build_spec
from zalo_analyzer.core.recovery.schema import (
    discover_dropped_tables,
    recover_dropped_chatcontent,
    table_info_from_sql,
    timestamp_column,
)
from zalo_analyzer.core.reporter import Reporter

DDL = ("CREATE TABLE ChatContent (SenderId INTEGER, TimeStamp INTEGER, MsgContent TEXT, "
       "LocalPath TEXT, BinNet BLOB)")


def _snapshot(root: Path, db: Path, name: str) -> Path:
    d = root / name
    d.mkdir()
    shutil.copy(db, d / db.name)
    wal = Path(str(db) + "-wal")
    if wal.is_file():
        shutil.copy(wal, d / wal.name)
    journal = Path(str(db) + "-journal")
    if journal.is_file():
        shutil.copy(journal, d / journal.name)
    return d / db.name


class SchemaParserTests(unittest.TestCase):
    def test_quoted_names_and_table_level_primary_key(self):
        sql = 'CREATE TABLE "T" ("id" INTEGER, "full name" TEXT, ts INTEGER, PRIMARY KEY ("id"))'
        info = table_info_from_sql(sql)
        self.assertEqual([r[1] for r in info], ["id", "full name", "ts"])
        self.assertEqual(info[0][5], 1)
        self.assertEqual(timestamp_column(info), "ts")
        self.assertEqual(build_spec(info, "ts").rowid_alias, 0)

    def test_composite_primary_key_is_not_rowid_alias(self):
        info = table_info_from_sql("CREATE TABLE t (a INTEGER, b INTEGER, PRIMARY KEY(a,b))")
        self.assertEqual([r[5] for r in info], [1, 1])
        self.assertIsNone(build_spec(info, None).rowid_alias)

    def test_quoted_comma_and_without_rowid(self):
        info = table_info_from_sql('CREATE TABLE t ("a,b" TEXT, ts INTEGER)')
        self.assertEqual([r[1] for r in info], ["a,b", "ts"])
        self.assertIsNone(table_info_from_sql("CREATE TABLE t (a TEXT PRIMARY KEY) WITHOUT ROWID"))


class DroppedTableTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)

    def tearDown(self):
        self.tmp.cleanup()

    def _dropped_db(self, rows: int = 40) -> Path:
        db = self.root / "chat.db"
        c = sqlite3.connect(db)
        c.execute("PRAGMA journal_mode=WAL")
        c.execute("PRAGMA wal_autocheckpoint=0")
        c.execute(DDL)
        for i in range(1, rows + 1):
            c.execute("INSERT INTO ChatContent VALUES (?,?,?,?,?)",
                      (i % 5 + 1, 1_700_000_000_000 + i * 1000, f"Tin nhắn đã xóa số {i}", "", None))
        c.commit()
        c.execute("DROP TABLE ChatContent")
        c.commit()
        snap = _snapshot(self.root, db, "snap")
        c.close()
        return snap

    def test_detect_and_recover_dropped_chatcontent(self):
        snap = self._dropped_db()
        dropped = discover_dropped_tables(snap)
        self.assertEqual([o.name for o in dropped], ["ChatContent"])
        self.assertIn("CREATE TABLE", dropped[0].sql)

        rows, stats, info = recover_dropped_chatcontent(snap)
        self.assertEqual(len(rows), 40)
        self.assertEqual(stats.dropped_tables, 1)
        self.assertEqual([r[1] for r in info][:5], ["SenderId", "TimeStamp", "MsgContent", "LocalPath", "BinNet"])
        self.assertTrue(all(r.kind == "deleted" for r in rows))
        self.assertTrue(all("Bảng đã bị xóa" in r.origin for r in rows))
        self.assertEqual(len({r.values[2] for r in rows}), 40)

    def test_parser_returns_dropped_rows_as_messages(self):
        snap = self._dropped_db(5)
        msgs = read_chatcontent_db(snap, None, self.root, Reporter(), recover=True)
        self.assertEqual(len(msgs), 5)
        self.assertTrue(all("bảng" in m.note.lower() for m in msgs))
        self.assertTrue(all(m.status for m in msgs))
        self.assertTrue(all("Bảng đã bị xóa" in m.origin for m in msgs))

    def test_drop_without_wal_recovers_from_page1_freeblock(self):
        db = self.root / "plain.db"
        c = sqlite3.connect(db)
        c.execute("PRAGMA journal_mode=DELETE")
        c.execute("PRAGMA secure_delete=OFF")
        c.execute(DDL)
        for i in range(1, 21):
            c.execute("INSERT INTO ChatContent VALUES (?,?,?,?,?)",
                      (1, 1_700_000_000_000 + i * 1000, f"Tin nhắn mất bảng {i}", "", None))
        c.commit()
        c.execute("DROP TABLE ChatContent")
        c.commit()
        c.close()

        dropped = discover_dropped_tables(db)
        self.assertEqual([o.name for o in dropped], ["ChatContent"])
        rows, stats, info = recover_dropped_chatcontent(db)
        self.assertEqual(len(rows), 20)
        self.assertEqual(stats.dropped_tables, 1)
        self.assertIsNotNone(info)

    def test_dropped_contact_table_is_recovered(self):
        db = self.root / "contacts.db"
        c = sqlite3.connect(db)
        c.execute("PRAGMA journal_mode=DELETE")
        c.execute("PRAGMA secure_delete=OFF")
        c.execute("CREATE TABLE contact_profile (uid INTEGER PRIMARY KEY, dpn TEXT, phone TEXT)")
        for i in range(1, 16):
            c.execute("INSERT INTO contact_profile VALUES (?,?,?)",
                      (1000 + i, f"Liên hệ {i}", f"09{i:08d}"))
        c.commit()
        c.execute("DROP TABLE contact_profile")
        c.commit()
        c.close()

        out = recover_contacts(db, Reporter())
        self.assertEqual(len(out), 15)
        self.assertTrue(all(row[2].startswith("09") for row in out))

    def test_interior_sqlite_master_root_is_walked(self):
        db = self.root / "many.db"
        c = sqlite3.connect(db)
        for i in range(220):
            c.execute(f"CREATE TABLE t{i} (id INTEGER PRIMARY KEY, v TEXT)")
        c.execute(DDL)
        for i in range(1, 6):
            c.execute("INSERT INTO ChatContent VALUES (?,?,?,?,?)",
                      (1, 1_700_000_000_000 + i * 1000, f"Tin nhắn {i}", "", None))
        c.commit()
        c.execute("DROP TABLE ChatContent")
        c.commit()
        c.close()

        self.assertEqual([o.name for o in discover_dropped_tables(db)], ["ChatContent"])
        rows, stats, _info = recover_dropped_chatcontent(db)
        self.assertEqual(len(rows), 5)
        self.assertEqual(stats.dropped_tables, 1)

    def test_clean_db_has_no_dropped_tables(self):
        db = self.root / "clean.db"
        c = sqlite3.connect(db)
        c.execute(DDL)
        c.execute("INSERT INTO ChatContent VALUES (1, 1700000000000, 'x', '', NULL)")
        c.commit()
        c.close()
        self.assertEqual(discover_dropped_tables(db), [])


if __name__ == "__main__":
    unittest.main()
