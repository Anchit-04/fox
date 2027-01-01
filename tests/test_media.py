import base64
import io
import json
import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from PIL import Image as Pillow

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from foxharness import paths
from foxharness.history import History
from foxharness.media import images
from foxharness.providers import ToolOutput, ToolResult, Turn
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


class ReadFile(MediaCase):
    def test_an_image_comes_back_as_a_picture(self):
        picture(self.folder / "a.png")
        result = file_tools.read_file("a.png")
        self.assertIsInstance(result, ToolOutput)
        self.assertEqual(json.loads(result.text), {"path": "a.png", "type": "image/png", "width": 40, "height": 30})
        self.assertEqual(len(result.images), 1)

    def test_the_contents_decide_not_the_name(self):
        picture(self.folder / "a.txt", kind="PNG")
        (self.folder / "b.png").write_text("just text")
        self.assertIsInstance(file_tools.read_file("a.txt"), ToolOutput)
        self.assertIn("just text", file_tools.read_file("b.png"))

    def test_other_binary_files_are_refused_and_text_still_reads(self):
        (self.folder / "a.bin").write_bytes(b"\x01\0\x02" * 50)
        (self.folder / "a.pdf").write_bytes(b"%PDF-1.7\nplain")
        (self.folder / "a.py").write_text("print('caf\u00e9')", encoding="utf-8")
        for name in ("a.bin", "a.pdf"):
            self.assertIn("binary file", json.loads(file_tools.read_file(name))["error"])
        self.assertIn("caf\u00e9", file_tools.read_file("a.py"))

    def test_a_model_without_vision_is_told_so(self):
        output = ToolOutput("{}", [images.load(picture(self.folder / "a.png")).image])
        text, shown = images.for_model(output, True)
        self.assertEqual((text, len(shown)), ("{}\n[1 image attached]", 1))
        text, shown = images.for_model(output, False)
        self.assertIn("can't see images", text)
        self.assertEqual(shown, [])


class InHistory(MediaCase):
    def test_pictures_from_one_step_are_all_shown_once(self):
        image = images.load(picture(self.folder / "a.png")).image
        history = History("task")
        history.add(Turn(role="assistant", text="comparing"))
        for i in range(4):
            history.add_result(ToolResult(f"c{i}", "read_file", "{}", images=[image]))
        history.add(Turn(role="assistant", text="more"))
        for i in range(4):
            history.add_result(ToolResult(f"d{i}", "read_file", "{}", images=[image]))
        history.keep_latest_images(2, slack=3)
        self.assertEqual([sum(len(r.images) for r in t.tool_results) for t in history.turns], [0, 0, 0, 0, 4])


if __name__ == "__main__":
    unittest.main()
