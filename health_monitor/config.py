"""JSON config file and CLI period parsing.

Config format (timeout in seconds, threshold in ms):

    {"timeout": 5, "response_time_threshold_ms": 1000, "max_workers": 5,
     "endpoints": [{"name": "ECMS", "url": "https://ecms.example.com/health"}]}

An endpoint can also be a plain URL string, or carry its own timeout_override,
threshold_override or enabled flag.
"""

from __future__ import annotations

import json
import re
from datetime import timedelta
from pathlib import Path
from typing import Any, Iterable, List, Optional, Tuple
from urllib.parse import urlparse

from .errors import ConfigError
from .models import Endpoint

DEFAULT_CONFIG_PATH = "config/endpoints.json"

# Config file key -> Settings field.
SETTING_KEYS = {
    "timeout": "timeout_seconds",
    "response_time_threshold_ms": "response_time_threshold_ms",
    "max_workers": "max_workers",
    "log_file": "log_file",
    "db_path": "db_path",
}

PERIOD_RE = re.compile(r"^(\d+(?:\.\d+)?)([smhdw])$", re.IGNORECASE)
PERIOD_UNITS = {"s": "seconds", "m": "minutes", "h": "hours", "d": "days", "w": "weeks"}


def is_valid_url(url: str) -> bool:
    try:
        parsed = urlparse(url)
    except (ValueError, AttributeError):
        return False
    return parsed.scheme in ("http", "https") and bool(parsed.netloc)


def _number(value: Any, label: str, allow_zero: bool = False) -> float:
    try:
        number = float(value)
    except (TypeError, ValueError):
        raise ConfigError(f"{label} must be a number, got {value!r}.") from None
    if number < 0 or (number == 0 and not allow_zero):
        raise ConfigError(f"{label} must be positive, got {value!r}.")
    return number


def parse_endpoint(item: Any, where: str = "config") -> Endpoint:
    if isinstance(item, str):
        url, raw = item.strip(), {}
    elif isinstance(item, dict):
        url, raw = str(item.get("url", "")).strip(), item
    else:
        raise ConfigError(f"Invalid endpoint in {where}: expected a URL or an object, got {item!r}.")

    if not url:
        raise ConfigError(f"Invalid endpoint in {where}: missing 'url' ({item!r}).")
    if not is_valid_url(url):
        raise ConfigError(f"Invalid URL in {where}: {url!r} (needs http:// or https://).")

    timeout = raw.get("timeout_override")
    threshold = raw.get("threshold_override")
    name = raw.get("name")

    return Endpoint(
        url=url,
        name=str(name).strip() if name else None,
        enabled=bool(raw.get("enabled", True)),
        timeout_override=_number(timeout, f"timeout_override for {url}") if timeout is not None else None,
        threshold_override=(
            _number(threshold, f"threshold_override for {url}", allow_zero=True)
            if threshold is not None
            else None
        ),
    )


def parse_endpoints(items: Iterable[Any], where: str = "config") -> List[Endpoint]:
    """Parse endpoints, dropping duplicate URLs but keeping the original order."""
    endpoints, seen = [], set()
    for item in items:
        endpoint = parse_endpoint(item, where)
        if endpoint.url not in seen:
            seen.add(endpoint.url)
            endpoints.append(endpoint)
    return endpoints


def load_config_file(path: str | Path) -> Tuple[List[Endpoint], dict]:
    """Return (endpoints, setting overrides) from a JSON config file."""
    path = Path(path)
    try:
        text = path.read_text(encoding="utf-8")
    except FileNotFoundError:
        raise ConfigError(f"Configuration file not found: {path}") from None
    except OSError as exc:
        raise ConfigError(f"Could not read {path}: {exc}") from None

    try:
        data = json.loads(text)
    except json.JSONDecodeError as exc:
        raise ConfigError(
            f"{path} is not valid JSON (line {exc.lineno}, column {exc.colno}): {exc.msg}"
        ) from None

    if isinstance(data, list):  # a bare list of endpoints is fine too
        return parse_endpoints(data, str(path)), {}
    if not isinstance(data, dict):
        raise ConfigError(f"{path} must contain a JSON object or array.")

    items = data.get("endpoints", [])
    if not isinstance(items, list):
        raise ConfigError(f"'endpoints' in {path} must be a list.")

    overrides = {}
    for key, field in SETTING_KEYS.items():
        if data.get(key) is None:
            continue
        value = data[key]
        if field in ("log_file", "db_path"):
            overrides[field] = str(value)
        elif field == "max_workers":
            overrides[field] = int(_number(value, f"'{key}' in {path}"))
        elif field == "response_time_threshold_ms":
            overrides[field] = _number(value, f"'{key}' in {path}", allow_zero=True)
        else:
            overrides[field] = _number(value, f"'{key}' in {path}")

    return parse_endpoints(items, str(path)), overrides


def resolve_config_path(explicit: Optional[str]) -> Optional[Path]:
    """The config file to read: the one asked for, or the default if it exists."""
    if explicit:
        return Path(explicit)
    default = Path(DEFAULT_CONFIG_PATH)
    return default if default.is_file() else None


def parse_period(value: str) -> Optional[timedelta]:
    """'30m', '24h', '7d' -> timedelta. 'all' -> None (no time limit)."""
    text = str(value or "").strip()
    if text.lower() in ("all", "0", ""):
        return None

    match = PERIOD_RE.match(text)
    if not match:
        raise ConfigError(f"Invalid period {value!r}. Use 30m, 24h, 7d, 2w or 'all'.")
    amount, unit = float(match.group(1)), match.group(2).lower()
    return timedelta(**{PERIOD_UNITS[unit]: amount})
