"""Settings, resolved from defaults, then the environment, then explicit overrides."""

from __future__ import annotations

import os
from dataclasses import dataclass, replace
from typing import Any, Mapping, Optional

from dotenv import load_dotenv

from .errors import ConfigError

load_dotenv()

DEFAULT_TIMEOUT = 5.0
DEFAULT_THRESHOLD_MS = 1000.0
DEFAULT_MAX_WORKERS = 10


def _env_number(name: str, default, cast=float):
    raw = os.environ.get(name)
    if not raw or not raw.strip():
        return cast(default)
    try:
        return cast(float(raw))
    except (TypeError, ValueError):
        raise ConfigError(f"{name}={raw!r} is not a number.") from None


def _env_flag(name: str, default: bool) -> bool:
    raw = os.environ.get(name)
    if not raw or not raw.strip():
        return default
    return raw.strip().lower() in ("1", "true", "yes", "on")


@dataclass
class Settings:
    timeout_seconds: float = DEFAULT_TIMEOUT
    response_time_threshold_ms: float = DEFAULT_THRESHOLD_MS
    max_workers: int = DEFAULT_MAX_WORKERS

    log_file: str = "logs/health_monitor.log"
    db_path: str = "data/health_monitor.db"
    store_history: bool = True

    # Optional Redis result cache, off unless asked for.
    redis_host: str = "localhost"
    redis_port: int = 6379
    redis_db: int = 0
    cache_enabled: bool = False
    cache_ttl_seconds: int = 60

    def validate(self) -> "Settings":
        if self.timeout_seconds <= 0:
            raise ConfigError(f"timeout must be greater than 0 (got {self.timeout_seconds}).")
        if self.response_time_threshold_ms < 0:
            raise ConfigError(f"threshold cannot be negative (got {self.response_time_threshold_ms}).")
        if self.max_workers < 1:
            raise ConfigError(f"max_workers must be at least 1 (got {self.max_workers}).")
        if self.cache_ttl_seconds < 0:
            raise ConfigError(f"cache TTL cannot be negative (got {self.cache_ttl_seconds}).")
        return self


def from_env() -> Settings:
    return Settings(
        timeout_seconds=_env_number("HM_TIMEOUT_SECONDS", DEFAULT_TIMEOUT),
        response_time_threshold_ms=_env_number("HM_THRESHOLD_MS", DEFAULT_THRESHOLD_MS),
        max_workers=_env_number("HM_MAX_WORKERS", DEFAULT_MAX_WORKERS, int),
        log_file=os.environ.get("HM_LOG_FILE") or "logs/health_monitor.log",
        db_path=os.environ.get("HM_DB_PATH") or "data/health_monitor.db",
        store_history=_env_flag("HM_STORE_HISTORY", True),
        redis_host=os.environ.get("REDIS_HOST", "localhost"),
        redis_port=_env_number("REDIS_PORT", 6379, int),
        redis_db=_env_number("REDIS_DB", 0, int),
        cache_enabled=_env_flag("HM_CACHE_ENABLED", False),
        cache_ttl_seconds=_env_number("HM_CACHE_TTL_SECONDS", 60, int),
    )


def load_settings(*layers: Optional[Mapping[str, Any]]) -> Settings:
    """Apply each layer over the environment defaults. Later layers win; None is ignored."""
    settings = from_env()
    fields = set(Settings.__dataclass_fields__)
    for layer in layers:
        if layer:
            applied = {k: v for k, v in layer.items() if k in fields and v is not None}
            if applied:
                settings = replace(settings, **applied)
    return settings.validate()
