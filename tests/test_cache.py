import fakeredis

from health_monitor.cache import RedisResultCache
from health_monitor.models import CheckResult, HealthStatus


def test_miss_then_hit():
    cache = RedisResultCache(fakeredis.FakeStrictRedis(decode_responses=True))

    assert cache.get("https://a.com") is None

    cache.set(CheckResult(url="https://a.com", status=HealthStatus.HEALTHY,
                          status_code=200, response_time_ms=42.0))
    hit = cache.get("https://a.com")

    assert hit.status is HealthStatus.HEALTHY
    assert hit.response_time_ms == 42.0
    assert hit.from_cache is True   # flagged on the way out, not in storage
