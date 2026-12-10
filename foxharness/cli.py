import os
import subprocess
import sys
import time
from pathlib import Path

from websockets.exceptions import WebSocketException
from websockets.sync.client import connect

from foxharness import __version__, paths, transport

HOST = "127.0.0.1"
PORT = 8765
READY_SECONDS = 30
STOP_SECONDS = 5
IDLE_EXIT_SECONDS = 30
BIN = Path(__file__).resolve().parent / "bin"


def tui_name(platform: str = sys.platform) -> str:
    return "fox-tui.exe" if platform == "win32" else "fox-tui"


def tui_path(platform: str = sys.platform) -> Path:
    return BIN / tui_name(platform)


def hub_running(port: int = PORT) -> bool:
    try:
        with connect(f"ws://{HOST}:{port}", open_timeout=5):
            return True
    except (OSError, TimeoutError, WebSocketException):
        return False


def start_hub(port: int = PORT, cwd: Path | None = None, idle_exit: float = IDLE_EXIT_SECONDS) -> subprocess.Popen:
    log_path = paths.FOX_HOME / "logs" / "hub.log"
    log_path.parent.mkdir(parents=True, exist_ok=True)
    with open(log_path, "ab") as log:
        hub = subprocess.Popen([sys.executable, "-u", "-m", "foxharness.server", "--port", str(port),
                                "--idle-exit", str(idle_exit)],
                               stdin=subprocess.DEVNULL, stdout=log, stderr=log, cwd=cwd,
                               env=transport.module_env(dict(os.environ)), **transport.hidden())
    deadline = time.monotonic() + READY_SECONDS
    while not hub_running(port):
        if hub.poll() is not None:
            raise SystemExit(f"fox: the hub stopped with code {hub.returncode}, see {log_path}")
        if time.monotonic() > deadline:
            stop_hub(hub)
            raise SystemExit(f"fox: the hub didn't start within {READY_SECONDS}s, see {log_path}")
        time.sleep(0.1)
    return hub


def stop_hub(hub: subprocess.Popen) -> None:
    hub.terminate()
    try:
        hub.wait(STOP_SECONDS)
    except subprocess.TimeoutExpired:
        hub.kill()
        hub.wait()


def names_server(args: list[str]) -> bool:
    return any(arg == "--server" or arg.startswith("--server=") for arg in args)


def main(argv: list[str] | None = None) -> int:
    args = sys.argv[1:] if argv is None else argv
    if args == ["--version"]:
        print(f"fox {__version__}")
        return 0
    if args[:1] == ["mcp"]:
        from foxharness.mcp import cli as mcp_cli
        return mcp_cli.main(args[1:])
    tui = tui_path()
    if not tui.exists():
        raise SystemExit(f"fox: the terminal app is missing at {tui}. Build it first: "
                         f"cd tui && go build -o ../foxharness/bin/{tui.name} ./cmd/fox")
    transport.ensure_executable(tui)
    if not names_server(args) and not hub_running():
        start_hub()
    try:
        return subprocess.run([str(tui), *args]).returncode
    except KeyboardInterrupt:
        return 130
