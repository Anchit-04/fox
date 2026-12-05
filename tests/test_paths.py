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


class FallbackWorkspace(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name).resolve()
        self.project = self.root / "shop"
        self.project.mkdir()
        patcher = mock.patch.object(paths, "FOX_HOME", self.root / "fox-home")
        patcher.start()
        self.addCleanup(patcher.stop)

    def test_a_project_folder_is_used_as_it_is(self):
        self.assertEqual(paths.fallback_workspace(self.project, []), (self.project, None))

    def test_home_falls_back_to_the_last_project_and_says_so(self):
        chosen, notice = paths.fallback_workspace(Path.home(), [str(self.project)])
        self.assertEqual(chosen, self.project)
        self.assertIn("too broad", notice)
        self.assertIn("shop", notice)

    def test_recent_projects_that_are_gone_or_unsafe_are_skipped(self):
        recent = [str(self.root / "deleted"), str(Path.home()), str(self.project)]
        self.assertEqual(paths.fallback_workspace(Path.home(), recent)[0], self.project)

    def test_with_no_projects_a_scratch_folder_is_made(self):
        chosen, notice = paths.fallback_workspace(Path(Path.home().anchor), [])
        self.assertEqual(chosen, (self.root / "fox-home" / "scratch").resolve())
        self.assertTrue(chosen.is_dir())
        self.assertIn("scratch folder", notice)

    def test_asking_for_home_explicitly_still_works(self):
        self.assertEqual(paths.fallback_workspace(Path.home(), [str(self.project)], allow_unsafe=True),
                         (Path.home().resolve(), None))

    def test_a_missing_folder_is_an_error_not_a_fallback(self):
        with self.assertRaises(paths.WorkspaceError):
            paths.fallback_workspace(self.root / "typo", [str(self.project)])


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
