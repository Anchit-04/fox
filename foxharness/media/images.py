import base64
import io
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path

from foxharness.providers import Image, ToolOutput

MAX_EDGE = 2576
MAX_BYTES = 1_500_000
MAX_FILE_BYTES = 100_000_000
JPEG_QUALITIES = (90, 80, 65)
SENDABLE = {"PNG": "image/png", "JPEG": "image/jpeg", "GIF": "image/gif", "WEBP": "image/webp"}
ORIENTATION = 0x0112


class ImageError(Exception):
    pass


@dataclass(frozen=True)
class Loaded:
    image: Image
    size: tuple[int, int]
    sent: tuple[int, int]


def is_image(head: bytes) -> bool:
    return (head.startswith((b"\x89PNG\r\n\x1a\n", b"\xff\xd8\xff", b"GIF87a", b"GIF89a", b"II*\0", b"MM\0*"))
            or head[:4] == b"RIFF" and head[8:12] == b"WEBP"
            or head[:2] == b"BM" and head[6:10] == b"\0\0\0\0"
            or is_heic(head))


def is_heic(head: bytes) -> bool:
    return head[4:8] == b"ftyp" and head[8:12] in (b"heic", b"heix", b"hevc", b"mif1", b"msf1", b"avif")


@contextmanager
def _opened(path: Path):
    from PIL import Image as Pillow

    with open(path, "rb") as file:
        if is_heic(file.read(16)):
            raise ImageError("this image format isn't supported, convert it to PNG or JPEG first")
    if path.stat().st_size > MAX_FILE_BYTES:
        raise ImageError(f"the image is over {MAX_FILE_BYTES // 1_000_000} MB")
    try:
        with Pillow.open(path) as picture:
            yield picture
    except Pillow.DecompressionBombError as e:
        raise ImageError("the image has too many pixels to open safely") from e
    except Exception as e:
        raise ImageError(f"the image is damaged and can't be opened ({e})") from e


def _turned(picture) -> int:
    return picture.getexif().get(ORIENTATION, 1)


def dimensions(path: Path) -> tuple[int, int]:
    with _opened(path) as picture:
        width, height = picture.size
        return (height, width) if _turned(picture) >= 5 else (width, height)


def load(path: Path) -> Loaded:
    with _opened(path) as picture:
        media_type = SENDABLE.get(picture.format or "")
        small = max(picture.size) <= MAX_EDGE and path.stat().st_size <= MAX_BYTES
        if media_type and small and _turned(picture) == 1:
            picture.load()
            return Loaded(_image(media_type, path.read_bytes()), picture.size, picture.size)
        return _converted(picture)


def _converted(picture) -> Loaded:
    from PIL import ImageOps

    picture = ImageOps.exif_transpose(picture)
    size = picture.size
    clear = picture.mode in ("RGBA", "LA", "PA") or "transparency" in picture.info
    picture = picture.convert("RGBA" if clear else "RGB")
    picture.thumbnail((MAX_EDGE, MAX_EDGE))
    data = _encode(picture, "PNG")
    if len(data) <= MAX_BYTES:
        return Loaded(_image("image/png", data), size, picture.size)
    if clear:
        from PIL import Image as Pillow
        page = Pillow.new("RGB", picture.size, "white")
        page.paste(picture, mask=picture.getchannel("A"))
        picture = page
    for quality in JPEG_QUALITIES:
        data = _encode(picture, "JPEG", quality=quality)
        if len(data) <= MAX_BYTES:
            break
    return Loaded(_image("image/jpeg", data), size, picture.size)


def _encode(picture, kind: str, **options) -> bytes:
    out = io.BytesIO()
    picture.save(out, kind, **options)
    return out.getvalue()


def _image(media_type: str, data: bytes) -> Image:
    return Image(media_type, base64.b64encode(data).decode("ascii"))


def for_model(output: ToolOutput, sees: bool) -> tuple[str, list[Image]]:
    if not output.images:
        return output.text, []
    count = f"{len(output.images)} image" + ("s" if len(output.images) > 1 else "")
    if sees:
        return f"{output.text}\n[{count} attached]", output.images
    return f"{output.text}\n[{count} not shown: the model you run on can't see images]", []
