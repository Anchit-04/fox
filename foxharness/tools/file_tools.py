"""
Phase 2 file tools for mini-agent.

Four tools that replace bash-only file access:
  - read_file    : read a file (optionally a line range), with line numbers
  - write_file   : create or fully overwrite a file
  - edit_file    : find-and-replace a unique string, exact match first,
                    whitespace-tolerant fallback second
  - search_files : grep-equivalent, implemented in pure Python so it behaves
                    the same on Windows as everywhere else

Import FILE_TOOLS (schemas) and FILE_TOOL_HANDLERS (name -> function) into
your agent loop alongside the existing bash tool.
"""

import os
import re
import json
import threading
from pathlib import Path

from foxharness import paths
from foxharness.media import images
from foxharness.providers import ToolOutput

# Directories we never want to walk into during search_files — noisy and
# almost never what the agent actually wants to see.
SEARCH_IGNORE_DIRS = {".git", "node_modules", "__pycache__", ".venv", "venv", "dist", "build",
                      ".tox", ".nox", ".eggs", ".mypy_cache", ".pytest_cache", ".ruff_cache", ".cache",
                      ".next", "htmlcov", ".hg", ".svn"}


def _ignored_dir(name: str) -> bool:
    return name in SEARCH_IGNORE_DIRS or name.endswith(".egg-info")


READ_MAX_LINES = 2000
READ_MAX_LINE_CHARS = 2000
READ_MAX_CHARS = 100_000


def _dumps(obj) -> str:
    return json.dumps(obj, ensure_ascii=False)


class PathTraversalError(Exception):
    """Raised when a requested path resolves outside the workspace."""


# Paths a human has explicitly approved this agent from reaching, despite being
# outside the workspace. Thread-local on purpose: one agent loop is one thread
# (approve() blocks the same thread that then runs the tool), so each executor
# gets its own set and no approval ever leaks into another session. A module
# global would be shared by every session in the server process.
_approved = threading.local()


def _approved_paths() -> set[str]:
    if not hasattr(_approved, "paths"):
        _approved.paths = set()
    return _approved.paths


def allow_path(path: str) -> None:
    """Grant this thread access to one path outside the workspace. Called by the
    agent loop only after a human approved that specific call, so consent is
    per-path and per-session, never a blanket lifting of containment.

    Stored resolved, so the grant can't be reused via a different spelling of a
    different file ('../x' from elsewhere) — only the exact target it was for.
    """
    _approved_paths().add(str((paths.workspace() / path).resolve()))


def _attached_paths() -> set[str]:
    if not hasattr(_approved, "attached"):
        _approved.attached = set()
    return _approved.attached


def attach_path(path: str) -> None:
    allow_path(path)
    _attached_paths().add(str((paths.workspace() / path).resolve()))


def is_attached(path: str) -> bool:
    target = (paths.workspace() / path).resolve()
    return any(str(p) in _attached_paths() for p in (target, *target.parents))


def clear_approved_paths() -> None:
    """Drop this thread's grants. Called when an agent run ends, so a pooled or
    reused thread never inherits the last run's approvals."""
    _approved_paths().clear()
    _attached_paths().clear()


def _resolve(path: str) -> Path:
    """Resolve `path` against the workspace and verify it stays inside it —
    unless a human explicitly approved this exact path. Plain path-joining
    trusted the input — a '..' or an absolute path could escape — so this
    resolves to absolute first, then checks containment.

    This is a containment boundary for the file tools only. run_bash_command
    is NOT bounded by it: sandboxd limits memory and process lifetime, not
    filesystem access, so a shell command can reach anywhere the user can.

    The root is read per call, never cached at module level — the workspace is
    chosen at startup, after this module is imported.
    """
    if re.match(r"[a-zA-Z][a-zA-Z0-9+.-]+://", str(path)):
        raise PathTraversalError(
            f"'{path}' is a web address, not a file. Read it with web_fetch, or with browser_snapshot "
            "if it is the page open in the browser."
        )
    root = paths.workspace()
    candidate = (root / path).resolve()
    if str(candidate) in _approved_paths():
        return candidate
    try:
        candidate.relative_to(root)
    except ValueError:
        raise PathTraversalError(
            f"Path '{path}' resolves outside the sandboxed working directory "
            f"({root}). Refusing to access it."
        )
    return candidate


