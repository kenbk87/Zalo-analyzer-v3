import tempfile
import unittest
import zipfile
from pathlib import Path

from PIL import Image

from zalo_analyzer.core.evidence.archive import ArchiveReader
from zalo_analyzer.core.jobs import thumbs_job
from zalo_analyzer.core.reporter import Reporter
from zalo_analyzer.core.thumbnails import (THUMB_SIZE, kind_of, make_thumbnail, pillow_available, source_identity,
                                           thumb_key, thumb_path)


def jpeg(path: Path, size=(400, 200), color=(200, 30, 30), exif_orientation=None):
    img = Image.new("RGB", size, color)
    if exif_orientation:
        ex = Image.Exif()
        ex[0x0112] = exif_orientation
        img.save(path, "JPEG", exif=ex)
    else:
        img.save(path, "JPEG")


class ThumbTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)

    def tearDown(self):
        self.tmp.cleanup()

    def test_kind_and_keys(self):
        self.assertTrue(pillow_available())
        self.assertEqual([kind_of(n) for n in ("a.JPG", "b.mp4", "c.amr", "d.pdf", "e.bin")],
                         ["image", "video", "audio", "doc", "other"])
        k1, k2 = thumb_key("/m", "a/b.jpg"), thumb_key("/m", "A/B.JPG")
        self.assertEqual(k1, k2)                                             # không phân biệt hoa/thường
        self.assertNotEqual(k1, thumb_key("/other", "a/b.jpg"))              # khác nguồn -> khác khóa
        self.assertEqual(thumb_path(self.root, k1).name, k1 + ".png")

    def test_image_is_square_thumbnail_keeping_aspect(self):
        src = self.root / "wide.jpg"
        jpeg(src, (400, 200))
        out = self.root / "t.png"
        self.assertEqual(make_thumbnail(src, out), "image")
        im = Image.open(out)
        self.assertEqual(im.size, (THUMB_SIZE, THUMB_SIZE))
        self.assertEqual(im.getpixel((THUMB_SIZE // 2, THUMB_SIZE // 2))[3], 255)    # giữa ảnh có màu
        self.assertEqual(im.getpixel((THUMB_SIZE // 2, 2))[3], 0)                    # phần dư trên/dưới trong suốt

    def test_exif_rotation_is_applied(self):
        src = self.root / "rot.jpg"
        jpeg(src, (400, 200), exif_orientation=6)             # xoay 90°: ảnh ngang thành ảnh dọc
        out = self.root / "t.png"
        make_thumbnail(src, out)
        im = Image.open(out)
        self.assertEqual(im.getpixel((2, THUMB_SIZE // 2))[3], 0)                    # dư hai bên -> đang là ảnh dọc

    def test_non_image_and_broken_files_get_icons(self):
        (self.root / "v.mp4").write_bytes(b"x")
        (self.root / "bad.jpg").write_bytes("không phải ảnh".encode())
        self.assertEqual(make_thumbnail(self.root / "v.mp4", self.root / "v.png"), "video")
        self.assertEqual(make_thumbnail(self.root / "bad.jpg", self.root / "b.png"), "broken")
        for n in ("v.png", "b.png"):
            self.assertEqual(Image.open(self.root / n).size, (THUMB_SIZE, THUMB_SIZE))

    def test_job_folder_and_archive_sources_with_cache(self):
        media = self.root / "media"
        (media / "sub").mkdir(parents=True)
        jpeg(media / "sub" / "a.jpg")
        (media / "clip.mp4").write_bytes(b"x")
        archive = self.root / "i.zip"
        with zipfile.ZipFile(archive, "w") as zf:
            zf.write(media / "sub" / "a.jpg", "X/Zalo/b/c.jpg")
            zf.writestr("X/Zalo/junk.bin", "x" * 1000)
        sources = [{"path": str(media)}, {"archive": str(archive), "archive_prefix": "X/Zalo", "path": None}]
        items = [[1, 0, "sub/a.jpg"], [2, 0, "clip.mp4"], [3, 1, "b/c.jpg"], [4, 0, "khong_co.jpg"]]
        cache = self.root / "cache"
        res = thumbs_job(Reporter(), {"items": items, "sources": sources, "cache_dir": str(cache), "size": THUMB_SIZE})
        self.assertEqual(res["made"], 3)                                     # tệp không tồn tại bị bỏ qua
        for _id, idx, rel in items[:3]:
            self.assertTrue(thumb_path(cache, thumb_key(source_identity(sources[idx]), rel)).is_file(), rel)
        self.assertFalse(thumb_path(cache, thumb_key(source_identity(sources[0]), "khong_co.jpg")).is_file())
        again = thumbs_job(Reporter(), {"items": items, "sources": sources, "cache_dir": str(cache), "size": THUMB_SIZE})
        self.assertEqual(again["made"], 0)                                   # lần sau dùng cache, không làm lại

    def test_extract_members_single_pass(self):
        archive = self.root / "i.zip"
        with zipfile.ZipFile(archive, "w") as zf:
            for n in ("a/1.txt", "a/2.txt", "a/3.txt"):
                zf.writestr(n, n)
        wanted = {"a/1.txt": self.root / "o1", "A/3.TXT": self.root / "o3", "a/none.txt": self.root / "on", "../x": self.root / "ox"}
        self.assertEqual(ArchiveReader(archive).extract_members(wanted), 2)
        self.assertEqual((self.root / "o3").read_text(), "a/3.txt")
        self.assertFalse((self.root / "on").exists() or (self.root / "ox").exists())


if __name__ == "__main__":
    unittest.main()
