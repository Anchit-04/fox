import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from foxharness.providers import catalog


def read(source: str) -> dict:
    if Path(source).is_file():
        return json.loads(Path(source).read_text(encoding="utf-8"))
    return catalog.fetch(source, timeout=60)


def main(argv: list[str]) -> int:
    snapshot = catalog.snapshot(read(argv[0] if argv else catalog.SOURCE))
    catalog.CATALOG_FILE.write_text(json.dumps(snapshot, indent=1, sort_keys=True) + "\n", encoding="utf-8")
    for provider_id, models in snapshot["providers"].items():
        print(f"{provider_id}: {len(models)} models")
    missing = catalog.missing(snapshot)
    if missing:
        print(f"not in the catalog: {', '.join(missing)}")
    return 1 if missing else 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
