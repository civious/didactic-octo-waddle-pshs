"""Optional Redis cache of the last result per endpoint.

Checks read the cache first, so repeatedly asking for a report does not mean
repeatedly hammering the monitored services.
"""

from __future__ import annotations

import json
from typing import TYPE_CHECKING, Optional

from .models import CheckResult

if TYPE_CHECKING:
    import redis

KEY_PREFIX = "health:result:"


class RedisResultCache:
    def __init__(self, client: "redis.Redis", ttl_seconds: int = 60):
        self._r = client
        self._ttl = ttl_seconds

    def _key(self, url: str) -> str:
        return f"{KEY_PREFIX}{url}"

    def get(self, url: str) -> Optional[CheckResult]:
        raw = self._r.get(self._key(url))
        if not raw:
            return None
        result = CheckResult.from_dict(json.loads(raw))
        result.from_cache = True
        return result

    def set(self, result: CheckResult) -> None:
        payload = result.to_dict()
        payload["from_cache"] = False
        self._r.set(self._key(result.url), json.dumps(payload), ex=self._ttl)
