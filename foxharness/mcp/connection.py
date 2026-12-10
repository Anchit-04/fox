import itertools
import json
import os
import shutil
import signal
import subprocess
import sys
import threading
import time
import urllib.error
import urllib.request
from concurrent.futures import Future
from concurrent.futures import TimeoutError as FutureTimeout
from pathlib import Path

from foxharness import transport
from foxharness.mcp.config import USER_AGENT, ServerConfig

METHOD_NOT_FOUND = -32601
INTERNAL_ERROR = -32603
NOTIFY_TIMEOUT = 30.0
STOP_GRACE_SECONDS = 2.0
CLOSED = "closed"


class McpError(Exception):
    pass


class Disconnected(McpError):
    pass


class NeedsSignIn(McpError):
    def __init__(self, server: str):
        super().__init__(f"{server} needs you to sign in: run `fox mcp login {server}`")
        self.server = server


class RemoteError(McpError):
    def __init__(self, code: int, message: str):
        super().__init__(message)
        self.code = code


class ServerLog:
    def __init__(self, path: Path):
        self.path = path
        path.parent.mkdir(parents=True, exist_ok=True)
        self.file = open(path, "ab", buffering=0)

    def note(self, text: str) -> None:
        try:
            self.file.write(f"[fox {time.strftime('%Y-%m-%d %H:%M:%S')}] {text}\n".encode("utf-8"))
        except (OSError, ValueError):
            pass

    def close(self) -> None:
        self.file.close()


class Connection:
    answers_inline = False

    def __init__(self, on_request, on_notification, log: ServerLog):
        self._on_request = on_request
        self._on_notification = on_notification
        self.log = log
        self._ids = itertools.count(1)
        self._pending: dict[int, Future] = {}
        self._lock = threading.Lock()
        self.closed = False
        self.closed_reason = ""
        self.protocol_version: str | None = None

    def request(self, method: str, params: dict | None, timeout: float) -> dict:
        if self.closed:
            raise Disconnected(self.closed_reason)
        request_id = next(self._ids)
        future: Future = Future()
        with self._lock:
            self._pending[request_id] = future
        message = {"jsonrpc": "2.0", "id": request_id, "method": method}
        if params is not None:
            message["params"] = params
        try:
            self._send(message, timeout)
            if self.answers_inline and not future.done():
                raise McpError(f"the server ended its reply to {method} without an answer")
            return future.result(timeout)
        except FutureTimeout:
            self._cancel(request_id, f"no answer within {timeout:g}s")
            raise McpError(f"{method} got no answer within {timeout:g}s") from None
        finally:
            with self._lock:
                self._pending.pop(request_id, None)

    def notify(self, method: str, params: dict | None = None) -> None:
        message = {"jsonrpc": "2.0", "method": method}
        if params is not None:
            message["params"] = params
        self._send(message, NOTIFY_TIMEOUT)

    def close(self) -> None:
        self._fail_all(CLOSED)

    def _send(self, message: dict, timeout: float) -> None:
        raise NotImplementedError

    def _cancel(self, request_id: int, reason: str) -> None:
        try:
            self.notify("notifications/cancelled", {"requestId": request_id, "reason": reason})
        except McpError:
            pass

    def _receive_any(self, payload) -> None:
        for message in payload if isinstance(payload, list) else [payload]:
            self._receive(message)

    def _receive(self, message) -> None:
        if not isinstance(message, dict):
            self.log.note(f"ignored a message that isn't a JSON object: {str(message)[:200]}")
            return
        method = message.get("method")
        if not isinstance(method, str):
            self._resolve(message)
        elif "id" in message:
            self._answer(message)
        else:
            try:
                self._on_notification(method, message.get("params") or {})
            except Exception as e:
                self.log.note(f"handling {method} failed: {type(e).__name__}: {e}")

    def _resolve(self, message: dict) -> None:
        with self._lock:
            future = self._pending.get(message.get("id"))
        if future is None:
            return
        error = message.get("error")
        try:
            if isinstance(error, dict):
                future.set_exception(RemoteError(error.get("code", INTERNAL_ERROR),
                                                 str(error.get("message") or "the server reported an error")))
            else:
                result = message.get("result")
                future.set_result(result if isinstance(result, dict) else {})
        except Exception:
            pass

    def _answer(self, message: dict) -> None:
        method = message["method"]
        try:
            reply = {"jsonrpc": "2.0", "id": message["id"],
                     "result": self._on_request(method, message.get("params") or {})}
        except RemoteError as e:
            reply = {"jsonrpc": "2.0", "id": message["id"], "error": {"code": e.code, "message": str(e)}}
        except Exception as e:
            reply = {"jsonrpc": "2.0", "id": message["id"],
                     "error": {"code": INTERNAL_ERROR, "message": f"{type(e).__name__}: {e}"}}
        try:
            self._send(reply, NOTIFY_TIMEOUT)
        except McpError as e:
            self.log.note(f"couldn't answer {method}: {e}")

    def _fail_all(self, reason: str) -> None:
        with self._lock:
            if not self.closed:
                self.closed = True
                self.closed_reason = reason
            pending = list(self._pending.values())
        for future in pending:
            try:
                future.set_exception(Disconnected(self.closed_reason))
            except Exception:
                pass


