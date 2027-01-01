
import os
from dataclasses import dataclass

import dotenv

from foxharness.paths import FOX_HOME
from foxharness.providers.catalog import BY_KEY
from foxharness.providers.config import MODEL_REGISTRY, get_provider, price_text


class VaultError(Exception):
    """A requested model's key isn't registered, or isn't present at all."""


@dataclass
class VaultEntry:
    model_key: str
    provider: str
    price: str
    present: bool
    vision: bool
    validated: bool | None  # None = validate_key() hasn't been called for this key this session


# Per-session validation cache, not persisted, no TTL.
_validated_cache: dict[str, bool] = {}


def _saved() -> dict:
    return dotenv.dotenv_values(FOX_HOME / ".env")


def lookup(env_var: str, saved: dict | None = None) -> str | None:
    return (_saved() if saved is None else saved).get(env_var) or os.environ.get(env_var)


def _env_var(model_key: str) -> str:
    if model_key not in MODEL_REGISTRY:
        raise VaultError(f"Unknown model key {model_key!r}. Pick a model with ctrl+p in Fox.")
    return MODEL_REGISTRY[model_key]["env_key"]


def reload() -> None:
    dotenv.load_dotenv(FOX_HOME / ".env", override=True)
    _validated_cache.clear()


def remember(validated: dict[str, bool]) -> None:
    _validated_cache.update({_env_var(key): value for key, value in validated.items() if key in MODEL_REGISTRY})


def get_key(model_key: str) -> str:
    env_var = _env_var(model_key)
    value = lookup(env_var)
    if not value:
        raise VaultError(f"No API key set for {model_key!r} — set {env_var} in .env.")
    return value


def set_key(model_key: str, value: str) -> None:
    """Writes an API key into .env for a registered model, via python-dotenv's
    own set_key() so the file's existing entries/formatting are preserved.
    Also updates the live process env and drops any stale cached validation
    result, so the key is usable immediately without a restart."""
    env_var = _env_var(model_key)
    FOX_HOME.mkdir(parents=True, exist_ok=True)
    dotenv.set_key(str(FOX_HOME / ".env"), env_var, value)
    os.environ[env_var] = value
    _validated_cache.pop(env_var, None)


def clear_key(env_var: str) -> None:
    if env_var in _saved():
        dotenv.unset_key(str(FOX_HOME / ".env"), env_var)
    os.environ.pop(env_var, None)
    _validated_cache.pop(env_var, None)


def is_present(model_key: str) -> bool:
    return bool(lookup(_env_var(model_key)))


def validate_key(model_key: str, force: bool = False) -> bool:
    env_var = _env_var(model_key)
    if not force and env_var in _validated_cache:
        return _validated_cache[env_var]

    if not is_present(model_key):
        _validated_cache[env_var] = False
        return False

    try:
        provider = get_provider(model_key)
        result = provider.validate()
    except Exception:
        result = False

    _validated_cache[env_var] = result
    return result


def validate_all() -> None:
    checked = set()
    for key, cfg in list(MODEL_REGISTRY.items()):
        if cfg["env_key"] not in checked and is_present(key):
            checked.add(cfg["env_key"])
            validate_key(key, force=True)


def list_models() -> list[VaultEntry]:
    saved = _saved()
    return [
        VaultEntry(
            model_key=key,
            provider=cfg.get("endpoint") or (BY_KEY[cfg["env_key"]].id if cfg["env_key"] in BY_KEY else ""),
            price=price_text(key),
            present=bool(lookup(cfg["env_key"], saved)),
            vision=bool(cfg.get("vision")),
            validated=_validated_cache.get(cfg["env_key"]),
        )
        for key, cfg in list(MODEL_REGISTRY.items())
    ]


def available_models(require_validated: bool = False) -> list[str]:
    saved = _saved()
    result = []
    for key, cfg in list(MODEL_REGISTRY.items()):
        if not lookup(cfg["env_key"], saved):
            continue
        if require_validated and not validate_key(key):
            continue
        result.append(key)
    return result
