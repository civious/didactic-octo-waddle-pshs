"""Runs the checks concurrently."""

from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor, as_completed
from typing import List, Optional

from .checker import check_endpoint
from .models import CheckResult, Endpoint, HealthStatus
from .settings import Settings


def _check(endpoint: Endpoint, settings: Settings, cache) -> CheckResult:
    if cache is not None:
        try:
            cached = cache.get(endpoint.url)
        except Exception:
            cached = None  # a cache outage must not fail the check
        if cached is not None:
            cached.name = endpoint.display_name
            return cached

    result = check_endpoint(endpoint, settings.timeout_seconds, settings.response_time_threshold_ms)

    if cache is not None:
        try:
            cache.set(result)
        except Exception:
            pass
    return result


def worker_count(settings: Settings, endpoints: int) -> int:
    """No point starting ten threads for two endpoints."""
    return max(1, min(settings.max_workers, endpoints))


def run_checks(endpoints: List[Endpoint], settings: Settings, cache=None) -> List[CheckResult]:
    """Check every enabled endpoint in parallel.

    Each check is bounded by its own timeout, so a hanging endpoint only delays
    itself. Results come back in configured order, not completion order.
    """
    active = [e for e in endpoints if e.enabled]
    if not active:
        return []

    results = []
    with ThreadPoolExecutor(max_workers=worker_count(settings, len(active))) as pool:
        futures = {pool.submit(_check, e, settings, cache): e for e in active}
        for future in as_completed(futures):
            endpoint = futures[future]
            try:
                results.append(future.result())
            except Exception as exc:
                results.append(
                    CheckResult(
                        url=endpoint.url,
                        name=endpoint.display_name,
                        status=HealthStatus.UNREACHABLE,
                        error=f"Check failed unexpectedly: {exc}",
                    )
                )

    order = {e.url: i for i, e in enumerate(active)}
    return sorted(results, key=lambda r: order.get(r.url, len(order)))
