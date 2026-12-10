import atexit
import threading

from foxharness import paths
from foxharness.mcp import config
from foxharness.mcp.hub import PREFIX, McpHub

_hub: McpHub | None = None
_lock = threading.Lock()


def hub() -> McpHub:
    global _hub
    with _lock:
        if _hub is None:
            _hub = McpHub(config.load(), cwd=paths.workspace())
            atexit.register(_hub.close)
        return _hub


def start() -> None:
    hub().start()


def tools(mode: str) -> list[dict]:
    return hub().tools(mode)


def owns(name: str) -> bool:
    return name.startswith(PREFIX) and hub().owns(name)


def policy(name: str):
    return hub().policy(name) if name.startswith(PREFIX) else None


def call(name: str, args: dict):
    return hub().call(name, args)


def wake() -> list[str]:
    return hub().wake()


def watch(watcher):
    return hub().watch(watcher)


def snapshot() -> list[dict]:
    return hub().snapshot()


def prompt_note() -> str:
    return hub().prompt_note()


def close() -> None:
    global _hub
    with _lock:
        current, _hub = _hub, None
    if current is not None:
        current.close()
