import datetime
import gzip
import json
import os
import time
import urllib.request
from dataclasses import dataclass
from pathlib import Path

from foxharness.paths import FOX_HOME

SOURCE = "https://models.dev/api.json"
CATALOG_FILE = Path(__file__).resolve().parent / "catalog.json"
USER_CATALOG = FOX_HOME / "catalog.json"
CHAT_TYPES = (None, "chat")
REFRESH_EVERY = 24 * 60 * 60
FETCH_SECONDS = 15


@dataclass(frozen=True)
class Provider:
    id: str
    name: str
    protocol: str
    env_key: str
    catalog: str
    key_page: str
    base_url: str | None = None


PROVIDERS = (
    Provider("openrouter", "OpenRouter", "openai_compatible", "OPENROUTER_API_KEY", "openrouter",
             "https://openrouter.ai/keys", "https://openrouter.ai/api/v1"),
    Provider("anthropic", "Anthropic", "anthropic", "ANTHROPIC_API_KEY", "anthropic",
             "https://platform.claude.com/keys/api-keys"),
    Provider("openai", "OpenAI", "openai_compatible", "OPENAI_API_KEY", "openai",
             "https://platform.openai.com/api-keys", "https://api.openai.com/v1"),
    Provider("google", "Google", "gemini", "GEMINI_API_KEY", "google", "https://aistudio.google.com/apikey"),
    Provider("deepseek", "DeepSeek", "openai_compatible", "DEEPSEEK_API_KEY", "deepseek",
             "https://platform.deepseek.com/api_keys", "https://api.deepseek.com"),
    Provider("moonshot", "Moonshot", "openai_compatible", "MOONSHOT_API_KEY", "moonshotai",
             "https://platform.kimi.ai/console/api-keys", "https://api.moonshot.ai/v1"),
    Provider("zai", "Z.ai", "openai_compatible", "ZAI_API_KEY", "zai",
             "https://z.ai/manage-apikey/apikey-list", "https://api.z.ai/api/paas/v4"),
    Provider("mistral", "Mistral", "openai_compatible", "MISTRAL_API_KEY", "mistral",
             "https://console.mistral.ai/api-keys", "https://api.mistral.ai/v1"),
    Provider("xai", "xAI", "openai_compatible", "XAI_API_KEY", "xai",
             "https://console.x.ai/team/default/api-keys", "https://api.x.ai/v1"),
    Provider("qwen", "Qwen", "openai_compatible", "DASHSCOPE_API_KEY", "alibaba",
             "https://modelstudio.console.alibabacloud.com/ap-southeast-1/settings/api-key",
             "https://dashscope-intl.aliyuncs.com/compatible-mode/v1"),
)
BY_KEY = {p.env_key: p for p in PROVIDERS}


def provider(provider_id: str) -> Provider:
    return next(p for p in PROVIDERS if p.id == provider_id)


def trim(api: dict, providers: tuple[Provider, ...] = PROVIDERS) -> dict:
    return {p.id: {model_id: _entry(model) for model_id, model in sorted(api[p.catalog]["models"].items())
                   if _usable(model)}
            for p in providers if p.catalog in api}


def _usable(model: dict) -> bool:
    return bool(model.get("tool_call")) and model.get("type") in CHAT_TYPES


def _entry(model: dict) -> dict:
    entry = {"price": _price(model.get("cost")), "vision": "image" in model.get("modalities", {}).get("input", [])}
    if model.get("status") == "deprecated":
        entry["retired"] = True
    return entry


def _price(cost: dict | None) -> dict | None:
    if not cost or "input" not in cost or "output" not in cost:
        return None
    price = _rates(cost)
    tier = next((t for t in cost.get("tiers", []) if t.get("tier", {}).get("type") == "context"), None)
    if tier is not None:
        price["long_context"] = {"over": tier["tier"]["size"], **_rates({**cost, **tier})}
    elif "context_over_200k" in cost:
        price["long_context"] = {"over": 200_000, **_rates({**cost, **cost["context_over_200k"]})}
    return price


def _rates(cost: dict) -> dict:
    return {"input": cost["input"], "output": cost["output"],
            "cache_read": cost.get("cache_read", cost["input"]), "cache_write": cost.get("cache_write", cost["input"])}


def snapshot(api: dict, today: datetime.date | None = None) -> dict:
    return {"source": SOURCE, "fetched": (today or datetime.date.today()).isoformat(), "providers": trim(api)}


def missing(snap: dict) -> list[str]:
    return [p.id for p in PROVIDERS if p.id not in snap.get("providers", {})]


def fetch(source: str = SOURCE, timeout: float = FETCH_SECONDS) -> dict:
    request = urllib.request.Request(source, headers={"Accept-Encoding": "gzip", "User-Agent": "foxharness"})
    with urllib.request.urlopen(request, timeout=timeout) as response:
        body = response.read()
        if response.headers.get("Content-Encoding") == "gzip":
            body = gzip.decompress(body)
    return json.loads(body)


def refresh(path: Path = USER_CATALOG, source: str = SOURCE, every: float = REFRESH_EVERY) -> bool:
    try:
        if time.time() - path.stat().st_mtime < every:
            return False
    except OSError:
        pass
    try:
        snap = snapshot(fetch(source))
    except Exception:
        return False
    if missing(snap):
        return False
    temp = path.with_name(f"{path.name}.{os.getpid()}.tmp")
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        temp.write_text(json.dumps(snap, sort_keys=True), encoding="utf-8")
        os.replace(temp, path)
    except OSError:
        temp.unlink(missing_ok=True)
        return False
    return True


def load(path: Path | None = None) -> dict:
    if path is not None:
        return _read(path).get("providers", {})
    shipped, user = _read(CATALOG_FILE), _read(USER_CATALOG)
    if user and not missing(user) and str(user.get("fetched", "")) > str(shipped.get("fetched", "")):
        return user["providers"]
    return shipped.get("providers", {})


def _read(path: Path) -> dict:
    try:
        snap = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    return snap if isinstance(snap, dict) and isinstance(snap.get("providers"), dict) else {}


def priced(picks: dict, catalog: dict) -> dict:
    by_key = {p.env_key: catalog.get(p.id, {}) for p in PROVIDERS}
    result = {}
    for name, cfg in picks.items():
        entry = by_key.get(cfg["env_key"], {}).get(cfg["model_id"])
        if entry:
            cfg = {**cfg, "vision": entry.get("vision", cfg.get("vision", False))}
            if entry["price"] is not None:
                cfg["price"] = entry["price"]
        result[name] = cfg
    return result


def entries(catalog: dict, picks: dict) -> dict:
    taken = {(cfg["env_key"], cfg["model_id"]) for cfg in picks.values()}
    registry = {}
    for p in PROVIDERS:
        for model_id, entry in catalog.get(p.id, {}).items():
            if (p.env_key, model_id) in taken or entry.get("retired"):
                continue
            cfg = {"provider": p.protocol, "model_id": model_id, "price": entry["price"], "env_key": p.env_key,
                   "vision": entry["vision"]}
            if p.base_url:
                cfg["base_url"] = p.base_url
            registry[f"{p.id}/{model_id}"] = cfg
    return registry
