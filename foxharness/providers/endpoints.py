import json
import re
import urllib.error
import urllib.request
from pathlib import Path
from urllib.parse import urlparse

from foxharness.paths import FOX_HOME

from .catalog import PROVIDERS

ENDPOINTS_FILE = FOX_HOME / "endpoints.json"
KEY_PREFIX = "ENDPOINT_"
NO_KEY = "none"
LOCAL_HOSTS = {"localhost", "127.0.0.1", "::1"}
LIST_SECONDS = 10
ID_PATTERN = re.compile(r"[a-z0-9]+(-[a-z0-9]+)*")
RESERVED = {p.id for p in PROVIDERS} | {"other"}


class EndpointError(Exception):
    pass


def env_key(endpoint_id: str) -> str:
    return KEY_PREFIX + endpoint_id.upper().replace("-", "_") + "_KEY"


def is_local(url: str) -> bool:
    return urlparse(url).hostname in LOCAL_HOSTS


def load(path: Path | None = None) -> dict:
    try:
        found = json.loads((path or ENDPOINTS_FILE).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    if not isinstance(found, dict):
        return {}
    return {endpoint_id: e for endpoint_id, e in found.items()
            if isinstance(e, dict) and isinstance(e.get("base_url"), str) and isinstance(e.get("models"), list)}


def save(found: dict, path: Path | None = None) -> None:
    path = path or ENDPOINTS_FILE
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(found, indent=2) + "\n", encoding="utf-8")


def discover(base_url: str, key: str) -> tuple[str, list[str]]:
    base = base_url.strip().rstrip("/")
    if urlparse(base).scheme not in ("http", "https") or not urlparse(base).hostname:
        raise EndpointError(f"{base_url!r} isn't a web address, it should look like http://localhost:11434/v1")
    try:
        return base, _models(base, key)
    except urllib.error.HTTPError as e:
        if e.code != 404 or base.endswith("/v1"):
            raise _refused(base, e) from e
    try:
        return base + "/v1", _models(base + "/v1", key)
    except urllib.error.HTTPError as e:
        raise _refused(base, e) from e


def _models(base: str, key: str) -> list[str]:
    request = urllib.request.Request(base + "/models", headers={"Authorization": f"Bearer {key}"})
    try:
        with urllib.request.urlopen(request, timeout=LIST_SECONDS) as response:
            body = json.load(response)
    except urllib.error.HTTPError:
        raise
    except (urllib.error.URLError, OSError) as e:
        raise EndpointError(f"nothing answered at {base}, is the server running?") from e
    except ValueError as e:
        raise EndpointError(f"{base}/models didn't answer with a model list") from e
    data = body.get("data") if isinstance(body, dict) else None
    if not isinstance(data, list):
        raise EndpointError(f"{base}/models didn't answer with a model list")
    models = sorted({m["id"] for m in data if isinstance(m, dict) and isinstance(m.get("id"), str)})
    if not models:
        raise EndpointError(f"{base} has no models yet, load or pull one and try again")
    return models


def _refused(base: str, e: urllib.error.HTTPError) -> EndpointError:
    if e.code in (401, 403):
        return EndpointError(f"{base} wants a key, paste one in the key field")
    return EndpointError(f"{base}/models answered {e.code}, is this an OpenAI-compatible address?")


def add(endpoint_id: str, name: str, base_url: str, key: str, path: Path | None = None) -> dict:
    if not ID_PATTERN.fullmatch(endpoint_id):
        raise EndpointError(f"{endpoint_id!r} can't name an endpoint, use letters, digits and dashes")
    if endpoint_id in RESERVED:
        raise EndpointError(f"{endpoint_id} is already a provider in Fox, pick another name")
    base, models = discover(base_url, key)
    found = load(path)
    seeing = found.get(endpoint_id, {}).get("vision")
    found[endpoint_id] = {"name": name.strip() or endpoint_id, "base_url": base, "models": models,
                          **({"vision": seeing} if seeing else {})}
    save(found, path)
    return found[endpoint_id]


def remove(endpoint_id: str, path: Path | None = None) -> None:
    found = load(path)
    if found.pop(endpoint_id, None) is not None:
        save(found, path)


def _sees(vision, model_id: str) -> bool:
    return vision is True or isinstance(vision, list) and model_id in vision


def entries(found: dict, free: dict) -> dict:
    registry = {}
    for endpoint_id, e in found.items():
        for model_id in e["models"]:
            registry[f"{endpoint_id}/{model_id}"] = {
                "provider": "openai_compatible", "model_id": model_id, "env_key": env_key(endpoint_id),
                "base_url": e["base_url"], "price": free if is_local(e["base_url"]) else None,
                "vision": _sees(e.get("vision"), model_id),
                "endpoint": endpoint_id,
            }
    return registry
