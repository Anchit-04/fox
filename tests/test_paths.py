import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from foxharness import paths


class ValidateWorkspace(unittest.TestCase):
    def test_a_real_folder_is_returned_resolved_and_the_global_is_untouched(self):
        before = paths.workspace()
        with tempfile.TemporaryDirectory() as folder:
            self.assertEqual(paths.validate_workspace(folder), Path(folder).resolve())
        self.assertEqual(paths.workspace(), before)

    def test_missing_files_home_and_roots_are_refused(self):
        with tempfile.NamedTemporaryFile() as file:
            for bad in (Path(file.name).with_name("does-not-exist"), file.name, Path.home(),
                        Path(Path.home().anchor)):
                with self.subTest(bad=bad), self.assertRaises(paths.WorkspaceError):
                    paths.validate_workspace(bad)

    def test_home_is_allowed_when_asked(self):
        self.assertEqual(paths.validate_workspace(Path.home(), allow_unsafe=True), Path.home().resolve())


class WorkspaceKey(unittest.TestCase):
    def test_spelling_differences_collapse(self):
        same = paths.workspace_key("C:/Users/me/Desktop/shop") == paths.workspace_key(r"c:\users\me\desktop\shop\.")
        self.assertEqual(same, sys.platform == "win32")


class FoxHome(unittest.TestCase):
    def test_defaults_to_a_fox_folder_in_the_home_directory(self):
        with mock.patch.dict(os.environ, {}, clear=False):
            os.environ.pop("FOX_HOME", None)
            self.assertEqual(paths.fox_home(), (Path.home() / ".fox").resolve())

    def test_the_environment_can_move_it(self):
        with tempfile.TemporaryDirectory() as folder, mock.patch.dict(os.environ, {"FOX_HOME": folder}):
            self.assertEqual(paths.fox_home(), Path(folder).resolve())

    def test_it_is_never_inside_the_installed_package(self):
        package = Path(paths.__file__).resolve().parent
        self.assertNotIn(package, [paths.FOX_HOME, *paths.FOX_HOME.parents])


if __name__ == "__main__":
    unittest.main()
