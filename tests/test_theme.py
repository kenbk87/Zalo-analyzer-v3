import tempfile
import unittest
from pathlib import Path

from zalo_analyzer.app.theme import find_theme, palette, patched_script, theme_search_dirs

# Đúng dòng nạp ảnh trong forest-dark.tcl / forest-light.tcl của rdbende
TCL = """namespace eval ttk::theme::forest-dark {
    proc LoadImages {imgdir} { puts $imgdir }
    LoadImages [file join [file dirname [info script]] forest-dark]
}
"""


def touch_png(d: Path):
    d.mkdir(parents=True, exist_ok=True)
    (d / "button.png").write_bytes(b"\x89PNG")


class ThemeLocatorTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)

    def tearDown(self):
        self.tmp.cleanup()

    def test_tcl_and_images_side_by_side(self):
        (self.root / "forest-dark.tcl").write_text(TCL, encoding="utf-8")
        touch_png(self.root / "forest-dark")
        f = find_theme("forest-dark", [self.root])
        self.assertTrue(f.usable)
        self.assertEqual(f.image_dir.parent, f.script.parent)        # không cần vá, dùng `source` gốc

    def test_tcl_in_themes_but_images_at_root_is_patched(self):
        """Trường hợp phổ biến làm theme không nạp được: .tcl trong themes/ còn ảnh ở thư mục gốc."""
        (self.root / "themes").mkdir()
        (self.root / "themes" / "forest-dark.tcl").write_text(TCL, encoding="utf-8")
        touch_png(self.root / "forest-dark")
        f = find_theme("forest-dark", [self.root / "themes", self.root])
        self.assertTrue(f.usable)
        self.assertNotEqual(f.image_dir.parent, f.script.parent)
        text = patched_script(f)
        self.assertNotIn("info script", text)
        self.assertIn("{" + self.root.as_posix() + "}", text)
        self.assertIn("forest-dark]", text)                             # phần ghép tên thư mục ảnh giữ nguyên

    def test_missing_images_reports_reason(self):
        (self.root / "forest-dark.tcl").write_text(TCL, encoding="utf-8")
        f = find_theme("forest-dark", [self.root])
        self.assertFalse(f.usable)
        self.assertIn("thiếu thư mục ảnh 'forest-dark/'", f.notes[0])

    def test_missing_tcl_reports_reason(self):
        f = find_theme("forest-light", [self.root])
        self.assertFalse(f.usable)
        self.assertIn("Không tìm thấy forest-light.tcl", f.notes[0])

    def test_empty_image_dir_is_not_accepted(self):
        (self.root / "forest-dark.tcl").write_text(TCL, encoding="utf-8")
        (self.root / "forest-dark").mkdir()                              # thư mục có nhưng không có .png
        self.assertFalse(find_theme("forest-dark", [self.root]).usable)

    def test_search_dirs_include_extra_and_dedupe(self):
        dirs = theme_search_dirs([self.root, self.root])
        self.assertEqual(dirs[0], self.root)
        self.assertEqual(len({d.resolve() for d in dirs}), len(dirs))

    def test_palettes_have_all_row_colors(self):
        for dark in (True, False):
            self.assertTrue({"row_a", "row_b", "rec_bg", "attr_bg", "fg", "muted"} <= set(palette(dark)))


if __name__ == "__main__":
    unittest.main()