# --- read_file ---------------------------------------------------------------

def _read_image(path: str, target: Path) -> str | ToolOutput:
    try:
        loaded = images.load(target)
    except images.ImageError as e:
        return _dumps({"error": f"{path}: {e}"})
    result = {"path": path, "type": loaded.image.media_type, "width": loaded.size[0], "height": loaded.size[1]}
    if loaded.sent != loaded.size:
        result["note"] = (f"Shown at {loaded.sent[0]}x{loaded.sent[1]}. To see small details, crop a part into a "
                          "new file with a program and read that.")
    return ToolOutput(_dumps(result), [loaded.image])


def _binary(data: bytes) -> bool:
    return data.startswith(b"%PDF-") or b"\0" in data[:8192] and not data.startswith((b"\xff\xfe", b"\xfe\xff"))


def read_file(path: str, offset: int = None, limit: int = None) -> str | ToolOutput:
    """Read a file, optionally a line range, with 1-indexed line numbers."""
    try:
        p = _resolve(path)
        if p.is_dir():
            return _dumps({"error": f"{path} is a directory, not a file"})
        with open(p, "rb") as file:
            head = file.read(32)
        if images.is_image(head):
            return _read_image(path, p)
        data = p.read_bytes()
        if _binary(data):
            return _dumps({"error": f"{path} is a binary file, so it can't be read as text. Use a program that "
                                    "understands this format through run_bash_command."})
        text = data.decode("utf-8", errors="replace").replace("\r\n", "\n")
    except FileNotFoundError:
        return _dumps({"error": f"File not found: {path}"})
    except PathTraversalError as e:
        return _dumps({"error": str(e)})
    except OSError as e:
        return _dumps({"error": str(e)})

    lines = _lines(text) if text else []
    total = len(lines)
    start = max((offset or 1) - 1, 0)
    stop = min(start + min(limit or READ_MAX_LINES, READ_MAX_LINES), total)

    shown = []
    size = 0
    for number in range(start, stop):
        line = lines[number]
        if len(line) > READ_MAX_LINE_CHARS:
            line = line[:READ_MAX_LINE_CHARS] + f" [... {len(line) - READ_MAX_LINE_CHARS} more chars]"
        entry = f"{number + 1:>5}\t{line}"
        if shown and size + len(entry) > READ_MAX_CHARS:
            break
        shown.append(entry)
        size += len(entry) + 1
    end = start + len(shown)

    result = {"total_lines": total, "shown": f"{start + 1}-{end}", "content": "\n".join(shown)}
    if start >= total and total:
        result["note"] = f"offset {start + 1} is past the end of the file ({total} lines)."
    elif end < total:
        result["note"] = f"Showing lines {start + 1}-{end} of {total}. Read on with offset={end + 1}."
    return _dumps(result)


# --- write_file ---------------------------------------------------------------

def _detect_newline(raw: bytes) -> str:
    crlf = raw.count(b"\r\n")
    return "\r\n" if crlf and crlf >= raw.count(b"\n") - crlf else "\n"


def _read_text(p: Path) -> tuple[str, str]:
    raw = p.read_bytes()
    return raw.decode("utf-8").replace("\r\n", "\n"), _detect_newline(raw)


def _write_text(p: Path, text: str, newline: str) -> int:
    data = text.replace("\n", newline).encode("utf-8") if newline != "\n" else text.encode("utf-8")
    p.write_bytes(data)
    return len(data)


def _lines(text: str) -> list[str]:
    lines = text.split("\n")
    if len(lines) > 1 and lines[-1] == "":
        lines.pop()
    return lines


