"""Kiểm tra định dạng hash và bộ đọc thông số GPU của hashcat."""
from __future__ import annotations

import os
import subprocess
import tempfile
import time
import unittest
from pathlib import Path
from unittest import mock

from tests.test_backups import (
    android_chat_db,
    build_encrypted_android_backup,
    ios_source_files,
    write_encrypted_itunes_manifest,
)
from zalo_analyzer.core.evidence.android_backup import PasswordChecker as AndroidChecker
from zalo_analyzer.core.evidence.gpu_search import (
    GpuEnvironment,
    HashcatSearcher,
    _attempts_from_status,
    _candidate_index,
    _cracked_from_files,
    _hashcat_mask,
    _parse_devices,
    _parse_nvidia_line,
    _plan_stages,
    _sweep_stale,
    detect_gpu_environment,
    is_bundled_hashcat,
    min_gpu_candidates,
)
from zalo_analyzer.core.evidence.itunes_backup import PasswordChecker as ItunesChecker
from zalo_analyzer.core.evidence.password_search import (
    COMMON_PASSWORDS,
    PasswordSearchOptions,
    mask_space_size,
)
from zalo_analyzer.qt.application.analyze_case import AnalyzeCaseUseCase


class GpuHashFormatTests(unittest.TestCase):
    def test_android_hashcat_hash(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            db = root / "zalo.db"
            android_chat_db(db)
            image = root / "backup.ab"
            build_encrypted_android_backup(
                image, [("apps/com.zing.zalo/db/zalo", db.read_bytes())],
                "abc123", rounds=100)
            checker = AndroidChecker(image)
            try:
                target = checker.hashcat_hash()
                self.assertIsNotNone(target)
                mode, line = target
                self.assertEqual(mode, 18900)
                self.assertTrue(line.startswith("$ab$5*1*100*"))
                self.assertEqual(len(line.split("*")), 7)
                self.assertTrue(checker.check("abc123"))
            finally:
                checker.close()

    def test_itunes_hashcat_hash(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp) / "ios"
            rows = ios_source_files(root)
            write_encrypted_itunes_manifest(root, rows, "abc123")
            checker = ItunesChecker(root)
            try:
                target = checker.hashcat_hash()
                self.assertIsNotNone(target)
                mode, line = target
                self.assertEqual(mode, 14800)
                self.assertTrue(line.startswith("$itunes_backup$*10*"))
                self.assertEqual(len(line.split("*")), 7)
                self.assertTrue(checker.check("abc123"))
            finally:
                checker.close()


class GpuParserTests(unittest.TestCase):
    def test_parse_hashcat_devices_keeps_only_gpu(self) -> None:
        text = """OpenCL Info:
  Backend Device ID #01
    Type...........: GPU
    Name...........: NVIDIA GeForce RTX 3060
    Memory.Total...: 12287 MB (limited to 3071 MB allocatable in one block)
    Driver.Version.: 610.88
  Backend Device ID #02
    Type...........: CPU
    Name...........: Intel(R) Core(TM) i7
    Memory.Total...: 32768 MB
    Driver.Version.: 2024.1
"""
        devices = _parse_devices(text)
        self.assertEqual(len(devices), 1)
        self.assertEqual(devices[0].name, "NVIDIA GeForce RTX 3060")
        self.assertEqual(devices[0].memory_total, 12287)
        self.assertEqual(devices[0].driver, "610.88")

    def test_parse_nvidia_metrics(self) -> None:
        self.assertEqual(_parse_nvidia_line("99, 2048, 12288, 52, 78.5, 77"),
                         (99, 2048, 12288, 78.5, 77))
        self.assertEqual(_parse_nvidia_line("[N/A], [N/A], [N/A], [N/A], [N/A], [N/A]"),
                         (None, None, None, None, None))
        self.assertEqual(_parse_nvidia_line("99"), (None, None, None, None, None))

    def test_old_hashcat_falls_back_without_profile_dir(self) -> None:
        info = """OpenCL Info:
  Backend Device ID #01
    Type...........: GPU
    Name...........: NVIDIA GeForce RTX 3060
    Memory.Total...: 12287 MB
    Driver.Version.: 610.88
"""
        bad = subprocess.CompletedProcess([], 1, "", "unknown option --profile-dir")
        good = subprocess.CompletedProcess([], 0, info, "")
        with tempfile.TemporaryDirectory() as tmp:
            exe = Path(tmp) / "hashcat.exe"
            exe.write_text("", encoding="utf-8")
            with mock.patch("zalo_analyzer.core.evidence.gpu_search.find_hashcat",
                            return_value=str(exe)), \
                    mock.patch("zalo_analyzer.core.evidence.gpu_search._run_hidden",
                               side_effect=[bad, good]) as run:
                env = detect_gpu_environment(refresh=True)
        self.assertTrue(env.available)
        self.assertFalse(env.supports_profile_dir)
        self.assertEqual(run.call_count, 2)
        self.assertNotIn("--profile-dir", run.call_args_list[1].args[0])

    def test_read_cracked_password_prefers_outfile(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            outfile = root / "out.txt"
            potfile = root / "hashcat.potfile"
            outfile.write_text("abc123\n", encoding="utf-8")
            potfile.write_text("$ab$5*1*1000*...:ignored\n", encoding="utf-8")
            self.assertEqual(_cracked_from_files(outfile, potfile), "abc123")
            outfile.write_text("", encoding="utf-8")
            self.assertEqual(_cracked_from_files(outfile, potfile), "ignored")

    def test_find_password_falls_back_to_cpu_without_hashcat(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            db = root / "zalo.db"
            android_chat_db(db)
            image = root / "backup.ab"
            build_encrypted_android_backup(
                image, [("apps/com.zing.zalo/db/zalo", db.read_bytes())],
                "abc123", rounds=100)
            statuses = []
            with mock.patch(
                    "zalo_analyzer.core.evidence.gpu_search.detect_gpu_environment",
                    return_value=GpuEnvironment(error="Chưa tìm thấy hashcat")):
                result = AnalyzeCaseUseCase.find_password(
                    image, "Android Backup",
                    PasswordSearchOptions(words=("abc123",), variants=False,
                                          use_common=False, use_pin=False,
                                          use_gpu=True),
                    on_gpu=statuses.append)
            self.assertTrue(result.found)
            self.assertEqual(result.password, "abc123")
            self.assertEqual(statuses[-1].backend, "CPU")


class GpuProgressTests(unittest.TestCase):
    def test_prefers_reported_progress(self) -> None:
        payload = {"progress": [500, 30001],
                   "devices": [{"device_type": "GPU", "speed": 1520}],
                   "time_running": 10}
        self.assertEqual(_attempts_from_status(payload, 10.0, 30001), 500)

    def test_estimates_when_hashcat_reports_zero_progress(self) -> None:
        # Hashcat 8.1 báo [0, tổng] trong lúc chạy; dùng speed * time_running.
        payload = {"progress": [0, 30001],
                   "devices": [{"device_type": "GPU", "speed": 1520}],
                   "time_running": 11}
        self.assertEqual(_attempts_from_status(payload, 20.0, 30001), 16720)

    def test_estimate_is_capped_at_candidate_count(self) -> None:
        payload = {"progress": [0, 100],
                   "devices": [{"device_type": "GPU", "speed": 999}],
                   "time_running": 90}
        self.assertEqual(_attempts_from_status(payload, 90.0, 100), 100)

    def test_ignores_cpu_speed_for_estimate(self) -> None:
        payload = {"progress": [0, 10],
                   "devices": [{"device_type": "CPU", "speed": 999999}],
                   "time_running": 5}
        self.assertEqual(_attempts_from_status(payload, 5.0, 10), 0)

    def test_detects_path_inside_bundled_hashcat_folder(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp) / "tools" / "hashcat"
            root.mkdir(parents=True)
            exe = root / "hashcat.exe"
            exe.write_bytes(b"")
            other = Path(tmp) / "hashcat.exe"
            other.write_bytes(b"")
            with mock.patch(
                    "zalo_analyzer.core.evidence.gpu_search._bundled_hashcat_roots",
                    return_value=[root]):
                self.assertTrue(is_bundled_hashcat(str(exe)))
                self.assertFalse(is_bundled_hashcat(str(other)))

    def test_candidate_index_finds_attempt_number(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "candidates.txt"
            path.write_bytes(b"wrong\nabc123\nnext\n")
            self.assertEqual(_candidate_index(path, "abc123"), 2)
            self.assertEqual(_candidate_index(path, "missing"), 0)


class GpuPlannerTests(unittest.TestCase):
    def test_uses_native_mask_when_it_fits_budget(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            options = PasswordSearchOptions(
                use_common=False, use_pin=False, variants=False,
                mask="?u?l?l?l", max_attempts=10_000_000)
            stages = _plan_stages(Path(tmp), options)
            self.assertEqual(len(stages), 1)
            self.assertEqual(stages[0].pre[:2], ("-a", "3"))
            self.assertEqual(stages[0].post, ("?u?l?l?l",))
            self.assertEqual(stages[0].count, mask_space_size(options.mask))

    def test_custom_charset_symbols_are_emitted_before_hash(self) -> None:
        mask, flags = _hashcat_mask("?a?a")
        self.assertEqual(mask, "?1?1")
        self.assertEqual(len(flags), 1)
        self.assertEqual(flags[0][0], "1")

    def test_mask_too_large_for_budget_falls_back_to_file(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            options = PasswordSearchOptions(
                use_common=False, use_pin=False, variants=False,
                mask="?d?d?d", max_attempts=100)
            stages = _plan_stages(Path(tmp), options)
            self.assertEqual(len(stages), 1)
            self.assertEqual(stages[0].pre, ("-a", "0"))
            self.assertIsNotNone(stages[0].wordlist)
            assert stages[0].wordlist is not None
            lines = stages[0].wordlist.read_text(encoding="utf-8").splitlines()
            self.assertEqual(len(lines), 100)

    def test_default_pin_uses_native_increment(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            options = PasswordSearchOptions(
                words=(), use_common=False, use_pin=True, variants=False,
                max_attempts=2_000_000)
            stages = _plan_stages(Path(tmp), options)
            self.assertEqual(len(stages), 1)
            self.assertEqual(stages[0].post, ("?d" * 6,))
            self.assertIn("--increment-min", stages[0].pre)
            self.assertIn("--increment-max", stages[0].pre)
            self.assertEqual(stages[0].count, 1_110_000)

    def test_common_passwords_run_before_native_pin(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            options = PasswordSearchOptions(
                words=(), use_common=True, use_pin=True, variants=False,
                max_attempts=2_000_000)
            stages = _plan_stages(Path(tmp), options)
            self.assertEqual([stage.pre[0] for stage in stages], ["-a", "-a"])
            self.assertEqual(stages[0].pre, ("-a", "0"))
            self.assertEqual(stages[0].count, len(COMMON_PASSWORDS))
            self.assertEqual(stages[1].post, ("?d" * 6,))

    def test_rules_expand_wordlist_on_gpu(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            words = tuple("w%d" % index for index in range(200))
            options = PasswordSearchOptions(
                words=words, use_common=False, use_pin=False, variants=False,
                max_attempts=1_000_000, rules="best66.rule")
            stages = _plan_stages(Path(tmp), options)
            self.assertEqual(len(stages), 1)
            self.assertEqual(stages[0].pre, ("-a", "0", "-r", "best66.rule"))
            self.assertEqual(stages[0].count, 13_200)

    def test_hybrid_appends_suffix_on_gpu(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            words = tuple("w%d" % index for index in range(100))
            options = PasswordSearchOptions(
                words=words, use_common=False, use_pin=False, variants=False,
                max_attempts=20_000, suffix_mask="?d?d")
            stages = _plan_stages(Path(tmp), options)
            self.assertEqual(len(stages), 1)
            self.assertEqual(stages[0].pre, ("-a", "6"))
            self.assertEqual(stages[0].post[0].endswith("words.txt"), True)
            self.assertEqual(stages[0].post[1], "?d?d")
            self.assertEqual(stages[0].count, 10_000)

    def test_rules_and_suffix_are_separate_stages(self) -> None:
        # -a 6 áp rules sau mask, nên phải tách hai lượt để tập ứng viên đúng ý.
        with tempfile.TemporaryDirectory() as tmp:
            words = tuple("w%d" % index for index in range(100))
            options = PasswordSearchOptions(
                words=words, use_common=False, use_pin=False, variants=False,
                max_attempts=20_000, rules="best66.rule", suffix_mask="?d")
            stages = _plan_stages(Path(tmp), options)
            self.assertEqual([stage.pre[:2] for stage in stages],
                             [("-a", "0"), ("-a", "6")])
            self.assertEqual([stage.count for stage in stages], [6_600, 1_000])

    def test_stale_sessions_are_swept_but_recent_kept(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            old_dir = root / "zalo-abc-old"
            recent_dir = root / "zalo-abc-recent"
            old_file = root / "zalo-abc-old-0.restore"
            other = root / "zalo-def-old"
            for path in (old_dir, recent_dir, other):
                path.mkdir()
            old_file.write_text("x", encoding="utf-8")
            stale = time.time() - 8 * 24 * 60 * 60
            for path in (old_dir, old_file, other):
                os.utime(path, (stale, stale))
            _sweep_stale(root, "abc")
            self.assertFalse(old_dir.exists())
            self.assertFalse(old_file.exists())
            self.assertTrue(recent_dir.exists())
            self.assertTrue(other.exists())

    def test_mode_specific_gpu_threshold(self) -> None:
        self.assertEqual(min_gpu_candidates(14800), 1)
        self.assertEqual(min_gpu_candidates(18900), 1_000)
        self.assertEqual(min_gpu_candidates(18900, 200), 200)
        self.assertEqual(min_gpu_candidates(18900, 10_000_000), 1_000)

@unittest.skipUnless(os.environ.get("HASHCAT_TEST_PATH"),
                     "đặt HASHCAT_TEST_PATH để chạy kiểm thử GPU thật")
class GpuIntegrationTests(unittest.TestCase):
    def test_hashcat_finds_android_password(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            db = root / "zalo.db"
            android_chat_db(db)
            image = root / "backup.ab"
            build_encrypted_android_backup(
                image, [("apps/com.zing.zalo/db/zalo", db.read_bytes())],
                "abc123", rounds=100)
            checker = AndroidChecker(image)
            try:
                mode, line = checker.hashcat_hash()
                statuses = []
                searcher = HashcatSearcher(os.environ["HASHCAT_TEST_PATH"], mode, line)
                result = searcher.search(
                    PasswordSearchOptions(words=("wrong", "abc123"), variants=False,
                                          use_common=False, use_pin=False,
                                          max_attempts=10),
                    min_candidates=1, on_status=statuses.append)
                self.assertIsNotNone(result)
                self.assertTrue(result.found)
                self.assertEqual(result.password, "abc123")
                self.assertTrue(statuses)
                self.assertEqual(statuses[-1].backend, "GPU")
            finally:
                checker.close()

    def test_hashcat_finds_itunes_password(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp) / "ios"
            rows = ios_source_files(root)
            write_encrypted_itunes_manifest(root, rows, "abc123")
            checker = ItunesChecker(root)
            try:
                mode, line = checker.hashcat_hash()
                searcher = HashcatSearcher(os.environ["HASHCAT_TEST_PATH"], mode, line)
                result = searcher.search(
                    PasswordSearchOptions(words=("wrong", "abc123"), variants=False,
                                          use_common=False, use_pin=False,
                                          max_attempts=10),
                    min_candidates=1)
                self.assertIsNotNone(result)
                self.assertTrue(result.found)
                self.assertEqual(result.password, "abc123")
            finally:
                checker.close()


if __name__ == "__main__":
    unittest.main()
