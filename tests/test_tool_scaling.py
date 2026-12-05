import json
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from foxharness import paths
from foxharness.tools import file_tools
from foxharness.tools.file_tools import list_directory, search_files


class Workspace(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.TemporaryDirectory()
        self.addCleanup(self.dir.cleanup)
        self.root = Path(self.dir.name)
        before = paths.workspace()
        paths.set_workspace(self.dir.name, allow_unsafe=True)
        self.addCleanup(paths.set_workspace, before, allow_unsafe=True)

    def put(self, name: str, data: bytes = b"x\n") -> Path:
        p = self.root / name
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_bytes(data)
        return p


class ListDirectoryIsCapped(Workspace):
    def test_a_huge_folder_keeps_the_shallow_entries_and_says_so(self):
        self.put("README.md")
        for i in range(30):
            self.put(f"pkg/m{i:02}.py")
        with mock.patch.object(file_tools, "LIST_MAX_ENTRIES", 10):
            result = json.loads(list_directory(".", max_depth=3))
        self.assertEqual(len(result["entries"]), 10)
        self.assertIn("README.md", result["entries"])
        self.assertIn("pkg/", [e.replace("\\", "/") for e in result["entries"]])
        self.assertEqual(result["count"], 32)
        self.assertIn("subfolder", result["note"])

    def test_a_small_folder_has_no_note(self):
        self.put("a.py")
        result = json.loads(list_directory("."))
        self.assertEqual(result["entries"], ["a.py"])
        self.assertNotIn("note", result)

    def test_line_counts_only_cover_listed_files(self):
        for i in range(30):
            self.put(f"m{i:02}.py", b"a\nb\n")
        with mock.patch.object(file_tools, "LIST_MAX_ENTRIES", 5):
            result = json.loads(list_directory("."))
        self.assertEqual(set(result["lines"]), set(result["entries"]))

    def test_tool_and_package_caches_are_skipped(self):
        self.put("src/a.py")
        for noise in (".tox/x.py", ".mypy_cache/x.json", "shop.egg-info/PKG-INFO", ".pytest_cache/v"):
            self.put(noise)
        entries = [e.replace("\\", "/") for e in json.loads(list_directory(".", max_depth=3))["entries"]]
        self.assertEqual(entries, ["src/", "src/a.py"])


class SearchFilesScales(Workspace):
    def test_paths_are_relative_to_the_workspace(self):
        self.put("shop/cart.py", b"def total():\n    pass\n")
        [match] = json.loads(search_files("def total"))["matches"]
        self.assertEqual(match, "shop/cart.py:1: def total():")

    def test_large_files_are_skipped_and_counted(self):
        self.put("small.py", b"needle\n")
        self.put("big.min.js", b"needle " * 300_000)
        result = json.loads(search_files("needle"))
        self.assertEqual(result["matches"], ["small.py:1: needle"])
        self.assertEqual(result["skipped_large_files"], 1)

    def test_long_matching_lines_are_cut(self):
        self.put("wide.txt", b"needle" + b"x" * 5_000 + b"\n")
        [match] = json.loads(search_files("needle"))["matches"]
        self.assertLess(len(match), file_tools.SEARCH_MAX_LINE_CHARS + 50)

    def test_hitting_the_limit_says_how_to_narrow(self):
        self.put("many.txt", b"hit\n" * 500)
        result = json.loads(search_files("hit"))
        self.assertEqual(len(result["matches"]), file_tools.SEARCH_MAX_RESULTS)
        self.assertTrue(result["truncated"])
        self.assertIn("Narrow", result["note"])

    def test_line_numbers_match_read_file_with_form_feeds_and_crlf(self):
        self.put("f.py", b"a\r\n\x0cb\r\nneedle\r\n")
        [match] = json.loads(search_files("needle"))["matches"]
        self.assertEqual(match, "f.py:3: needle")

    def test_a_single_file_can_be_searched(self):
        self.put("a.py", b"one\nneedle\n")
        self.put("b.py", b"needle\n")
        self.assertEqual(json.loads(search_files("needle", "a.py"))["matches"], ["a.py:2: needle"])

    def test_a_missing_path_is_an_error(self):
        self.assertIn("Path not found", json.loads(search_files("x", "nope"))["error"])

    def test_ignored_folders_are_not_searched(self):
        self.put("src/a.py", b"needle\n")
        self.put(".tox/py313/lib/a.py", b"needle\n")
        self.assertEqual(json.loads(search_files("needle"))["matches"], ["src/a.py:1: needle"])


if __name__ == "__main__":
    unittest.main()
