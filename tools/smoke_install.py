import json
import socket
import sys
import time

import foxharness
from foxharness import cli
from foxharness.sandbox import sandbox_client
from websockets.sync.client import connect

FIRST_RUN_MESSAGE = "No model chosen"
WAIT_SECONDS = 60


def check(ok: bool, what: str) -> None:
    print(f"{'ok  ' if ok else 'FAIL'} {what}")
    if not ok:
        raise SystemExit(1)


def free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def first_session(port: int) -> dict:
    with connect(f"ws://127.0.0.1:{port}") as ws:
        ws.send(json.dumps({"type": "start_session", "task": "say hi"}))
        deadline = time.monotonic() + WAIT_SECONDS
        while time.monotonic() < deadline:
            try:
                msg = json.loads(ws.recv(timeout=2))
            except TimeoutError:
                continue
            if msg.get("type") == "session_ended":
                ws.send(json.dumps({"type": "kill_session", "session_id": msg["session_id"]}))
                return msg
    return {}


def main() -> None:
    check("site-packages" in foxharness.__file__, f"foxharness {foxharness.__version__} loads from {foxharness.__file__}")
    check(cli.tui_path().exists(), f"the terminal app ships at {cli.tui_path()}")
    reply = json.loads(sandbox_client.run_bash_command("echo hi from sandboxd"))
    check(reply["exit_code"] == 0 and "hi from sandboxd" in reply["output"], f"sandboxd runs a command: {reply}")
    port = free_port()
    hub = cli.start_hub(port)
    try:
        check(cli.hub_running(port), "the hub starts and answers")
        ended = first_session(port)
        check(FIRST_RUN_MESSAGE in ended.get("final_text", ""), f"a worker starts and asks for a model: {ended}")
    finally:
        cli.stop_hub(hub)
    check(not cli.hub_running(port), "the hub stops")


if __name__ == "__main__":
    main()
    sys.exit(0)
