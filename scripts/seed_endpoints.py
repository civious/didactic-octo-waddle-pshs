"""Seed Redis with endpoints from a JSON config file (bootstraps the HTTP API).

    python scripts/seed_endpoints.py [path/to/endpoints.json]

Only needed for the optional API in api.py - the CLI (main.py) reads the
configuration file directly and needs no Redis.
"""

from __future__ import annotations

import sys
from pathlib import Path

# Allow running from the project root without installing the package.
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from health_monitor.config import DEFAULT_CONFIG_PATH, load_config_file  # noqa: E402
from health_monitor.errors import ConfigError  # noqa: E402
from health_monitor.factory import make_redis, make_repository  # noqa: E402
from health_monitor.settings import load_settings  # noqa: E402


def main() -> int:
    path = sys.argv[1] if len(sys.argv) > 1 else DEFAULT_CONFIG_PATH
    try:
        endpoints, overrides = load_config_file(path)
    except ConfigError as exc:
        print(f"[error] {exc}", file=sys.stderr)
        return 2

    if not endpoints:
        print(f"[error] No endpoints found in {path}.", file=sys.stderr)
        return 2

    settings = load_settings(overrides)
    try:
        repo = make_repository(settings, make_redis(settings))
        repo.add(endpoints)
        total = repo.count()
    except Exception as exc:  # noqa: BLE001 - report any storage failure plainly
        print(f"[error] Could not write to Redis: {exc}", file=sys.stderr)
        return 2

    print(f"Seeded {len(endpoints)} endpoint(s) from {path}; total stored: {total}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
