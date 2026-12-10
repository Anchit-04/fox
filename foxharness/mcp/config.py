import json
import os
import re
from dataclasses import dataclass, field
from pathlib import Path

import dotenv

from foxharness import __version__, paths

DEFAULT_TIMEOUT = 120.0
USER_AGENT = f"fox/{__version__}"
SERVER_NAME = re.compile(r"^[A-Za-z0-9_-]+$")
VARIABLE = re.compile(r"\$\{([A-Za-z_][A-Za-z0-9_]*)(?::-([^}]*))?\}")
STDIO = "stdio"
HTTP = "http"
TRANSPORTS = {"stdio": STDIO, "http": HTTP, "streamable-http": HTTP, "streamable_http": HTTP}


def config_file() -> Path:
    return paths.FOX_HOME / "mcp.json"


def log_dir() -> Path:
    return paths.FOX_HOME / "logs" / "mcp"


AUTH_METHODS = ("none", "client_secret_post", "client_secret_basic")


@dataclass(frozen=True)
class OAuthSettings:
    enabled: bool = True
    client_id: str | None = None
    client_secret: str | None = None
    auth_method: str = "none"
    scopes: tuple[str, ...] = ()
    callback_port: int = 0


@dataclass(frozen=True)
class ServerConfig:
    name: str
    transport: str
    command: str | None = None
    args: tuple[str, ...] = ()
    env: dict[str, str] = field(default_factory=dict)
    cwd: str | None = None
    url: str | None = None
    headers: dict[str, str] = field(default_factory=dict)
    timeout: float = DEFAULT_TIMEOUT
    allow: frozenset[str] = frozenset()
    oauth: OAuthSettings = OAuthSettings()

    def allows(self, tool: str) -> bool:
        return "*" in self.allow or tool in self.allow


@dataclass(frozen=True)
class McpConfig:
    servers: tuple[ServerConfig, ...] = ()
    problems: tuple[str, ...] = ()


class _Missing(Exception):
    pass


def variables() -> dict[str, str]:
    env = dict(os.environ)
    env.update({k: v for k, v in dotenv.dotenv_values(paths.FOX_HOME / ".env").items() if v is not None})
    return env


def expand(value: str, env: dict[str, str]) -> str:
    def replace(match: re.Match) -> str:
        name, default = match.group(1), match.group(2)
        if env.get(name):
            return env[name]
        if default is not None:
            return default
        raise _Missing(name)
    return VARIABLE.sub(replace, value)


def _strings(value, what: str) -> list[str]:
    if value is None:
        return []
    if not isinstance(value, list) or not all(isinstance(v, str) for v in value):
        raise ValueError(f"{what} must be a list of strings")
    return value


def _mapping(value, what: str) -> dict[str, str]:
    if value is None:
        return {}
    if not isinstance(value, dict) or not all(isinstance(v, str) for v in value.values()):
        raise ValueError(f"{what} must map names to strings")
    return value


def _transport(entry: dict) -> str:
    kind = entry.get("type") or entry.get("transport")
    if kind is None:
        if entry.get("command"):
            return STDIO
        if entry.get("url"):
            return HTTP
        raise ValueError("needs a command (a local server) or a url (a remote one)")
    if kind == "sse":
        raise ValueError("the old SSE transport isn't supported; most servers also serve streamable HTTP, "
                         "usually at a URL ending in /mcp")
    if kind not in TRANSPORTS:
        raise ValueError(f"unknown type {kind!r}; use stdio or http")
    return TRANSPORTS[kind]


def _timeout(entry: dict) -> float:
    value = entry.get("timeout", DEFAULT_TIMEOUT)
    if isinstance(value, bool) or not isinstance(value, (int, float)) or value <= 0:
        raise ValueError("timeout must be a positive number of seconds")
    return float(value)


def _oauth(value, env: dict[str, str]) -> OAuthSettings:
    if value is None or value is True:
        return OAuthSettings()
    if value is False:
        return OAuthSettings(enabled=False)
    if not isinstance(value, dict):
        raise ValueError("oauth must be true, false or an object")
    client_id, secret = value.get("client_id"), value.get("client_secret")
    for field_name, field_value in (("client_id", client_id), ("client_secret", secret)):
        if field_value is not None and not (isinstance(field_value, str) and field_value.strip()):
            raise ValueError(f"oauth.{field_name} must be text")
    port = value.get("callback_port", 0)
    if isinstance(port, bool) or not isinstance(port, int) or not 0 <= port <= 65535:
        raise ValueError("oauth.callback_port must be a port number")
    method = value.get("auth_method") or ("client_secret_post" if secret else "none")
    if method not in AUTH_METHODS:
        raise ValueError(f"oauth.auth_method must be one of {', '.join(AUTH_METHODS)}")
    if secret and not client_id:
        raise ValueError("oauth.client_secret needs a client_id")
    return OAuthSettings(client_id=expand(client_id, env) if client_id else None,
                         client_secret=expand(secret, env) if secret else None, auth_method=method,
                         scopes=tuple(_strings(value.get("scopes"), "oauth.scopes")), callback_port=port)


def parse_server(name: str, entry, env: dict[str, str]) -> ServerConfig:
    if not isinstance(entry, dict):
        raise ValueError("must be a JSON object")
    transport = _transport(entry)
    allow = frozenset(_strings(entry.get("allow"), "allow"))
    timeout = _timeout(entry)
    if transport == STDIO:
        command = entry.get("command")
        if not isinstance(command, str) or not command.strip():
            raise ValueError("command must be a program name")
        return ServerConfig(
            name=name, transport=STDIO, command=expand(command, env),
            args=tuple(expand(a, env) for a in _strings(entry.get("args"), "args")),
            env={k: expand(v, env) for k, v in _mapping(entry.get("env"), "env").items()},
            cwd=expand(entry["cwd"], env) if isinstance(entry.get("cwd"), str) else None,
            timeout=timeout, allow=allow,
        )
    url = entry.get("url")
    if not isinstance(url, str) or not url.startswith(("http://", "https://")):
        raise ValueError("url must start with http:// or https://")
    return ServerConfig(
        name=name, transport=HTTP, url=expand(url, env),
        headers={k: expand(v, env) for k, v in _mapping(entry.get("headers"), "headers").items()},
        timeout=timeout, allow=allow, oauth=_oauth(entry.get("oauth"), env),
    )


def load(path: Path | None = None) -> McpConfig:
    path = path or config_file()
    if not path.exists():
        return McpConfig()
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as e:
        return McpConfig(problems=(f"{path.name} was ignored: {e}",))
    entries = data.get("mcpServers") if isinstance(data, dict) else None
    if not isinstance(entries, dict):
        return McpConfig(problems=(f"{path.name} was ignored: it needs an \"mcpServers\" object",))

    env = variables()
    servers: list[ServerConfig] = []
    problems: list[str] = []
    for name, entry in entries.items():
        if not SERVER_NAME.match(name):
            problems.append(f"{name!r} skipped: server names may use only letters, digits, - and _")
            continue
        if isinstance(entry, dict) and entry.get("disabled") is True:
            continue
        try:
            servers.append(parse_server(name, entry, env))
        except _Missing as e:
            problems.append(f"{name} skipped: ${{{e}}} is not set (add it to your environment or ~/.fox/.env)")
        except ValueError as e:
            problems.append(f"{name} skipped: {e}")
    return McpConfig(servers=tuple(servers), problems=tuple(problems))
