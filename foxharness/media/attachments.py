from dataclasses import asdict, dataclass, replace
from pathlib import Path

from foxharness.media import images
from foxharness.providers import Image, Turn

MAX_IMAGES = 10
HEAD_BYTES = 32
NOT_SEEN = ("\n[The model you run on can't see images, so the ones above are not shown to you. Tell the user that "
            "if their request depends on them.]")


@dataclass(frozen=True)
class Attachment:
    path: str
    name: str
    kind: str
    detail: str
    error: str | None = None


def file_size(size: int) -> str:
    if size < 1000:
        return f"{size} bytes"
    return f"{size / 1000:.0f} KB" if size < 1_000_000 else f"{size / 1_000_000:.1f} MB"


def describe(path: str) -> Attachment:
    target = Path(path)
    try:
        if target.is_dir():
            return Attachment(path, target.name, "folder", "folder")
        size = file_size(target.stat().st_size)
        if not target.is_file():
            return Attachment(path, target.name, "file", "", error="it isn't a regular file")
        with open(target, "rb") as file:
            head = file.read(HEAD_BYTES)
    except OSError as e:
        return Attachment(path, target.name, "file", "", error=e.strerror or str(e))
    if not images.is_image(head):
        return Attachment(path, target.name, "file", size)
    try:
        width, height = images.dimensions(target)
    except images.ImageError as e:
        return Attachment(path, target.name, "image", size, error=str(e))
    return Attachment(path, target.name, "image", f"{width}x{height}")


def describe_all(paths: list[str]) -> list[dict]:
    return [asdict(describe(path)) for path in paths]


def human_turn(text: str | None, paths: list[str]) -> tuple[Turn, list[dict]]:
    if not paths:
        return Turn(role="user", text=text), []
    found: list[Attachment] = []
    shown: list[Image] = []
    lines = []
    for path in paths:
        item = describe(path)
        note = "open it with your tools"
        if item.kind == "image" and item.error is None:
            if len(shown) < MAX_IMAGES:
                try:
                    shown.append(images.load(Path(path)).image)
                    note = f"image {len(shown)} in this message"
                except (images.ImageError, OSError) as e:
                    item = replace(item, error=str(e))
            else:
                note = "not shown, there are too many images in this message; read_file opens it"
        found.append(item)
        lines.append(_line(item, note))
    turn = Turn(role="user", text=f"{text or ''}\n\n{_block(lines)}", images=shown, attachments=list(paths))
    return turn, [asdict(item) for item in found]


def visible(turns: list[Turn], sees: bool) -> list[Turn]:
    if sees or not any(turn.images for turn in turns):
        return turns
    return [replace(turn, images=[], text=(turn.text or "") + NOT_SEEN) if turn.images else turn for turn in turns]


def with_note(text: str, paths: list[str]) -> str:
    if not paths:
        return text
    return f"{text}\n\n{_block([_line(describe(path), 'open it with your tools') for path in paths])}"


def _block(lines: list[str]) -> str:
    return "[Files the user attached]\n" + "\n".join(lines)


def _line(item: Attachment, what: str) -> str:
    path = "".join(c if c.isprintable() or c == "\u202f" else "?" for c in item.path)
    if item.error:
        return f"- {path}: couldn't be opened, {item.error}"
    return f"- {path} ({item.detail}): {what}"