def _kill_tree(process: subprocess.Popen) -> None:
    if sys.platform == "win32":
        transport.terminate(process.pid)
    else:
        try:
            os.killpg(process.pid, signal.SIGKILL)
        except (ProcessLookupError, PermissionError):
            pass
    try:
        process.wait(STOP_GRACE_SECONDS)
    except subprocess.TimeoutExpired:
        process.kill()


class StdioConnection(Connection):
    def __init__(self, config: ServerConfig, cwd: Path | None, on_request, on_notification, log: ServerLog):
        super().__init__(on_request, on_notification, log)
        env = {**os.environ, **config.env}
        program = shutil.which(config.command, path=env.get("PATH")) or config.command
        self._write_lock = threading.Lock()
        try:
            self.process = subprocess.Popen([program, *config.args], stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                                            stderr=log.file, cwd=config.cwd or cwd, env=env, **transport.detached())
        except OSError as e:
            raise McpError(f"couldn't start {config.command}: {e}") from None
        log.note(f"started {config.command} {' '.join(config.args)} (pid {self.process.pid})")
        threading.Thread(target=self._read, daemon=True, name=f"mcp-{config.name}").start()

    def _read(self) -> None:
        for raw in self.process.stdout:
            line = raw.strip()
            if not line:
                continue
            try:
                payload = json.loads(line)
            except ValueError:
                self.log.note(f"the server wrote something that isn't JSON-RPC to stdout: {line[:200]!r}")
                continue
            self._receive_any(payload)
        self.process.stdout.close()
        code = self.process.wait()
        self._fail_all(f"the server stopped (exit code {code}); its output is in {self.log.path}")

    def _send(self, message: dict, timeout: float) -> None:
        data = (json.dumps(message, ensure_ascii=False) + "\n").encode("utf-8")
        with self._write_lock:
            if self.closed:
                raise Disconnected(self.closed_reason)
            try:
                self.process.stdin.write(data)
                self.process.stdin.flush()
            except (OSError, ValueError) as e:
                raise Disconnected(f"the server stopped reading its input ({e})") from None

    def close(self) -> None:
        super().close()
        with self._write_lock:
            try:
                self.process.stdin.close()
            except OSError:
                pass
        try:
            self.process.wait(STOP_GRACE_SECONDS)
        except subprocess.TimeoutExpired:
            _kill_tree(self.process)


def sse_events(stream):
    data: list[str] = []
    for raw in stream:
        line = raw.decode("utf-8", errors="replace").rstrip("\r\n")
        if not line:
            if data:
                yield "\n".join(data)
                data = []
            continue
        if line.startswith(":"):
            continue
        field, _, value = line.partition(":")
        if field == "data":
            data.append(value[1:] if value.startswith(" ") else value)
    if data:
        yield "\n".join(data)


