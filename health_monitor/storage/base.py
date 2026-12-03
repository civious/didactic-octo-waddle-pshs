"""Storage interfaces and the aggregate returned by history queries."""

from __future__ import annotations

from abc import ABC, abstractmethod
from dataclasses import asdict, dataclass, field
from datetime import datetime
from typing import Dict, List, Optional

from ..models import CheckResult, Endpoint


class EndpointRepository(ABC):
    """Where the list of monitored endpoints lives."""

    @abstractmethod
    def add(self, endpoints: List[Endpoint]) -> None: ...

    @abstractmethod
    def list(self) -> List[Endpoint]: ...

    @abstractmethod
    def get(self, url: str) -> Optional[Endpoint]: ...

    @abstractmethod
    def remove(self, url: str) -> bool: ...

    @abstractmethod
    def count(self) -> int: ...


@dataclass
class EndpointStats:
    """How one endpoint behaved over a reporting period.

    availability = successful checks / total checks * 100, where successful
    means the service answered (healthy, degraded or redirected). Response time
    figures only cover checks that got an HTTP response, so a timeout does not
    drag the average up.
    """

    url: str
    name: str
    total_checks: int = 0
    successful_checks: int = 0
    failure_count: int = 0
    degraded_count: int = 0
    avg_response_time_ms: Optional[float] = None
    max_response_time_ms: Optional[float] = None
    min_response_time_ms: Optional[float] = None
    status_counts: Dict[str, int] = field(default_factory=dict)
    current_status: Optional[str] = None
    first_check_at: Optional[str] = None
    last_check_at: Optional[str] = None
    period_start: Optional[str] = None

    @property
    def availability_percent(self) -> float:
        if not self.total_checks:
            return 0.0
        return round(self.successful_checks / self.total_checks * 100, 2)

    @property
    def failure_frequency_percent(self) -> float:
        if not self.total_checks:
            return 0.0
        return round(self.failure_count / self.total_checks * 100, 2)

    def to_dict(self) -> dict:
        data = asdict(self)
        data["availability_percent"] = self.availability_percent
        data["failure_frequency_percent"] = self.failure_frequency_percent
        return data


class ResultStore(ABC):
    """Where check history lives."""

    @abstractmethod
    def save(self, results: List[CheckResult]) -> None: ...

    @abstractmethod
    def latest(self, url: str) -> Optional[CheckResult]: ...

    @abstractmethod
    def history(self, url: str, limit: int = 100) -> List[CheckResult]: ...

    @abstractmethod
    def stats(self, url: str, since: Optional[datetime] = None) -> Optional[EndpointStats]: ...

    @abstractmethod
    def stats_all(self, since: Optional[datetime] = None) -> List[EndpointStats]: ...
