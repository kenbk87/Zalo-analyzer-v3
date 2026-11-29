import json
import os
import random
import struct
import tempfile
import unittest
from pathlib import Path

import pandas as pd

from tests.test_core import SAMPLE
from zalo_analyzer.core.evidence.fs_index import FsIndex
from zalo_analyzer.core.parsers.binnet import binnet_to_dict, binnet_views, describe_binnet, dump_binnet, render_binnet
from zalo_analyzer.core.services.summary import conversation_summary


def sample_df(n=25):
    df = pd.DataFrame({
        "ID hội thoại": [str(i % 3) for i in range(n)],
        "Tên hội thoại": [f"C{i % 3}" for i in range(n)],
        "Thời gian (UTC)": [f"2024-01-{1 + i % 9:02d} 10:00:00" for i in range(n)],
        "Nội dung": [f"Xin chào số {i}" if i % 2 else f"tạm biệt {i}" for i in range(n)],
    })
    df.index = pd.RangeIndex(1, n + 1, name="STT")
    return df


class BinNetFilterTests(unittest.TestCase):
    def test_sample_main_column_has_only_readable_data(self):
        summary, detail = binnet_views(SAMPLE)
        self.assertEqual(summary, "Cuộc gọi: 1 phút 17 giây | https://zalo.me")
        self.assertEqual(render_binnet(SAMPLE), summary)
        # tham số kỹ thuật nằm ở cột riêng, không lẫn vào cột chính
        self.assertEqual(detail, "[recommened.calltime] calltype=0; callback=1; reason=-1; duration=77 số: 0xc7=-1")
        for noise in ("calltype", "{", "recommened", "0x"):
            self.assertNotIn(noise, summary)

    def test_printable_integers_are_not_text(self):
        blob = (b"\x00\x00\x00\x01\x00\x00\x00\x15" b"\x00\x00\x00\x07\x00\x00\x00\x04\x00\x00\x00A"
                b"\x00\x00\x00\x08\x00\x00\x00\x01,")
        self.assertEqual(render_binnet(blob), "")
        self.assertEqual([n[2] for n in describe_binnet(blob).numbers], [65, 44])

    def test_symbol_only_text_is_not_shown(self):
        # chuỗi toàn ký hiệu/số hợp lệ UTF-8 nhưng vô nghĩa (thường là số nguyên bị đọc nhầm)
        blob = b"\x00\x00\x00\x01\x00\x00\x00\x18" b"\x00\x00\x00\x07\x00\x00\x00\x04 !\"#" b"\x00\x00\x00\x08\x00\x00\x00\x04" b"1234"
        self.assertEqual(render_binnet(blob), "")
        self.assertEqual(describe_binnet(blob).minor, ['!"#', "1234"])

    def test_numbers_kept_in_structured_output(self):
        d = binnet_to_dict(SAMPLE)
        self.assertEqual(d[15][0xc7], -1)
        self.assertEqual(d[6][0x2d], "recommened.calltime")

    def test_fallback_keeps_only_meaningful_strings(self):
        bad = b"\x01\x02xin ch\xc3\xa0o c\xe1\xba\xa3 nh\xc3\xb3m\x00\x07\x00\xff\xfe\x00zalo.me/abc\x00\x05"
        self.assertEqual(render_binnet(bad), "xin chào cả nhóm | zalo.me/abc")

    def test_random_binary_does_not_leak_junk(self):
        rnd = random.Random(7)
        n = 2000
        pure = sum(bool(render_binnet(bytes(rnd.randrange(256) for _ in range(rnd.randrange(20, 200))))) for _ in range(n))
        ascii_heavy = sum(bool(render_binnet(bytes(rnd.choice(range(32, 127)) if rnd.random() < 0.6 else rnd.randrange(256)
                                                 for _ in range(rnd.randrange(20, 200))))) for _ in range(n))
        self.assertLess(pure / n, 0.005)
        self.assertLess(ascii_heavy / n, 0.02)

    def test_real_vietnamese_text_is_kept(self):
        for text in ("xin chào cả nhóm", "Chuyển khoản thành công", "Bạn đã nhận được 500.000đ", "Đã gửi 2 ảnh",
                     "Nguyễn Văn Á gửi file báo cáo.pdf", "https://zalo.me/abc", "zalo.me/g/xyz"):
            self.assertEqual(render_binnet(b"\x01\x02" + text.encode() + b"\x00\x07\x00\xff"), text)

    def test_nested_json_is_flattened(self):
        payload = b'{"a":{"b":1,"c":[true,null,"x"]},"empty":"","n":null}'
        blob = struct.pack(">II", 1, 8 + len(payload)) + struct.pack(">II", 7, len(payload)) + payload
        self.assertEqual(describe_binnet(blob).params, {"a.b": "1", "a.c[0]": "true", "a.c[2]": "x"})

    def test_non_byte_binnet_values_do_not_crash(self):
        # Cột BinNet có thể bị ghi sai kiểu (INTEGER âm) trong một số bản DB: trước đây bytes(-1) ném
        # "ValueError: negative count" làm hỏng cả quá trình phân tích.
        self.assertEqual(binnet_views(-1), ("", "BinNet kiểu số: -1"))
        self.assertEqual(binnet_views(123), ("", "BinNet kiểu số: 123"))
        self.assertEqual(binnet_views(1.5), ("", "BinNet kiểu số: 1.5"))
        self.assertEqual(binnet_views(memoryview(SAMPLE)), binnet_views(SAMPLE))

    def test_dump_shows_structure_and_hex(self):
        dump = dump_binnet(SAMPLE)
        self.assertIn("Cấu trúc TLV hợp lệ: 2 phần", dump)
        self.assertIn("recommened.calltime", dump)
        self.assertIn("Hex:", dump)


