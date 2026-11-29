import io
import unittest

from PIL import Image

from zalo_analyzer.app.rounded import build_image_set, hex_rgb, rounded_rect
from zalo_analyzer.app.theme import _BUILTIN


def load(data: bytes) -> Image.Image:
    return Image.open(io.BytesIO(data)).convert("RGBA")


class RoundedImageTests(unittest.TestCase):
    def test_corners_are_transparent_and_center_is_filled(self):
        im = load(rounded_rect(40, 40, 10, (200, 0, 0), (0, 0, 200), 1.0, 0))
        self.assertEqual(im.getpixel((0, 0))[3], 0)                       # góc trong suốt -> thấy nền bên dưới
        self.assertEqual(im.getpixel((39, 39))[3], 0)
        self.assertEqual(im.getpixel((20, 20)), (200, 0, 0, 255))        # giữa là màu nền
        self.assertEqual(im.getpixel((20, 0))[:3], (0, 0, 200))          # cạnh là màu viền

    def test_margin_leaves_transparent_gap_so_adjacent_buttons_do_not_touch(self):
        im = load(rounded_rect(22, 22, 8, (50, 50, 50), (80, 80, 80), 1.0, 2))
        self.assertEqual([im.getpixel((x, 11))[3] for x in (0, 1)], [0, 0])
        self.assertGreater(im.getpixel((11, 11))[3], 0)

    def test_per_corner_radii_round_only_the_top_for_tabs(self):
        im = load(rounded_rect(30, 30, (10, 10, 0, 0), (60, 60, 60), (90, 90, 90), 1.0, 0))
        self.assertEqual(im.getpixel((0, 0))[3], 0)                       # trên: bo
        self.assertEqual(im.getpixel((0, 29))[3], 255)                    # dưới: vuông (liền với trang)

    def test_full_image_set_for_both_palettes(self):
        for dark in (True, False):
            imgs = build_image_set(_BUILTIN[dark])
            self.assertGreaterEqual(len(imgs), 30)
            for name, data in imgs.items():
                self.assertEqual(data[:8], b"\x89PNG\r\n\x1a\n", name)
                self.assertGreater(load(data).size[0], 0, name)
            for needed in ("btn", "btn_hover", "btn_press", "btn_dis", "acc", "field", "field_focus", "tab", "tab_sel",
                           "card", "chk", "chk_on", "rad", "rad_on", "chev", "v_thumb", "h_thumb"):
                self.assertIn(needed, imgs)

    def test_large_image_keeps_uniform_middle_rows_and_rounded_corners(self):
        # Ảnh lớn được dựng theo hàng (chỉ tính chính xác phần mép): hàng giữa phải đồng nhất, góc vẫn trong suốt.
        im = load(rounded_rect(700, 260, 11, (20, 21, 24), (67, 70, 76), 1.0, 1))
        middle = [im.getpixel((x, 130)) for x in range(20, 680)]
        self.assertEqual(set(middle), {(20, 21, 24, 255)})
        self.assertEqual(im.getpixel((0, 0))[3], 0)
        self.assertEqual(im.getpixel((699, 259))[3], 0)
        self.assertEqual(im.getpixel((350, 1))[:3], (67, 70, 76))          # viền trên
        for y in (0, 130, 259):                                            # đối xứng trái/phải
            self.assertEqual(im.getpixel((40, y)), im.getpixel((700 - 41, y)))

    def test_images_are_big_enough_for_real_widgets(self):
        # ttk kéo giãn ảnh nine-patch tới kích thước widget; ảnh quá nhỏ làm việc kéo giãn tốn hàng chục ms mỗi
        # widget (cửa sổ đơ nhiều giây sau khi mở). Giữ ảnh gần với kích thước widget thật trong app.
        imgs = build_image_set(_BUILTIN[True])
        for name, min_w, min_h in (("btn", 140, 48), ("field", 200, 36), ("tab", 140, 36),
                                   ("card", 600, 200), ("v_thumb", 12, 200), ("v_trough", 12, 200)):
            im = load(imgs[name])
            self.assertGreaterEqual(im.width, min_w, name)
            self.assertGreaterEqual(im.height, min_h, name)

    def test_checked_box_has_white_tick(self):
        im = load(build_image_set(_BUILTIN[True])["chk_on"])
        whites = sum(1 for x in range(im.width) for y in range(im.height) if im.getpixel((x, y))[:3] == (255, 255, 255))
        self.assertGreater(whites, 8)

    def test_hex_rgb(self):
        self.assertEqual(hex_rgb("#3b82f6"), (59, 130, 246))


if __name__ == "__main__":
    unittest.main()
