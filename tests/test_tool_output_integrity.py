import json
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from foxharness import paths
from foxharness.sandbox import sandbox_client
from foxharness.tools import file_tools
from foxharness.tools.file_tools import edit_file, read_file, write_file


class Workspace(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.TemporaryDirectory()
        self.addCleanup(self.dir.cleanup)
        before = paths.workspace()
        paths.set_workspace(self.dir.name, allow_unsafe=True)
        self.addCleanup(paths.set_workspace, before, allow_unsafe=True)

    def put(self, name: str, data: bytes) -> Path:
        p = Path(self.dir.name) / name
        p.write_bytes(data)
        return p


class EditsKeepLineEndings(Workspace):
    def test_exact_edit_keeps_lf(self):
        p = self.put("a.py", b"a\nb\nc\n")
        self.assertIn("exact", edit_file("a.py", "b", "B"))
        self.assertEqual(p.read_bytes(), b"a\nB\nc\n")

    def test_exact_edit_keeps_crlf(self):
        p = self.put("a.py", b"a\r\nb\r\nc\r\n")
        self.assertIn("exact", edit_file("a.py", "a\nb", "a\nB\nb"))
        self.assertEqual(p.read_bytes(), b"a\r\nB\r\nb\r\nc\r\n")

    def test_whitespace_tolerant_edit_keeps_lf_and_crlf(self):
        for newline in (b"\n", b"\r\n"):
            with self.subTest(newline=newline):
                p = self.put("b.py", newline.join([b"def f():", b"    x = 1", b"    return x", b""]))
                result = json.loads(edit_file("b.py", "x = 1\nreturn x", "x = 2\nreturn x"))
                self.assertEqual(result["match_type"], "whitespace_tolerant")
                self.assertEqual(p.read_bytes(), newline.join([b"def f():", b"    x = 2", b"    return x", b""]))

    def test_whitespace_tolerant_edit_leaves_form_feeds_alone(self):
        p = self.put("c.py", b"import os\n\x0c\ndef f():\n    pass\n")
        result = json.loads(edit_file("c.py", "def f():  \n    pass", "def g():\n    pass"))
        self.assertEqual(result["match_type"], "whitespace_tolerant")
        self.assertEqual(p.read_bytes(), b"import os\n\x0c\ndef g():\n    pass\n")

    def test_a_lone_carriage_return_survives(self):
        p = self.put("d.txt", b"progress\r50%\nend\n")
        edit_file("d.txt", "end", "done")
        self.assertEqual(p.read_bytes(), b"progress\r50%\ndone\n")

    def test_edit_of_a_non_utf8_file_is_an_error_not_a_crash(self):
        self.put("e.bin", b"\xff\xfe\x00bad")
        self.assertIn("not UTF-8", json.loads(edit_file("e.bin", "bad", "good"))["error"])


class WritesKeepLineEndings(Workspace):
    def test_overwriting_a_crlf_file_keeps_crlf(self):
        p = self.put("a.txt", b"one\r\ntwo\r\n")
        result = json.loads(write_file("a.txt", "one\nthree\n"))
        self.assertEqual(p.read_bytes(), b"one\r\nthree\r\n")
        self.assertEqual(result["bytes_written"], len(b"one\r\nthree\r\n"))

    def test_a_new_file_is_written_as_given(self):
        write_file("new.txt", "one\ntwo\n")
        self.assertEqual((Path(self.dir.name) / "new.txt").read_bytes(), b"one\ntwo\n")


class ReadFileIsCapped(Workspace):
    def test_a_long_file_stops_at_the_line_cap_with_a_note(self):
        self.put("big.py", "".join(f"line {i}\n" for i in range(5000)).encode())
        result = json.loads(read_file("big.py"))
        self.assertEqual(result["total_lines"], 5000)
        self.assertEqual(result["shown"], f"1-{file_tools.READ_MAX_LINES}")
        self.assertIn(f"offset={file_tools.READ_MAX_LINES + 1}", result["note"])

    def test_an_explicit_limit_cannot_exceed_the_cap(self):
        self.put("big.py", "".join(f"line {i}\n" for i in range(5000)).encode())
        result = json.loads(read_file("big.py", offset=10, limit=100_000))
        self.assertEqual(result["shown"], f"10-{9 + file_tools.READ_MAX_LINES}")

    def test_a_minified_line_is_cut(self):
        self.put("min.js", b"x" * 50_000 + b"\n")
        content = json.loads(read_file("min.js"))["content"]
        self.assertIn(f"{50_000 - file_tools.READ_MAX_LINE_CHARS} more chars", content)
        self.assertLess(len(content), file_tools.READ_MAX_LINE_CHARS + 100)

    def test_total_size_is_capped(self):
        self.put("wide.txt", ("y" * 1500 + "\n").encode() * 1500)
        result = json.loads(read_file("wide.txt"))
        self.assertLessEqual(len(result["content"]), file_tools.READ_MAX_CHARS)
        self.assertIn("Read on with offset=", result["note"])

    def test_a_small_file_has_no_note(self):
        self.put("s.py", b"a\r\nb\r\n")
        result = json.loads(read_file("s.py"))
        self.assertEqual(result["content"], "    1\ta\n    2\tb")
        self.assertNotIn("note", result)

    def test_line_numbers_ignore_form_feeds(self):
        self.put("f.py", b"a\n\x0cb\nc\n")
        self.assertEqual(json.loads(read_file("f.py"))["total_lines"], 3)

    def test_offset_past_the_end_says_so(self):
        self.put("s.py", b"a\nb\n")
        self.assertIn("past the end", json.loads(read_file("s.py", offset=10))["note"])

    def test_a_directory_is_an_error(self):
        (Path(self.dir.name) / "sub").mkdir()
        self.assertIn("is a directory", json.loads(read_file("sub"))["error"])

    def test_non_ascii_is_not_escaped(self):
        self.put("u.py", "naïve — ✓\n".encode())
        raw = read_file("u.py")
        self.assertIn("naïve — ✓", raw)
        self.assertNotIn("\\u", raw)


class ShellOutputKeepsBothEnds(unittest.TestCase):
    def run_with(self, output: str) -> dict:
        with mock.patch.object(sandbox_client, "_ask", return_value={"exit_code": 1, "output": output}):
            return json.loads(sandbox_client.run_bash_command("pytest"))

    def test_short_output_is_untouched(self):
        self.assertEqual(self.run_with("ok\n")["output"], "ok\n")

    def test_long_output_keeps_the_start_and_the_end(self):
        output = "START\n" + "." * 100_000 + "\nFAILED test_x - AssertionError\n"
        clipped = self.run_with(output)["output"]
        self.assertTrue(clipped.startswith("START"))
        self.assertTrue(clipped.endswith("FAILED test_x - AssertionError\n"))
        self.assertIn("chars cut from the middle", clipped)
        self.assertLessEqual(len(clipped), sandbox_client.MAX_OUTPUT_CHARS + 100)

    def test_non_ascii_output_is_not_escaped(self):
        with mock.patch.object(sandbox_client, "_ask", return_value={"exit_code": 0, "output": "✓ passed"}):
            self.assertIn("✓ passed", sandbox_client.run_bash_command("x"))


if __name__ == "__main__":
    unittest.main()