class HttpConnection(Connection):
    answers_inline = True

    def __init__(self, config: ServerConfig, on_request, on_notification, log: ServerLog, credentials=None):
        super().__init__(on_request, on_notification, log)
        self.name = config.name
        self.url = config.url
        self.headers = dict(config.headers)
        self.session_id: str | None = None
        fixed = any(k.lower() == "authorization" for k in self.headers)
        self.credentials = None if fixed or not config.oauth.enabled else credentials

    def _headers(self, extra: dict) -> dict:
        headers = {"User-Agent": USER_AGENT, **self.headers, **extra}
        if self.session_id:
            headers["Mcp-Session-Id"] = self.session_id
        if self.protocol_version:
            headers["MCP-Protocol-Version"] = self.protocol_version
        if self.credentials is not None:
            bearer = self.credentials.header()
            if bearer:
                headers["Authorization"] = bearer
        return headers

    def _open(self, message: dict, timeout: float):
        body = json.dumps(message).encode("utf-8")
        for retry in (True, False):
            request = urllib.request.Request(
                self.url, data=body, method="POST",
                headers=self._headers({"Content-Type": "application/json",
                                       "Accept": "application/json, text/event-stream"}))
            try:
                return urllib.request.urlopen(request, timeout=timeout)
            except urllib.error.HTTPError as e:
                if e.code != 401 or self.credentials is None:
                    raise self._refused(e) from None
                e.close()
                if not (retry and self.credentials.refresh()):
                    raise NeedsSignIn(self.name) from None
            except (urllib.error.URLError, OSError) as e:
                raise McpError(f"couldn't reach {self.url}: {getattr(e, 'reason', e)}") from None

    def _send(self, message: dict, timeout: float) -> None:
        if self.closed:
            raise Disconnected(self.closed_reason)
        response = self._open(message, timeout)
        wanted = message.get("id") if "method" in message else None
        with response:
            self.session_id = response.headers.get("Mcp-Session-Id") or self.session_id
            if response.status in (202, 204):
                return
            try:
                if response.headers.get_content_type() == "text/event-stream":
                    self._read_stream(response, wanted)
                else:
                    body = response.read()
                    if body.strip():
                        self._receive_any(json.loads(body))
            except ValueError as e:
                raise McpError(f"{self.url} sent a reply that isn't JSON: {e}") from None
            except OSError as e:
                raise McpError(f"the reply from {self.url} stopped: {e}") from None

    def _read_stream(self, response, wanted) -> None:
        for data in sse_events(response):
            if not data.strip():
                continue
            payload = json.loads(data)
            self._receive_any(payload)
            messages = payload if isinstance(payload, list) else [payload]
            if wanted is not None and any(isinstance(m, dict) and "method" not in m and m.get("id") == wanted
                                          for m in messages):
                return

    def _refused(self, error: urllib.error.HTTPError) -> McpError:
        try:
            body = error.read().decode("utf-8", errors="replace").strip()
        except OSError:
            body = ""
        if error.code == 401 and self.credentials is None:
            return McpError(f"{self.url} refused Fox's credentials (HTTP 401). Check the token in this server's "
                            "\"headers\" in mcp.json, or remove that header and run `fox mcp login "
                            f"{self.name}` to sign in instead")
        if error.code == 403:
            return McpError(f"{self.url} refused Fox (HTTP 403): the account or token isn't allowed to do this. "
                            f"{body[:200]}".strip())
        if error.code == 404 and self.session_id:
            self._fail_all("the server ended Fox's session")
            return Disconnected(self.closed_reason)
        return McpError(f"{self.url} answered HTTP {error.code}: {body[:300] or error.reason}")

    def close(self) -> None:
        session_id = self.session_id
        super().close()
        if not session_id:
            return
        request = urllib.request.Request(self.url, method="DELETE",
                                         headers={"User-Agent": USER_AGENT, **self.headers,
                                                  "Mcp-Session-Id": session_id})
        try:
            urllib.request.urlopen(request, timeout=5).close()
        except (urllib.error.URLError, OSError):
            pass
