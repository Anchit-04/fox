
import os
from pathlib import Path

def fox_home() -> Path:
    return Path(os.environ.get("FOX_HOME") or Path.home() / ".fox").expanduser().resolve()


FOX_HOME = fox_home()


class WorkspaceError(Exception):
    """The requested workspace can't be used. Raised at startup, never mid-run."""


def _initial_workspace() -> Path:
    """FOX_WORKSPACE if set, else the launch directory. Unvalidated — the cwd
    always exists, and an env var pointing somewhere bad should surface when
    it's used, not crash at import."""
    return Path(os.environ.get("FOX_WORKSPACE") or Path.cwd()).resolve()


_workspace: Path = _initial_workspace()


def workspace() -> Path:
    """The directory the agent is confined to. Call this; don't cache it."""
    return _workspace


def validate_workspace(path: str | Path, allow_unsafe: bool = False) -> Path:
    resolved = Path(path).expanduser().resolve()
    if not resolved.exists():
        raise WorkspaceError(f"Workspace does not exist: {resolved}")
    if not resolved.is_dir():
        raise WorkspaceError(f"Workspace is not a directory: {resolved}")
    if not allow_unsafe:
        _reject_dangerous(resolved)
    return resolved


def set_workspace(path: str | Path, allow_unsafe: bool = False) -> Path:
    """Validate and install the workspace. Call once at startup, before any
    agent runs. Fails loudly here so a bad path can't surface later as a
    mid-session tool error."""
    global _workspace
    _workspace = validate_workspace(path, allow_unsafe)
    return _workspace


def fallback_workspace(start: str | Path, recent: list[str], allow_unsafe: bool = False) -> tuple[Path, str | None]:
    resolved = validate_workspace(start, allow_unsafe=True)
    try:
        return validate_workspace(resolved, allow_unsafe), None
    except WorkspaceError:
        pass
    too_broad = f"{resolved} is too broad to work in"
    for path in recent:
        try:
            chosen = validate_workspace(path)
        except WorkspaceError:
            continue
        return chosen, (f"{too_broad}, so Fox opened your last project, {chosen.name}. "
                        "To work somewhere else, press p in the sidebar or run fox inside that folder.")
    scratch = FOX_HOME / "scratch"
    scratch.mkdir(parents=True, exist_ok=True)
    return scratch.resolve(), (f"{too_broad}, so Fox opened a scratch folder. "
                               "To work on a project, press p in the sidebar or run fox inside its folder.")


def workspace_key(path: str | Path) -> str:
    return os.path.normcase(os.path.normpath(str(path)))


def _reject_dangerous(path: Path) -> None:
    #Refuse roots whose blast radius is the whole machine
    if path == Path(path.anchor):
        raise WorkspaceError(
            f"Refusing to use a drive/filesystem root as the workspace ({path}). "
            "Point Fox at a specific project directory, or pass "
            "--allow-unsafe-workspace if you really mean it."
        )
    if path == Path.home().resolve():
        raise WorkspaceError(
            f"Refusing to use your home directory as the workspace ({path}) — "
            "it contains .ssh, .aws and every other project. Point Fox at a "
            "specific project, or pass --allow-unsafe-workspace."
        )


def db_path() -> Path:
    return FOX_HOME / "fox.db"
