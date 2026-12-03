"""Shared data structures."""

from __future__ import annotations

from dataclasses import asdict, dataclass, field
from datetime import datetime, timezone
from enum import Enum
from typing import Optional
from urllib.parse import urlparse


def utcnow() -> datetime:
    return datetime.now(timezone.utc)


def _now() -> str:
    return utcnow().isoformat()


class HealthStatus(str, Enum):
    HEALTHY = "HEALTHY"
    REDIRECTED = "REDIRECTED"
    DEGRADED = "DEGRADED"
    UNHEALTHY = "UNHEALTHY"
    UNREACHABLE = "UNREACHABLE"
    TIMEOUT = "TIMEOUT"


# The service answered; used for the availability percentage.
AVAILABLE = frozenset({HealthStatus.HEALTHY, HealthStatus.DEGRADED, HealthStatus.REDIRECTED})

# The service did not serve a usable response.
FAILED = frozenset({HealthStatus.UNHEALTHY, HealthStatus.UNREACHABLE, HealthStatus.TIMEOUT})

# Degraded is not a failure, but it still has to fail the run (exit 1).
NOT_OK = FAILED | {HealthStatus.DEGRADED}


def host_of(url: str) -> str:
    try:
        return urlparse(url).netloc or url
    except (ValueError, AttributeError):
        return url


@dataclass
class Endpoint:
    url: str
    name: Optional[str] = None
    enabled: bool = True
    timeout_override: Optional[float] = None
    threshold_override: Optional[float] = None
    added_at: str = field(default_factory=_now)

    @property
    def display_name(self) -> str:
        return self.name or host_of(self.url)

    def to_dict(self) -> dict:
        return asdict(self)

    @classmethod
    def from_dict(cls, data: dict) -> "Endpoint":
        return cls(
            url=data["url"],
            name=data.get("name"),
            enabled=data.get("enabled", True),
            timeout_override=data.get("timeout_override"),
            threshold_override=data.get("threshold_override"),
            added_at=data.get("added_at", _now()),
        )


@dataclass
class CheckResult:
    url: str
    status: HealthStatus
    name: Optional[str] = None
    status_code: Optional[int] = None
    response_time_ms: Optional[float] = None
    error: Optional[str] = None
    checked_at: str = field(default_factory=_now)
    from_cache: bool = False

    @property
    def display_name(self) -> str:
        return self.name or host_of(self.url)

    def to_dict(self) -> dict:
        data = asdict(self)
        data["status"] = self.status.value
        data["name"] = self.display_name
        return data

    @classmethod
    def from_dict(cls, data: dict) -> "CheckResult":
        return cls(
            url=data["url"],
            status=HealthStatus(data["status"]),
            name=data.get("name"),
            status_code=data.get("status_code"),
            response_time_ms=data.get("response_time_ms"),
            error=data.get("error"),
            checked_at=data.get("checked_at", _now()),
            from_cache=data.get("from_cache", False),
        )
