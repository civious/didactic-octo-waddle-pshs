"""Builds the Redis client, repository, cache and history store.

Redis is imported on demand so the monitor itself only needs requests.
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Optional

from .errors import ConfigError
from .settings import Settings
from .storage.sqlite_store import SQLiteResultStore

if TYPE_CHECKING:
    import redis

    from .cache import RedisResultCache
    from .storage.redis_store import RedisEndpointRepository


def _redis_module():
    try:
        import redis
    except ImportError:
        raise ConfigError(
            "The redis package is needed for --cache, --from-redis and the HTTP API. "
            "Install it with: pip install redis"
        ) from None
    return redis


def make_redis(settings: Settings) -> "redis.Redis":
    redis = _redis_module()
    return redis.Redis(
        host=settings.redis_host,
        port=settings.redis_port,
        db=settings.redis_db,
        decode_responses=True,
        socket_connect_timeout=1.0,
        socket_timeout=2.0,
    )


def redis_available(client: "redis.Redis") -> bool:
    try:
        return bool(client.ping())
    except Exception:
        return False


def make_repository(
    settings: Settings, client: Optional["redis.Redis"] = None
) -> "RedisEndpointRepository":
    from .storage.redis_store import RedisEndpointRepository

    return RedisEndpointRepository(client or make_redis(settings))


def make_cache(
    settings: Settings, client: Optional["redis.Redis"] = None, force: bool = False
) -> Optional["RedisResultCache"]:
    """The result cache, or None if it is switched off or Redis is not answering."""
    if not (settings.cache_enabled or force):
        return None

    from .cache import RedisResultCache

    client = client or make_redis(settings)
    if not redis_available(client):
        return None
    return RedisResultCache(client, ttl_seconds=settings.cache_ttl_seconds)


def make_store(settings: Settings) -> Optional[SQLiteResultStore]:
    return SQLiteResultStore(settings.db_path) if settings.store_history else None
