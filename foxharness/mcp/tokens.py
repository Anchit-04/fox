import json
import os
import sys
import threading
import time
from pathlib import Path

from foxharness import paths
from foxharness.mcp import oauth

EARLY_SECONDS = 60
_lock = threading.Lock()
_refreshing = threading.Lock()


def auth_file() -> Path:
    return paths.FOX_HOME / "mcp-auth.json"


def key(url: str) -> str:
    return url.rstrip("/")


class TokenStore:
    def __init__(self, path: Path | None = None):
        self.path = path or auth_file()

    def get(self, url: str) -> dict | None:
        record = self._read().get(key(url))
        return record if isinstance(record, dict) and record.get("access_token") else None

    def save(self, url: str, record: dict) -> None:
        with _lock:
            data = self._read()
            data[key(url)] = record
            self._write(data)

    def forget(self, url: str) -> bool:
        with _lock:
            data = self._read()
            found = data.pop(key(url), None) is not None
            if found:
                self._write(data)
            return found

    def _read(self) -> dict:
        try:
            data = json.loads(self.path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return {}
        return data if isinstance(data, dict) else {}

    def _write(self, data: dict) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        temporary = self.path.with_name(f"{self.path.name}.{os.getpid()}.tmp")
        temporary.write_text(json.dumps(data, indent=2), encoding="utf-8")
        if sys.platform != "win32":
            os.chmod(temporary, 0o600)
        os.replace(temporary, self.path)


def expiring(record: dict, now: float | None = None) -> bool:
    expires_at = record.get("expires_at")
    return isinstance(expires_at, (int, float)) and (now or time.time()) >= expires_at - EARLY_SECONDS


class Credentials:
    def __init__(self, url: str, store: TokenStore | None = None, log=None):
        self.url = url
        self.store = store or TokenStore()
        self.log = log
        self.sent: str | None = None

    def current(self) -> str | None:
        record = self.store.get(self.url)
        return record["access_token"] if record else None

    def header(self) -> str | None:
        record = self.store.get(self.url)
        if record is None:
            return None
        if expiring(record) and record.get("refresh_token"):
            record = self._refresh(record) or record
        self.sent = record["access_token"]
        return f"Bearer {record['access_token']}"

    def refresh(self) -> bool:
        record = self.store.get(self.url)
        if record is None:
            return False
        if record["access_token"] != self.sent:
            return True
        return bool(record.get("refresh_token")) and self._refresh(record) is not None

    def _refresh(self, record: dict) -> dict | None:
        with _refreshing:
            latest = self.store.get(self.url)
            if latest is not None and latest["access_token"] != record["access_token"]:
                return latest
            try:
                tokens = oauth.refresh(record)
            except oauth.OAuthError as e:
                if self.log is not None:
                    self.log.note(f"couldn't refresh the sign-in: {e}")
                return None
            updated = oauth.refreshed(record, tokens)
            self.store.save(self.url, updated)
        if self.log is not None:
            self.log.note("refreshed the sign-in")
        return updated