def write_file(path: str, content: str) -> str:
    """Create a new file or fully overwrite an existing one."""
    try:
        p = _resolve(path)
        p.parent.mkdir(parents=True, exist_ok=True)
        if p.is_file():
            newline = _detect_newline(p.read_bytes())
            written = _write_text(p, content.replace("\r\n", "\n"), newline)
        else:
            written = _write_text(p, content, "\n")
        return _dumps({"success": True, "path": path, "bytes_written": written})
    except PathTraversalError as e:
        return _dumps({"error": str(e)})
    except OSError as e:
        return _dumps({"error": str(e)})


# --- edit_file ---------------------------------------------------------------

def _leading_whitespace(line: str) -> str:
    return line[: len(line) - len(line.lstrip())]


def _apply_indent_delta(new_lines: list, old_indent: str, matched_indent: str) -> list:
    """Shift the replacement's indentation by however much the matched block
    differed from old_str's, so a whitespace-tolerant match doesn't come out mis-indented."""
    delta = len(matched_indent) - len(old_indent)
    if delta == 0:
        return new_lines
    result = []
    for line in new_lines:
        if not line.strip():
            result.append(line)
        elif delta > 0:
            result.append(" " * delta + line)
        else:
            strip_count = min(-delta, len(line) - len(line.lstrip(" ")))
            result.append(line[strip_count:])
    return result


def edit_file(path: str, old_str: str, new_str: str) -> str:
    """Replace old_str with new_str. Tier 1: exact match, must be unique.
    Tier 2 (only if tier 1 finds nothing): whitespace-tolerant line match,
    still must be unique, re-indents the replacement to fit."""
    try:
        p = _resolve(path)
        content, newline = _read_text(p)
    except FileNotFoundError:
        return _dumps({"error": f"File not found: {path}"})
    except UnicodeDecodeError:
        return _dumps({"error": f"{path} is not UTF-8 text; edit it with run_bash_command instead"})
    except PathTraversalError as e:
        return _dumps({"error": str(e)})
    except OSError as e:
        return _dumps({"error": str(e)})

    old_str = old_str.replace("\r\n", "\n")
    new_str = new_str.replace("\r\n", "\n")

    # --- Tier 1: exact match ---
    exact_count = content.count(old_str)
    if exact_count == 1:
        new_content = content.replace(old_str, new_str, 1)
        _write_text(p, new_content, newline)
        return _dumps({"success": True, "match_type": "exact", "path": path})
    if exact_count > 1:
        return _dumps({
            "error": f"old_str matched {exact_count} times — must be unique. "
                     "Include more surrounding context to disambiguate."
        })

    # --- Tier 2: whitespace-tolerant fallback (only reached if 0 exact matches) ---
    file_lines = _lines(content)
    old_lines = _lines(old_str)
    n = len(old_lines)
    norm = lambda s: s.strip()

    matches = [
        i for i in range(len(file_lines) - n + 1)
        if [norm(l) for l in file_lines[i:i + n]] == [norm(l) for l in old_lines]
    ]

    if not matches:
        return _dumps({
            "error": "old_str not found, even with whitespace-tolerant matching. "
                     "Re-read the file — it may have changed, or old_str may not "
                     "match the actual content."
        })
    if len(matches) > 1:
        return _dumps({
            "error": f"old_str matched {len(matches)} locations after whitespace "
                     "normalization — must be unique. Include more context."
        })

    start = matches[0]
    matched_indent = _leading_whitespace(file_lines[start])
    old_indent = _leading_whitespace(old_lines[0]) if old_lines else ""
    adjusted_new_lines = _apply_indent_delta(_lines(new_str) if new_str else [], old_indent, matched_indent)

    new_file_lines = file_lines[:start] + adjusted_new_lines + file_lines[start + n:]
    _write_text(p, "\n".join(new_file_lines) + ("\n" if content.endswith("\n") else ""), newline)
    return _dumps({
        "success": True,
        "match_type": "whitespace_tolerant",
        "path": path,
        "note": f"Matched at lines {start + 1}-{start + n} after ignoring whitespace differences.",
    })


# --- list_directory ---------------------------------------------------------

