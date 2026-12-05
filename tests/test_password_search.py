"""Dò mật khẩu ảnh sao lưu có kiểm soát (không ghi mật khẩu ra log)."""
import tempfile
import unittest
import zipfile
from pathlib import Path
from threading import Event

from tests.test_backups import (
    android_chat_db,
    build_encrypted_android_backup,
    ios_source_files,
    write_encrypted_itunes_manifest,
)
from zalo_analyzer.core.evidence.android_backup import PasswordChecker as AndroidChecker
from zalo_analyzer.core.evidence.itunes_backup import PasswordChecker as ItunesChecker
from zalo_analyzer.core.evidence.password_search import (
    PasswordSearchOptions,
    charset_space_size,
    count_wordlist,
    iter_candidates,
    load_wordlist,
    mask_space_size,
    pin_space_size,
    search_password,
)


class CandidateTests(unittest.TestCase):
    def test_mask_and_variants(self) -> None:
        symbols = list(iter_candidates(PasswordSearchOptions(
            words=("zalo",), use_common=False, use_pin=False, mask="?d?d",
            max_attempts=500)))
        self.assertIn("zalo", symbols)
        self.assertIn("zalo123", symbols)
        self.assertIn("00", symbols)
        self.assertEqual(len(symbols), len(set(symbols)))

    def test_explicit_mask_runs_before_pin_space(self) -> None:
        first = next(iter_candidates(PasswordSearchOptions(
            mask="?d", use_common=True, use_pin=True, max_attempts=10)))
        self.assertEqual(first, "0")

    def test_wordlist_and_limit(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "words.txt"
            path.write_text("# ghi chú\nabc\n\ndef\n", encoding="utf-8")
            self.assertEqual(load_wordlist(path), ("abc", "def"))
            options = PasswordSearchOptions(wordlist_path=str(path), use_common=False,
                                            use_pin=False, variants=False, max_attempts=10)
            result = search_password(lambda pw: False, options)
            self.assertEqual(result.attempts, 2)
            self.assertTrue(result.exhausted)

    def test_stop_before_first_attempt(self) -> None:
        stop = Event()
        stop.set()
        result = search_password(lambda pw: True, PasswordSearchOptions(
            words=("x",), use_common=False, use_pin=False), stop=stop)
        self.assertTrue(result.stopped)
        self.assertEqual(result.attempts, 0)

    def test_max_attempts_is_respected(self) -> None:
        options = PasswordSearchOptions(words=("a", "b", "c"), use_common=False,
                                        use_pin=False, variants=False, max_attempts=2)
        result = search_password(lambda pw: False, options)
        self.assertEqual(result.attempts, 2)
        self.assertTrue(result.exhausted)


class CandidateSizeTests(unittest.TestCase):
    """Ước tính phạm vi dùng cho phần giải thích giới hạn trong giao diện."""

    def test_mask_and_charset_sizes(self) -> None:
        self.assertEqual(mask_space_size("?d?d"), 100)
        self.assertEqual(mask_space_size(""), 0)
        self.assertEqual(charset_space_size("abc123", 4, 6), 55_728)
        self.assertEqual(charset_space_size("", 4, 6), 0)

    def test_pin_size_matches_default_scope(self) -> None:
        self.assertEqual(pin_space_size(4, 6), 1_110_000)

    def test_count_wordlist_ignores_comments_and_blank_lines(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "words.txt"
            path.write_text("# ghi chú\nabc\n\ndef\n", encoding="utf-8")
            self.assertEqual(count_wordlist(path), 2)
            self.assertEqual(count_wordlist(path, limit=1), 1)
            with self.assertRaisesRegex(ValueError, "từ điển"):
                count_wordlist(Path(tmp))


class BackupPasswordSearchTests(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)

    def tearDown(self) -> None:
        self.tmp.cleanup()

    def _options(self, *words: str) -> PasswordSearchOptions:
        return PasswordSearchOptions(words=words, use_common=False, use_pin=False,
                                     variants=False, max_attempts=50)

    def test_android_backup_password_is_found(self) -> None:
        db = self.root / "zalo.db"
        android_chat_db(db)
        ab = self.root / "locked.ab"
        build_encrypted_android_backup(
            ab, [("apps/com.zing.zalo/db/zalo", db.read_bytes())], "abc123")
        checker = AndroidChecker(ab)
        try:
            result = search_password(checker.check, self._options("sai", "abc123"))
        finally:
            checker.close()
        self.assertTrue(result.found)
        self.assertEqual(result.password, "abc123")
        self.assertNotIn("abc123", repr(result))

    def test_itunes_backup_password_is_found(self) -> None:
        rows = ios_source_files(self.root)
        backup = self.root / "backup"
        backup.mkdir()
        write_encrypted_itunes_manifest(backup, rows, "abc123")
        checker = ItunesChecker(backup)
        try:
            result = search_password(checker.check, self._options("sai", "abc123"))
        finally:
            checker.close()
        self.assertTrue(result.found)
        self.assertEqual(result.password, "abc123")

    def test_itunes_zip_password_is_found(self) -> None:
        rows = ios_source_files(self.root)
        backup = self.root / "backup"
        backup.mkdir()
        write_encrypted_itunes_manifest(backup, rows, "abc123")
        archive = self.root / "backup.zip"
        with zipfile.ZipFile(archive, "w") as zf:
            for path in backup.rglob("*"):
                if path.is_file():
                    zf.write(path, path.relative_to(backup).as_posix())
        checker = ItunesChecker(archive)
        try:
            result = search_password(checker.check, self._options("sai", "abc123"))
        finally:
            checker.close()
        self.assertTrue(result.found)
        self.assertEqual(result.password, "abc123")


if __name__ == "__main__":
    unittest.main()