class SummarySettingsIndexTests(unittest.TestCase):
    def test_summary(self):
        s = conversation_summary(sample_df())
        self.assertEqual(int(s["Số tin nhắn"].sum()), 25)
        self.assertEqual(list(s.columns)[0], "ID hội thoại")

    def test_settings_roundtrip(self):
        from zalo_analyzer.app import settings
        with tempfile.TemporaryDirectory() as d:
            os.environ["ZALO_ANALYZER_SETTINGS"] = str(Path(d) / "s.json")
            self.assertEqual(settings.load_settings()["tz"], "UTC+7")
            data = settings.load_settings()
            data.update(dark=False, tz="UTC+9", unknown="x")
            settings.save_settings(data)
            back = settings.load_settings()
            self.assertEqual((back["dark"], back["tz"]), (False, "UTC+9"))
            self.assertNotIn("unknown", json.loads(Path(os.environ["ZALO_ANALYZER_SETTINGS"]).read_text()))
            Path(os.environ["ZALO_ANALYZER_SETTINGS"]).write_text("{hỏng", encoding="utf-8")
            self.assertTrue(settings.load_settings()["dark"])   # file hỏng -> dùng mặc định

    def test_fs_index(self):
        with tempfile.TemporaryDirectory() as d:
            root = Path(d)
            (root / "A/B/C").mkdir(parents=True)
            (root / "A/B/x.DB").write_bytes(b"1")
            (root / "A/B/C/y.db").write_bytes(b"1")
            idx = FsIndex(root)
            self.assertEqual(idx.file_count, 2)
            self.assertEqual(len(idx.files_ending(".db")), 2)
            self.assertEqual([p.name for p in idx.files_named("X.db")], ["x.DB"])
            self.assertEqual([p.name for p in idx.child_dirs(root / "A" / "B")], ["C"])
            self.assertEqual(len(idx.dirs_ending("a/b")), 1)
            self.assertEqual(len(idx.files_ending(".db", under=root / "A" / "B" / "C")), 1)


if __name__ == "__main__":
    unittest.main()