def list_directory(path: str = ".", max_depth: int = 2) -> str:
    """List files and folders under path, up to max_depth, skipping noisy dirs.
    Cross-platform, unlike shelling out to ls/dir/find."""
    try:
        root = _resolve(path)
    except PathTraversalError as e:
        return _dumps({"error": str(e)})
    if not root.exists():
        return _dumps({"error": f"Path not found: {path}"})
    if not root.is_dir():
        return _dumps({"error": f"{path} is a file, not a directory"})

    found = []
    files = {}
    root_depth = len(root.parts)
    for dirpath, dirnames, filenames in os.walk(root):
        dirnames[:] = sorted(d for d in dirnames if not _ignored_dir(d))
        depth = len(Path(dirpath).parts) - root_depth
        if depth >= max_depth:
            dirnames[:] = []  # don't descend further
            continue
        rel_dir = Path(dirpath).relative_to(root)
        for d in dirnames:
            found.append((depth, f"{rel_dir / d}/"))
        for f in sorted(filenames):
            found.append((depth, str(rel_dir / f)))
            files[str(rel_dir / f)] = Path(dirpath) / f
        if len(found) >= LIST_WALK_LIMIT:
            break

    kept = sorted(found)[:LIST_MAX_ENTRIES]
    entries = sorted(entry for _, entry in kept)
    lines = {}
    for entry in [e for e in entries if e in files][:LINE_COUNT_MAX_FILES]:
        count = _line_count(files[entry])
        if count is not None:
            lines[entry] = count
    result = {"path": path, "entries": entries, "count": len(found), "lines": lines}
    if len(found) > len(entries):
        more = "at least " if len(found) >= LIST_WALK_LIMIT else ""
        result["note"] = (f"Showing the {len(entries)} shallowest of {more}{len(found)} entries. "
                          "List a subfolder, or use a smaller max_depth, to see the rest.")
    return _dumps(result)


LIST_MAX_ENTRIES = 1_000
LIST_WALK_LIMIT = 20_000
LINE_COUNT_MAX_FILES = 300
LINE_COUNT_MAX_BYTES = 1_000_000


def _line_count(path: Path) -> int | None:
    try:
        if path.stat().st_size > LINE_COUNT_MAX_BYTES:
            return None
        data = path.read_bytes()
    except OSError:
        return None
    if b"\0" in data[:8192]:
        return None
    return data.count(b"\n") + (1 if data and not data.endswith(b"\n") else 0)


# --- search_files ---------------------------------------------------------------

def search_files(pattern: str, path: str = ".") -> str:
    """Regex search across text files under `path`, grep-style, cross-platform."""
    try:
        root = _resolve(path)
    except PathTraversalError as e:
        return _dumps({"error": str(e)})
    try:
        regex = re.compile(pattern)
    except re.error as e:
        return _dumps({"error": f"Invalid regex: {e}"})

    if not root.exists():
        return _dumps({"error": f"Path not found: {path}"})
    targets = [root] if root.is_file() else _walk_files(root)
    results = []
    skipped = 0
    for fpath in targets:
        try:
            if fpath.stat().st_size > SEARCH_MAX_FILE_BYTES:
                skipped += 1
                continue
            text = fpath.read_bytes().decode("utf-8").replace("\r\n", "\n")
        except (UnicodeDecodeError, OSError):
            continue
        shown = _shown_path(fpath)
        for lineno, line in enumerate(_lines(text), start=1):
            if regex.search(line):
                line = line.strip()
                if len(line) > SEARCH_MAX_LINE_CHARS:
                    line = line[:SEARCH_MAX_LINE_CHARS] + " [...]"
                results.append(f"{shown}:{lineno}: {line}")
                if len(results) >= SEARCH_MAX_RESULTS:
                    break
        if len(results) >= SEARCH_MAX_RESULTS:
            break

    result = {"matches": results}
    if not results:
        result["note"] = "No matches found."
    if len(results) >= SEARCH_MAX_RESULTS:
        result["truncated"] = True
        result["note"] = (f"Stopped at {SEARCH_MAX_RESULTS} matches. Narrow the pattern or search a subfolder.")
    if skipped:
        result["skipped_large_files"] = skipped
    return _dumps(result)


