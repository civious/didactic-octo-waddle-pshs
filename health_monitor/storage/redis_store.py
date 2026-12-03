"""Endpoint registry in a Redis hash, keyed by URL so writes upsert."""

from __future__ import annotations

import json
from typing import TYPE_CHECKING, List, Optional

from ..models import Endpoint
from .base import EndpointRepository

if TYPE_CHECKING:
    import redis

ENDPOINTS_KEY = "health:endpoints"


class RedisEndpointRepository(EndpointRepository):
    def __init__(self, client: "redis.Redis", key: str = ENDPOINTS_KEY):
        self._r = client
        self._key = key

    def add(self, endpoints: List[Endpoint]) -> None:
        if endpoints:
            self._r.hset(self._key, mapping={e.url: json.dumps(e.to_dict()) for e in endpoints})

    def list(self) -> List[Endpoint]:
        return [Endpoint.from_dict(json.loads(v)) for v in self._r.hgetall(self._key).values()]

    def get(self, url: str) -> Optional[Endpoint]:
        raw = self._r.hget(self._key, url)
        return Endpoint.from_dict(json.loads(raw)) if raw else None

    def remove(self, url: str) -> bool:
        return self._r.hdel(self._key, url) > 0

    def count(self) -> int:
        return self._r.hlen(self._key)
