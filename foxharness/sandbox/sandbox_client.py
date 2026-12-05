"""
Python-side client for sandboxd (foxharness/sandbox/sandboxd/main.go) — the Go
binary that actually executes shell commands, with real OS-level
containment via a Windows Job Object (hard memory ceiling, guaranteed
process-tree kill on timeout).

Protocol: one JSON request per line into sandboxd's stdin, one JSON response
per line back on stdout. sandboxd is long-lived — we keep one instance
running for the whole session instead of spawning a process per command,
restarting it transparently if it dies.
"""

import atexit
import json
import queue
import subprocess
import sys
import threading
import uuid
from dataclasses import dataclass
from pathlib import Path

from foxharness import git_context
from foxharness import paths
from foxharness import transport

MAX_OUTPUT_CHARS = 30_000  # context-budget cap, not a sandboxing concern — sandboxd itself doesn't truncate
OUTPUT_HEAD_CHARS = 5_000
COMMAND_TIMEOUT_SECONDS = 120
MAX_BACKGROUND_PROCESSES = 8

@dataclass(frozen=True)
class Shell:
    name: str
    syntax: str
    rules: str
    closes: str
    find: str
    install: str


WINDOWS_SHELL = Shell(
    name="Windows cmd.exe",
    syntax="cmd syntax (dir, type, findstr), not bash",
    rules="""- run_bash_command runs each command in Windows cmd.exe (as `cmd /C <command>`). It is not bash and not PowerShell.
- Use cmd syntax: `dir`, `type file.txt`, `cd`, `where`, `set`, `findstr`, `%USERPROFILE%`, `&&` to chain commands.
- Don't use `ls`, `pwd`, `cat`, `grep`, `rm`, `touch` or `$HOME`: cmd doesn't have them. Use list_directory and search_files for files and code.
- For PowerShell, run `powershell -NoProfile -Command "..."`.""",
    closes="""`start`, `explorer`, browsers, and servers left
  running in the background. Exit code 0 from `start` does not mean anything opened.""",
    find="`where <name>`",
    install="`winget install --id <id> -e`, `py -m pip install <package>`",
)

POSIX_RULES = """- run_bash_command runs each command in /bin/sh (as `/bin/sh -c <command>`). It is POSIX sh, not bash: for
  bash-only syntax (`[[ ]]`, arrays, `source`) run `bash -c '...'`.
- Use POSIX syntax: `ls`, `cat file.txt`, `cd`, `command -v`, `grep`, `$HOME`, `&&` to chain commands. Prefer
  list_directory and search_files for files and code."""

POSIX_CLOSES = """browsers, servers, and anything else left running
  in the background with `&`."""

MAC_SHELL = Shell(
    name="/bin/sh",
    syntax="POSIX sh syntax (ls, cat, grep), not bash",
    rules=POSIX_RULES,
    closes=POSIX_CLOSES,
    find="`command -v <name>`",
    install="`brew install <name>`, `python3 -m pip install <package>`",
)

LINUX_SHELL = Shell(
    name="/bin/sh",
    syntax="POSIX sh syntax (ls, cat, grep), not bash",
    rules=POSIX_RULES,
    closes=POSIX_CLOSES,
    find="`command -v <name>`",
    install="`python3 -m pip install <package>` (in a virtual environment if pip refuses); system packages "
            "(`apt`, `dnf`, `pacman`) need `sudo`, which a command can't answer, so give the user the exact "
            "command to run themselves",
)


def shell_for(platform: str) -> Shell:
    if platform == "win32":
        return WINDOWS_SHELL
    if platform == "darwin":
        return MAC_SHELL
    return LINUX_SHELL


def shell_note(shell: Shell) -> str:
    return f"""Shell:
{shell.rules}
- Every command starts in the workspace folder. A `cd` does not carry over to the next command.
- Commands can't read input: anything that prompts (a password, an installer's yes/no question) fails instead of
  waiting. Pass a flag like `-y` where the program offers one.
- Everything a command starts is closed when the command ends: {shell.closes} Use browser_open for web pages.
  Fox can't open or control desktop apps for the user yet.
- A command is stopped after {COMMAND_TIMEOUT_SECONDS} seconds, and output past {MAX_OUTPUT_CHARS} characters is cut from the middle (the start and end are kept).
- Anything that may take longer (a download, an install, an ffmpeg encode, a build) or must keep running (a dev
  server, a watcher, a recorder) goes through start_process. Check on it with read_process until it exits, and end
  it with stop_process. Background processes are shared by this whole session,
  at most {MAX_BACKGROUND_PROCESSES} run at once, and all of them are stopped when the session ends.
- To install a program: {shell.install}. Check with {shell.find} first.
"""


SHELL = shell_for(sys.platform)
SHELL_NOTE = shell_note(SHELL)

# Comfortably above sandboxd's own 30s per-command timeout (main.go's
# DefaultTimeout) — this should only fire if sandboxd itself is hung.
CLIENT_READ_TIMEOUT = COMMAND_TIMEOUT_SECONDS + 15

def sandboxd_name(platform: str) -> str:
    return "sandboxd.exe" if platform == "win32" else "sandboxd"


_SANDBOXD_PATH = Path(__file__).parent / "sandboxd" / sandboxd_name(sys.platform)

OUTPUT_ENCODING_ENV = {"PYTHONIOENCODING": "utf-8"}


def command_env() -> dict:
    env = git_context.quiet_env()
    for name, value in OUTPUT_ENCODING_ENV.items():
        env.setdefault(name, value)
    return env


