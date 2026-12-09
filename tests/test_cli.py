import os
import socket
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from threading import Thread
from unittest import mock

from websockets.sync.server import serve

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import foxharness
from foxharness import cli, paths, transport


def free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


class TuiBinary(unittest.TestCase):
    def test_the_name_follows_the_platform(self):
        self.assertEqual(cli.tui_name("win32"), "fox-tui.exe")
        self.assertEqual(cli.tui_name("darwin"), "fox-tui")
        self.assertEqual(cli.tui_name("linux"), "fox-tui")

    def test_it_ships_inside_the_package(self):
        self.assertEqual(cli.tui_path().parent, Path(cli.__file__).resolve().parent / "bin")

    def test_a_missing_binary_says_how_to_build_it(self):
        with mock.patch.object(cli, "BIN", Path(tempfile.gettempdir()) / "no-fox-here"):
            with self.assertRaises(SystemExit) as stopped:
                cli.main([])
        self.assertIn("go build", str(stopped.exception))


class Version(unittest.TestCase):
    def test_version_needs_no_app_and_no_hub(self):
        with mock.patch.object(cli, "BIN", Path(tempfile.gettempdir()) / "no-fox-here"), \
                mock.patch.object(cli, "start_hub") as start, mock.patch("builtins.print") as printed:
            self.assertEqual(cli.main(["--version"]), 0)
        printed.assert_called_once_with(f"fox {foxharness.__version__}")
        start.assert_not_called()


@unittest.skipIf(sys.platform == "win32", "Windows has no execute bit")
class ExecuteBit(unittest.TestCase):
    def test_a_binary_without_the_execute_bit_gets_it(self):
        with tempfile.TemporaryDirectory() as folder:
            binary = Path(folder) / "fox-tui"
            binary.write_text("", encoding="utf-8")
            binary.chmod(0o644)
            transport.ensure_executable(binary)
            self.assertTrue(os.access(binary, os.X_OK))


class HubRunning(unittest.TestCase):
    def test_a_closed_port_has_no_hub(self):
        self.assertFalse(cli.hub_running(free_port()))

    def test_a_websocket_server_counts_as_a_hub(self):
        with serve(lambda ws: None, "127.0.0.1", 0) as server:
            Thread(target=server.serve_forever, daemon=True).start()
            self.assertTrue(cli.hub_running(server.socket.getsockname()[1]))
            server.shutdown()

    def test_something_else_on_the_port_is_not_a_hub(self):
        with socket.socket() as s:
            s.bind(("127.0.0.1", 0))
            s.listen()
            self.assertFalse(cli.hub_running(s.getsockname()[1]))


class Launch(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.bin = Path(tmp.name)
        (self.bin / cli.tui_name()).write_text("", encoding="utf-8")
        self.hub = mock.Mock()
        for patcher in (mock.patch.object(cli, "BIN", self.bin),
                        mock.patch.object(cli, "start_hub", return_value=self.hub),
                        mock.patch.object(cli, "stop_hub"),
                        mock.patch.object(cli.subprocess, "run", return_value=mock.Mock(returncode=0))):
            patcher.start()
            self.addCleanup(patcher.stop)

    def test_without_a_hub_one_is_started_and_left_to_stop_by_itself(self):
        with mock.patch.object(cli, "hub_running", return_value=False):
            self.assertEqual(cli.main(["--model", "x", "fix the tests"]), 0)
        cli.start_hub.assert_called_once()
        cli.subprocess.run.assert_called_once_with([str(cli.tui_path()), "--model", "x", "fix the tests"])
        cli.stop_hub.assert_not_called()

    def test_a_running_hub_is_used_and_left_alone(self):
        with mock.patch.object(cli, "hub_running", return_value=True):
            cli.main([])
        cli.start_hub.assert_not_called()
        cli.stop_hub.assert_not_called()

    def test_naming_a_server_starts_no_local_hub(self):
        with mock.patch.object(cli, "hub_running", return_value=False):
            cli.main(["--server", "ws://elsewhere:9000"])
            cli.main(["--server=ws://elsewhere:9000"])
        cli.start_hub.assert_not_called()

    def test_the_app_exit_code_is_passed_on(self):
        cli.subprocess.run.return_value = mock.Mock(returncode=3)
        with mock.patch.object(cli, "hub_running", return_value=True):
            self.assertEqual(cli.main([]), 3)


class RealHub(unittest.TestCase):
    def test_a_hub_starts_from_another_folder_and_stops(self):
        with tempfile.TemporaryDirectory() as home, tempfile.TemporaryDirectory() as project:
            port = free_port()
            with mock.patch.dict(os.environ, {"FOX_HOME": home}), mock.patch.object(paths, "FOX_HOME", Path(home)):
                hub = cli.start_hub(port, cwd=Path(project))
                try:
                    self.assertTrue(cli.hub_running(port))
                finally:
                    cli.stop_hub(hub)
            self.assertIsNotNone(hub.returncode)
            self.assertFalse(cli.hub_running(port))
            self.assertTrue((Path(home) / "fox.db").exists())
            self.assertTrue((Path(home) / "logs" / "hub.log").exists())

    def test_a_hub_no_one_uses_stops_by_itself(self):
        with tempfile.TemporaryDirectory() as home, tempfile.TemporaryDirectory() as project:
            port = free_port()
            with mock.patch.dict(os.environ, {"FOX_HOME": home}), mock.patch.object(paths, "FOX_HOME", Path(home)):
                hub = cli.start_hub(port, cwd=Path(project), idle_exit=1)
                try:
                    self.assertEqual(hub.wait(15), 0)
                finally:
                    if hub.poll() is None:
                        cli.stop_hub(hub)
            self.assertFalse(cli.hub_running(port))


if __name__ == "__main__":
    unittest.main()
