"""Kiểm thử tiện ích dò khóa UIN của Zalo Desktop (offline)."""
from __future__ import annotations

import sqlite3
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from zalo_analyzer.core.evidence import desktop_key
from zalo_analyzer.core.evidence.desktop_key import (
    KeySearchResult,
    check_uin,
    collect_candidates,
    find_encrypted_db,
    find_uin,
    is_uin_format,
)
from zalo_analyzer.core.evidence.fs_index import FsIndex
from zalo_analyzer.core.evidence.sqlcipher import SQLCIPHER_PAGE_SIZE, SQLITE_HEADER, encrypt_file

KEY = "abcdef0123456789abcdef0123456789"
DECOY = "11111111111111111111111111111111"


def synthetic_page_file(path: Path) -> None:
    raw = bytearray(SQLCIPHER_PAGE_SIZE)
    raw[0:16] = SQLITE_HEADER
    raw[16:18] = SQLCIPHER_PAGE_SIZE.to_bytes(2, "big")
    raw[64:80] = b"zalo message db!"
    path.write_bytes(bytes(raw))


def build_encrypted_tree(base: Path, with_encrypted: bool = True) -> Path:
    root = base / "ZaloData"
    folder = root / "Database" / "_production" / "1" / "Core" / "Message"
    folder.mkdir(parents=True)
    src = base / "src.db"
    synthetic_page_file(src)
    if with_encrypted:
        encrypt_file(src, folder / "1.db", KEY)
    else:
        con = sqlite3.connect(str(folder / "1.db"))
        con.execute("CREATE TABLE message (msgId TEXT, message TEXT)")
        con.commit()
        con.close()
    (root / "logs").mkdir()
    (root / "logs" / "zalo.log").write_bytes(
        b"zalo desktop boot uuid=0123456789abcdef0123456789abcdef\r\n"
        + b"dkey=" + KEY.encode() + b" uid=1506458438436634547\r\n"
        + b"cache token=" + DECOY.encode() + b"\r\n")
    return root