def _start() -> subprocess.Popen:
    if not _SANDBOXD_PATH.exists():
        raise RuntimeError(
            f"sandboxd binary not found at {_SANDBOXD_PATH}. Build it first: "
            f"cd foxharness/sandbox/sandboxd && go build -o {_SANDBOXD_PATH.name} ."
        )
    transport.ensure_executable(_SANDBOXD_PATH)
    proc = subprocess.Popen(
        [str(_SANDBOXD_PATH)],
        # Starting directory for every command, not a boundary — a command is
        # free to cd out of it. Read per call, since sandboxd is started lazily
        # and the workspace is chosen at startup.
        cwd=paths.workspace(),
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        text=True,
        encoding="utf-8",
        bufsize=1,  # line-buffered, matches the line-per-message protocol
        env=command_env(),
        **transport.hidden(),
    )
    return proc


def _stop(proc: subprocess.Popen) -> None:
    """Closing stdin asks sandboxd to exit cleanly (its EOF signal); wait()
    gives it a few seconds, kill() is the guaranteed backstop if it's stuck."""
    try:
        proc.stdin.close()
    except Exception:
        pass
    try:
        proc.wait(timeout=5)
        return
    except subprocess.TimeoutExpired:
        pass
    except Exception:
        return
    try:
        proc.kill()
        proc.wait(timeout=5)
    except Exception:
        pass


class _Daemon:
    def __init__(self, proc: subprocess.Popen):
        self.proc = proc
        self.pending: dict[str, queue.Queue] = {}
        self.lock = threading.Lock()
        self.write_lock = threading.Lock()
        self.dead: str | None = None
        threading.Thread(target=self._read, daemon=True, name="sandboxd-reader").start()

    def alive(self) -> bool:
        return self.dead is None and self.proc.poll() is None

    def _read(self) -> None:
        try:
            for line in self.proc.stdout:
                try:
                    resp = json.loads(line)
                except json.JSONDecodeError:
                    self._fail(f"sandboxd sent a malformed response: {line!r}")
                    self.proc.kill()
                    return
                with self.lock:
                    waiter = self.pending.pop(resp.pop("id", ""), None)
                if waiter is not None:
                    waiter.put(resp)
        except (OSError, ValueError):
            pass
        self._fail("sandboxd process died unexpectedly")

    def _fail(self, reason: str) -> None:
        with self.lock:
            self.dead = self.dead or reason
            waiters, self.pending = self.pending, {}
        for waiter in waiters.values():
            waiter.put({"exit_code": -1, "output": reason})

    def call(self, request: dict, timeout: float) -> dict:
        request_id = uuid.uuid4().hex
        waiter: queue.Queue = queue.Queue(maxsize=1)
        with self.lock:
            if self.dead is not None:
                return {"exit_code": -1, "output": self.dead}
            self.pending[request_id] = waiter
        try:
            with self.write_lock:
                self.proc.stdin.write(json.dumps({**request, "id": request_id}) + "\n")
                self.proc.stdin.flush()
        except (BrokenPipeError, OSError, ValueError) as e:
            with self.lock:
                self.pending.pop(request_id, None)
            return {"exit_code": -1, "output": f"sandboxd pipe error: {e}"}
        try:
            return waiter.get(timeout=timeout)
        except queue.Empty:
            with self.lock:
                self.pending.pop(request_id, None)
            self._fail(f"sandboxd did not answer a command within {timeout}s and was restarted")
            self.proc.kill()
            return {"exit_code": -1, "output": f"sandboxd did not respond within {timeout}s "
                                               "— killed the hung process; it will restart on the next command."}


_daemon: _Daemon | None = None
_daemon_lock = threading.Lock()


def _cleanup_at_exit() -> None:
    if _daemon is not None:
        _stop(_daemon.proc)


atexit.register(_cleanup_at_exit)


def _get_daemon() -> _Daemon:
    global _daemon
    with _daemon_lock:
        if _daemon is None or not _daemon.alive():
            _daemon = _Daemon(_start())
        return _daemon


def _ask(request: dict) -> dict:
    try:
        daemon = _get_daemon()
    except RuntimeError as e:
        return {"exit_code": -1, "output": str(e)}
    return daemon.call(request, CLIENT_READ_TIMEOUT)


def _clip(output: str) -> str:
    if len(output) <= MAX_OUTPUT_CHARS:
        return output
    head = output[:OUTPUT_HEAD_CHARS]
    tail = output[-(MAX_OUTPUT_CHARS - OUTPUT_HEAD_CHARS):]
    cut = len(output) - len(head) - len(tail)
    return f"{head}\n[... {cut} chars cut from the middle, {len(output)} total ...]\n{tail}"


def run_bash_command(command: str) -> str:
    resp = _ask({"command": command})
    resp["output"] = _clip(resp.get("output", ""))
    return json.dumps(resp, ensure_ascii=False)


def _keep_tail(resp: dict) -> str:
    output = resp.get("output", "")
    if len(output) > MAX_OUTPUT_CHARS:
        resp["output"] = f"[... {len(output) - MAX_OUTPUT_CHARS} earlier chars cut]\n" + output[-MAX_OUTPUT_CHARS:]
    return json.dumps(resp, ensure_ascii=False)


def start(command: str) -> dict:
    return _ask({"op": "start", "command": command})


def read(process: str = "") -> dict:
    return _ask({"op": "read", "process": process})


def stop(process: str) -> dict:
    return _ask({"op": "stop", "process": process})


def start_process(command: str) -> str:
    return _keep_tail(start(command))


def read_process(process: str = "") -> str:
    return _keep_tail(read(process))


def stop_process(process: str) -> str:
    return _keep_tail(stop(process))
