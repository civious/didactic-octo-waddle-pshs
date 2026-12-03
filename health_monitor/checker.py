"""One HTTP check and its classification."""

from __future__ import annotations

import re
import threading
import time

import requests

from .models import CheckResult, Endpoint, HealthStatus

# Sessions are not thread safe, so each worker thread keeps its own and gets
# connection pooling for free.
_local = threading.local()

# urllib3 prefixes messages with a repr of the connection object.
_OBJECT_PREFIX = re.compile(r"^(?:<[^>]+>|[A-Za-z_][\w.]*\([^()]*\)):\s*")


def _session() -> requests.Session:
    if not hasattr(_local, "session"):
        _local.session = requests.Session()
        _local.session.headers["User-Agent"] = "service-health-monitor"
    return _local.session


def _root_cause(exc: BaseException) -> BaseException:
    """Dig out the real reason: requests nests it inside MaxRetryError and friends."""
    current, seen = exc, {id(exc)}
    while True:
        reason = getattr(current, "reason", None)
        if not isinstance(reason, BaseException):
            args = getattr(current, "args", ())
            reason = args[0] if args and isinstance(args[0], BaseException) else None
        if reason is None or id(reason) in seen:
            return current
        seen.add(id(reason))
        current = reason


def _message(exc: BaseException, limit: int = 200) -> str:
    root = _root_cause(exc)
    text = " ".join((str(root) or type(root).__name__).split())
    text = _OBJECT_PREFIX.sub("", text)
    return text if len(text) <= limit else text[: limit - 3] + "..."


def classify(status_code: int, response_time_ms: float, threshold_ms: float) -> HealthStatus:
    """Availability comes from the status code; slowness only downgrades a 2xx."""
    if 200 <= status_code < 300:
        return HealthStatus.DEGRADED if response_time_ms > threshold_ms else HealthStatus.HEALTHY
    if 300 <= status_code < 400:
        return HealthStatus.REDIRECTED
    return HealthStatus.UNHEALTHY


def check_endpoint(endpoint: Endpoint, timeout: float, threshold_ms: float) -> CheckResult:
    """GET the endpoint and classify the outcome. Never raises."""
    if endpoint.timeout_override is not None:
        timeout = endpoint.timeout_override
    if endpoint.threshold_override is not None:
        threshold_ms = endpoint.threshold_override

    url, name = endpoint.url, endpoint.display_name
    start = time.perf_counter()

    def elapsed() -> float:
        return round((time.perf_counter() - start) * 1000, 2)

    try:
        # Redirects stay unfollowed so a 3xx is visible rather than silently chased.
        response = _session().get(url, timeout=timeout, allow_redirects=False)
        took = elapsed()
        return CheckResult(
            url=url,
            name=name,
            status=classify(response.status_code, took, threshold_ms),
            status_code=response.status_code,
            response_time_ms=took,
        )
    except requests.exceptions.Timeout:
        # Has to come first: ConnectTimeout is also a ConnectionError.
        return CheckResult(
            url=url,
            name=name,
            status=HealthStatus.TIMEOUT,
            response_time_ms=elapsed(),
            error=f"Request timed out after {timeout}s",
        )
    except requests.exceptions.ConnectionError as exc:
        return CheckResult(
            url=url,
            name=name,
            status=HealthStatus.UNREACHABLE,
            response_time_ms=elapsed(),
            error=f"Connection error: {_message(exc)}",
        )
    except requests.exceptions.RequestException as exc:
        return CheckResult(
            url=url,
            name=name,
            status=HealthStatus.UNREACHABLE,
            response_time_ms=elapsed(),
            error=f"Request failed: {_message(exc)}",
        )
