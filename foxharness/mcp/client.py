import threading
from dataclasses import dataclass
from pathlib import Path

from foxharness import __version__
from foxharness.mcp.config import STDIO, ServerConfig, log_dir
from foxharness.mcp.connection import (METHOD_NOT_FOUND, Connection, HttpConnection, McpError, NeedsSignIn,
                                       RemoteError, ServerLog, StdioConnection)
from foxharness.mcp.tokens import Credentials

PROTOCOL_VERSION = "2025-06-18"
KNOWN_VERSIONS = frozenset({"2024-11-05", "2025-03-26", "2025-06-18", "2025-11-25"})
CONNECT_TIMEOUT = 60.0
LIST_TIMEOUT = 30.0
MAX_PAGES = 50
STARTING = "starting"
READY = "ready"
FAILED = "failed"
NEEDS_SIGN_IN = "needs sign-in"
CLOSED = "closed"


@dataclass(frozen=True)
class RemoteTool:
    name: str
    description: str
    schema: dict
    read_only: bool


def remote_tool(item) -> RemoteTool | None:
    if not isinstance(item, dict) or not isinstance(item.get("name"), str) or not item["name"]:
        return None
    annotations = item.get("annotations") if isinstance(item.get("annotations"), dict) else {}
    schema = item.get("inputSchema") if isinstance(item.get("inputSchema"), dict) else {}
    description = item.get("description") or item.get("title") or annotations.get("title") or ""
    return RemoteTool(name=item["name"], description=str(description), schema=schema,
                      read_only=annotations.get("readOnlyHint") is True)


class McpClient:
    def __init__(self, config: ServerConfig, cwd: Path | None = None, on_change=None, on_status=None):
        self.config = config
        self.cwd = cwd
        self.on_change = on_change
        self.on_status = on_status
        self.status = STARTING
        self.error: str | None = None
        self.tools: list[RemoteTool] = []
        self.server_info: dict = {}
        self.instructions = ""
        self.ready = threading.Event()
        self._connection: Connection | None = None
        self._log: ServerLog | None = None
        self._lock = threading.Lock()
        self._credentials = Credentials(config.url) if config.url else None
        self._token_at_failure: str | None = None

    @property
    def name(self) -> str:
        return self.config.name

    def connect(self) -> None:
        with self._lock:
            try:
                self._open()
            except NeedsSignIn as e:
                self._needs_sign_in(e)
            except (McpError, OSError) as e:
                self._fail(str(e))
            finally:
                self.ready.set()
        self._report()

    def call_tool(self, name: str, arguments: dict) -> dict:
        try:
            return self._live().request("tools/call", {"name": name, "arguments": arguments}, self.config.timeout)
        except NeedsSignIn as e:
            with self._lock:
                self._needs_sign_in(e)
            self._report()
            raise

    def wake(self) -> bool:
        with self._lock:
            if self.status != NEEDS_SIGN_IN or self._credentials is None:
                return False
            token = self._credentials.current()
            if token is None or token == self._token_at_failure:
                return False
            self.status = STARTING
            self.ready.clear()
        threading.Thread(target=self.connect, daemon=True, name=f"mcp-wake-{self.name}").start()
        return True

    def close(self) -> None:
        with self._lock:
            self.status = CLOSED
            self._drop()
            if self._log is not None:
                self._log.close()
                self._log = None
        self.ready.set()

    def _open(self) -> None:
        if self.status == CLOSED:
            raise McpError("this server was closed")
        if self._log is None:
            self._log = ServerLog(log_dir() / f"{self.name}.log")
        if self.config.transport == STDIO:
            self._connection = StdioConnection(self.config, self.cwd, self._handle_request,
                                               self._handle_notification, self._log)
        else:
            if self._credentials is not None:
                self._credentials.log = self._log
            self._connection = HttpConnection(self.config, self._handle_request, self._handle_notification,
                                              self._log, credentials=self._credentials)
        result = self._connection.request("initialize", {
            "protocolVersion": PROTOCOL_VERSION,
            "capabilities": {"roots": {"listChanged": False}},
            "clientInfo": {"name": "fox", "version": __version__},
        }, CONNECT_TIMEOUT)
        version = result.get("protocolVersion")
        if version not in KNOWN_VERSIONS:
            self._log.note(f"the server speaks protocol {version!r}; Fox continues with it")
        self._connection.protocol_version = version if isinstance(version, str) else PROTOCOL_VERSION
        self.server_info = result.get("serverInfo") if isinstance(result.get("serverInfo"), dict) else {}
        self.instructions = result.get("instructions") if isinstance(result.get("instructions"), str) else ""
        self._connection.notify("notifications/initialized")
        self.tools = self._list_tools(self._connection)
        self.status = READY
        self.error = None
        self._log.note(f"ready: {len(self.tools)} tools")

    def _list_tools(self, connection: Connection) -> list[RemoteTool]:
        tools: list[RemoteTool] = []
        cursor = None
        for _ in range(MAX_PAGES):
            try:
                result = connection.request("tools/list", {"cursor": cursor} if cursor else {}, LIST_TIMEOUT)
            except RemoteError as e:
                if e.code == METHOD_NOT_FOUND:
                    return tools
                raise
            tools += [t for t in map(remote_tool, result.get("tools") or []) if t is not None]
            cursor = result.get("nextCursor")
            if not cursor:
                break
        return tools

    def _live(self) -> Connection:
        with self._lock:
            if self.status == CLOSED:
                raise McpError("this server was closed")
            if self._connection is None or self._connection.closed:
                if self._connection is not None:
                    self._log.note(f"reconnecting: {self._connection.closed_reason}")
                self._drop()
                try:
                    self._open()
                except NeedsSignIn as e:
                    self._needs_sign_in(e)
                    raise
                except McpError as e:
                    self._fail(str(e))
                    raise
            return self._connection

    def _report(self) -> None:
        if self.on_status is not None:
            self.on_status(self)

    def _needs_sign_in(self, error: NeedsSignIn) -> None:
        self._fail(str(error))
        if self.status != CLOSED:
            self.status = NEEDS_SIGN_IN
        self._token_at_failure = self._credentials.current() if self._credentials is not None else None

    def _fail(self, error: str) -> None:
        if self.status != CLOSED:
            self.status = FAILED
        self.error = error
        if self._log is not None:
            self._log.note(f"failed: {error}")
        self._drop()

    def _drop(self) -> None:
        if self._connection is not None:
            self._connection.close()
            self._connection = None

    def _handle_request(self, method: str, params: dict) -> dict:
        if method == "ping":
            return {}
        if method == "roots/list":
            return {"roots": [{"uri": self.cwd.resolve().as_uri(), "name": self.cwd.name}] if self.cwd else []}
        raise RemoteError(METHOD_NOT_FOUND, f"Fox doesn't support {method}")

    def _handle_notification(self, method: str, params: dict) -> None:
        if method == "notifications/tools/list_changed":
            threading.Thread(target=self._refresh, daemon=True, name=f"mcp-refresh-{self.name}").start()
        elif method == "notifications/message" and self._log is not None:
            self._log.note(f"{params.get('level', 'info')}: {params.get('data')}")

    def _refresh(self) -> None:
        connection = self._connection
        if connection is None or connection.closed:
            return
        try:
            self.tools = self._list_tools(connection)
        except McpError as e:
            if self._log is not None:
                self._log.note(f"couldn't refresh the tool list: {e}")
            return
        if self.on_change is not None:
            self.on_change(self)