SEARCH_MAX_RESULTS = 200
SEARCH_MAX_FILE_BYTES = 1_000_000
SEARCH_MAX_LINE_CHARS = 300


def _walk_files(root: Path):
    for dirpath, dirnames, filenames in os.walk(root):
        dirnames[:] = sorted(d for d in dirnames if not _ignored_dir(d))
        for fname in sorted(filenames):
            yield Path(dirpath) / fname


def _shown_path(p: Path) -> str:
    try:
        return p.relative_to(paths.workspace().resolve()).as_posix()
    except ValueError:
        return str(p)


# --- Tool schemas + dispatch table -------------------------------------------

FILE_TOOLS = [
    {
        "type": "function",
        "name": "read_file",
        "description": "Read a file's contents with line numbers. Returns at most 2000 lines per call; a note says where to continue with offset. Use offset/limit to read just the part you need. Also opens images (PNG, JPEG, GIF, WebP, BMP, TIFF) so you can look at them.",
        "parameters": {
            "type": "object",
            "properties": {
                "path": {"type": "string", "description": "Path to the file, relative to the project root."},
                "offset": {"type": "integer", "description": "1-indexed line number to start reading from. Omit to start at line 1."},
                "limit": {"type": "integer", "description": "Max number of lines to return (at most 2000). Omit to read up to 2000 lines."},
            },
            "required": ["path"],
        },
    },
    {
        "type": "function",
        "name": "write_file",
        "description": "Create a new file or completely overwrite an existing one with the given content. Use edit_file instead if you only want to change part of an existing file.",
        "parameters": {
            "type": "object",
            "properties": {
                "path": {"type": "string", "description": "Path to the file, relative to the project root."},
                "content": {"type": "string", "description": "The full content to write to the file."},
            },
            "required": ["path", "content"],
        },
    },
    {
        "type": "function",
        "name": "edit_file",
        "description": (
            "Replace an exact snippet of text in a file with new text. old_str must "
            "be unique within the file — include enough surrounding context (a few "
            "lines) to disambiguate if the snippet could appear more than once. "
            "Prefer this over write_file for editing existing files."
        ),
        "parameters": {
            "type": "object",
            "properties": {
                "path": {"type": "string", "description": "Path to the file, relative to the project root."},
                "old_str": {"type": "string", "description": "The exact text to find and replace. Must match the file's current content."},
                "new_str": {"type": "string", "description": "The text to replace old_str with."},
            },
            "required": ["path", "old_str", "new_str"],
        },
    },
    {
        "type": "function",
        "name": "list_directory",
        "description": "List files and folders under a directory, up to a depth limit, with a line count for each text file. Use this instead of bash ls/dir/find for exploring the project structure.",
        "parameters": {
            "type": "object",
            "properties": {
                "path": {"type": "string", "description": "Directory to list. Defaults to the project root."},
                "max_depth": {"type": "integer", "description": "How many levels deep to descend. Defaults to 2."},
            },
            "required": [],
        },
    },
    {
        "type": "function",
        "name": "search_files",
        "description": "Search for a regex pattern across all text files under a directory (like grep -r). Returns matching file:line:content entries.",
        "parameters": {
            "type": "object",
            "properties": {
                "pattern": {"type": "string", "description": "Regex pattern to search for."},
                "path": {"type": "string", "description": "Directory to search under. Defaults to the project root."},
            },
            "required": ["pattern"],
        },
    },
]

FILE_TOOL_HANDLERS = {
    "read_file": lambda args: read_file(args["path"], args.get("offset"), args.get("limit")),
    "write_file": lambda args: write_file(args["path"], args["content"]),
    "edit_file": lambda args: edit_file(args["path"], args["old_str"], args["new_str"]),
    "list_directory": lambda args: list_directory(args.get("path", "."), args.get("max_depth", 2)),
    "search_files": lambda args: search_files(args["pattern"], args.get("path", ".")),
}