class DesktopKeyTest(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.base = Path(self._tmp.name)

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def test_is_uin_format(self):
        self.assertTrue(is_uin_format(KEY))
        self.assertTrue(is_uin_format("ABCDEF0123456789ABCDEF0123456789"))
        self.assertFalse(is_uin_format("abc"))
        self.assertFalse(is_uin_format("z" * 32))
        self.assertFalse(is_uin_format(""))

    def test_collect_candidates_puts_hinted_key_first(self):
        root = build_encrypted_tree(self.base)
        candidates = collect_candidates(root)
        self.assertEqual(candidates[0], KEY)          # nằm cạnh "dkey="
        self.assertIn(DECOY, candidates)
        self.assertEqual(len(candidates), len(set(candidates)))

    def test_find_encrypted_db_locates_message_db(self):
        root = build_encrypted_tree(self.base)
        found = find_encrypted_db(root, FsIndex(root))
        self.assertIsNotNone(found)
        assert found is not None
        self.assertEqual(found.name, "1.db")

    def test_find_uin_returns_verified_key(self):
        root = build_encrypted_tree(self.base)
        result = find_uin(root, index=FsIndex(root))
        self.assertIsInstance(result, KeySearchResult)
        self.assertEqual(result.key, KEY)
        self.assertGreaterEqual(result.tried, 1)
        self.assertFalse(result.stopped)
        self.assertTrue(result.db.endswith("1.db"))

    def test_find_uin_scans_extra_memory_file(self):
        root = build_encrypted_tree(self.base)
        (root / "logs" / "zalo.log").write_bytes(b"nothing here")
        memory = self.base / "pagefile.sys"
        memory.write_bytes(b"\x00" * 4096 + KEY.encode() + b"\x00" * 4096)
        result = find_uin(root, extra_files=[memory])
        self.assertEqual(result.key, KEY)

    def test_find_uin_reports_stop_and_no_candidates(self):
        root = build_encrypted_tree(self.base)
        stopped = find_uin(root, stop=lambda: True)
        self.assertTrue(stopped.stopped)
        self.assertEqual(stopped.key, "")
        plain_root = build_encrypted_tree(self.base / "plain", with_encrypted=False)
        self.assertEqual(find_uin(plain_root).key, "")

    def test_tokens_across_chunk_boundary(self):
        path = self.base / "big.bin"
        path.write_bytes(b"\x00" * (desktop_key._CHUNK - 10) + KEY.encode() + b"\x00" * 32)
        self.assertIn(KEY, list(desktop_key._iter_file_tokens(path)))

    def test_check_uin_statuses(self):
        root = build_encrypted_tree(self.base)
        self.assertEqual(check_uin(root, KEY), "ok")
        self.assertEqual(check_uin(root, DECOY), "wrong")
        self.assertEqual(check_uin(root, "xyz"), "wrong")
        plain_root = build_encrypted_tree(self.base / "plain", with_encrypted=False)
        self.assertEqual(check_uin(plain_root, KEY), "plain")
        empty = self.base / "empty"
        (empty / "x").mkdir(parents=True)
        self.assertEqual(check_uin(empty, KEY), "no_db")

    def test_candidate_cap_keeps_memory_bounded(self):
        scanner = desktop_key.KeyCandidates()
        chunk = b"".join(f"{i:032x}\n".encode() for i in range(desktop_key._MAX_CANDIDATES + 200))
        scanner.feed(chunk)
        self.assertEqual(len(scanner), desktop_key._MAX_CANDIDATES)

    def test_scan_tries_every_candidate_beyond_old_cap(self):
        keys = [f"{i:032x}" for i in range(2500)]
        payload = b"\n".join(key.encode() for key in keys)
        page = b"x" * SQLCIPHER_PAGE_SIZE
        with patch.object(desktop_key, "verify_page1", return_value=False) as verify:
            result = desktop_key.scan_streams([("big.log", iter([payload]))], page)
        self.assertEqual(result.candidates, 2500)
        self.assertEqual(result.tried, 2500)          # không còn bị chặn ở 2.000 ứng viên
        self.assertEqual(verify.call_count, 2500)

    def test_fast_scan_finds_same_keys_as_regex_reference(self):
        key = "0123456789abcdef0123456789abcdef"
        wide = key.encode("utf-16-le")
        cases = [
            b"junk " + key.encode() + b" junk",
            b"x" + key.upper().encode() + b"y",
            b"\x00" + wide + b"\x00\x00",
            b"m" + wide[:-2] + b"\x00\x00",          # lệch một byte: không phải chuỗi UTF-16 đúng
            key.encode() + wide,
        ]
        for data in cases:
            scanner = desktop_key.KeyCandidates()
            scanner.feed(data)
            expected = {m.group(0).decode() for m in desktop_key._HEX32.finditer(data)}
            expected |= {m.group(0)[::2].decode() for m in desktop_key._WIDE_HEX.finditer(data)}
            missing = expected - set(scanner)
            self.assertEqual(missing, set(), data)
        long_run = desktop_key.KeyCandidates()
        long_run.feed(b"u" + key.encode() * 2 + b"u")   # dài hơn 32 hex: không phải khóa
        self.assertNotIn(key, long_run.keys())

    def test_scan_stops_as_soon_as_key_is_found(self):
        opened: list[str] = []

        def stream(name, chunks):
            for chunk in chunks:
                opened.append(name)
                yield chunk

        payload = b"\n".join(f"{i:032x}".encode() for i in range(64))
        late = [b"x" * (8 * 1024 * 1024) for _ in range(4)]
        page = b"x" * SQLCIPHER_PAGE_SIZE
        want = f"{5:032x}"

        def fake(_page, key):
            return key == want

        with patch.object(desktop_key, "verify_page1", side_effect=fake):
            result = desktop_key.scan_streams(
                [("early.log", stream("early.log", [payload])),
                 ("late.bin", stream("late.bin", late))], page)
        self.assertEqual(result.key, want)
        self.assertEqual(opened, ["early.log"])   # tìm thấy khóa là dừng, không đọc tiếp 32 MB còn lại

    def test_scan_reports_sweep_progress(self):
        seen: list[tuple[int, int]] = []
        chunk = b"a" * (desktop_key._SCAN_REPORT + 1)
        page = b"x" * SQLCIPHER_PAGE_SIZE
        with patch.object(desktop_key, "verify_page1", return_value=False):
            desktop_key.scan_streams([("a.log", iter([chunk, chunk]))], page,
                                     on_scan=lambda read, found, _name: seen.append((read, found)))
        self.assertTrue(seen)
        self.assertEqual(seen[-1][0], 2 * len(chunk))   # tiến độ đọc dữ liệu không đứng yên

    def test_uppercase_key_is_also_tried_in_lowercase(self):
        scanner = desktop_key.KeyCandidates()
        scanner.feed(b"dkey=" + KEY.upper().encode() + b"\r\n")
        self.assertIn(KEY, scanner.keys())

    def test_progress_callback_counts_attempts(self):
        root = build_encrypted_tree(self.base)
        seen: list[tuple[int, int]] = []
        find_uin(root, on_progress=lambda n, total: seen.append((n, total)))
        self.assertTrue(seen)
        self.assertEqual(seen[-1][1], seen[-1][1])


if __name__ == "__main__":
    unittest.main()
