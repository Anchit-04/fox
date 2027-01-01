import base64
import io
import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from PIL import Image as Pillow

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from foxharness import paths
from foxharness.media import images
from foxharness.tools import file_tools

def picture(path: Path, size=(40, 30), kind=None, mode="RGB", **options) -> Path:
    Pillow.new(mode, size, "red" if mode == "RGB" else 0).save(path, kind, **options)
    return path


def noise(path: Path, size) -> Path:
    Pillow.frombytes("RGB", size, os.urandom(size[0] * size[1] * 3)).save(path)
    return path


def decoded(image):
    return Pillow.open(io.BytesIO(base64.b64decode(image.data)))


class MediaCase(unittest.TestCase):
    def setUp(self):
        folder, outside = tempfile.TemporaryDirectory(), tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.addCleanup(outside.cleanup)
        self.folder, self.outside = Path(folder.name).resolve(), Path(outside.name).resolve()
        patch = mock.patch.object(paths, "workspace", lambda: self.folder)
        patch.start()
        self.addCleanup(patch.stop)
        file_tools.clear_approved_paths()
        self.addCleanup(file_tools.clear_approved_paths)


class Loading(MediaCase):
    def test_a_small_png_is_sent_untouched(self):
        path = picture(self.folder / "a.png")
        loaded = images.load(path)
        self.assertEqual(loaded.image.media_type, "image/png")
        self.assertEqual(base64.b64decode(loaded.image.data), path.read_bytes())

    def test_a_large_picture_is_scaled_down(self):
        loaded = images.load(picture(self.folder / "a.png", (5152, 1000)))
        self.assertEqual((loaded.size, loaded.sent), ((5152, 1000), (images.MAX_EDGE, 500)))
        self.assertEqual(decoded(loaded.image).size, (images.MAX_EDGE, 500))

    def test_a_heavy_picture_becomes_a_jpeg(self):
        loaded = images.load(noise(self.folder / "a.png", (900, 900)))
        self.assertEqual(loaded.image.media_type, "image/jpeg")
        self.assertLessEqual(len(base64.b64decode(loaded.image.data)), images.MAX_BYTES)

    def test_formats_no_model_takes_are_converted(self):
        for name in ("a.bmp", "a.tiff"):
            with self.subTest(name):
                self.assertEqual(images.load(picture(self.folder / name)).image.media_type, "image/png")

    def test_a_phone_photo_is_turned_the_right_way_up(self):
        exif = Pillow.Exif()
        exif[images.ORIENTATION] = 6
        path = picture(self.folder / "a.jpg", (40, 30), exif=exif)
        self.assertEqual(images.dimensions(path), (30, 40))
        self.assertEqual(decoded(images.load(path).image).size, (30, 40))

    def test_broken_and_unsupported_pictures_say_why(self):
        cut = self.folder / "cut.png"
        cut.write_bytes(noise(self.folder / "a.png", (3000, 40)).read_bytes()[:5000])
        heic = self.folder / "a.heic"
        heic.write_bytes(b"\0\0\0\x18ftypheic" + b"\0" * 40)
        for path, words in ((cut, "damaged"), (heic, "convert it to PNG or JPEG")):
            with self.subTest(path.name), self.assertRaisesRegex(images.ImageError, words):
                images.load(path)


if __name__ == "__main__":
    unittest.main()
