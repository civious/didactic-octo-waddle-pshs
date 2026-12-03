from datetime import timedelta

import pytest

from health_monitor.models import CheckResult, HealthStatus, utcnow
from health_monitor.storage.sqlite_store import SQLiteResultStore

URL = "https://svc.test/health"


@pytest.fixture
def store(tmp_path):
    return SQLiteResultStore(str(tmp_path / "history.db"))


def result(status, code=200, ms=100.0, url=URL, name="Svc", at=None):
    return CheckResult(url=url, name=name, status=status, status_code=code,
                       response_time_ms=ms, checked_at=(at or utcnow()).isoformat())


# 6 checks: 4 answered (3 healthy, 1 degraded), 2 failed (a 503 and a timeout).
RUN = [
    result(HealthStatus.HEALTHY, ms=100.0),
    result(HealthStatus.HEALTHY, ms=200.0),
    result(HealthStatus.HEALTHY, ms=300.0),
    result(HealthStatus.DEGRADED, ms=1500.0),
    result(HealthStatus.UNHEALTHY, code=503, ms=50.0),
    result(HealthStatus.TIMEOUT, code=None, ms=5000.0),
]


def test_creates_its_own_database(tmp_path):
    path = tmp_path / "nested" / "history.db"
    store = SQLiteResultStore(str(path))

    assert path.exists()
    assert store.stats_all() == []


def test_saves_and_reads_back(store):
    store.save(RUN)
    history = store.history(URL)

    assert len(history) == 6
    assert history[0].checked_at >= history[-1].checked_at   # newest first
    assert len(store.history(URL, limit=2)) == 2
    store.save([])  # must not blow up


def test_latest_is_the_most_recent(store):
    store.save([result(HealthStatus.HEALTHY, at=utcnow() - timedelta(hours=2))])
    store.save([result(HealthStatus.UNHEALTHY, code=500)])

    assert store.latest(URL).status is HealthStatus.UNHEALTHY


def test_availability_and_failure_frequency(store):
    store.save(RUN)
    stats = store.stats(URL)

    assert stats.total_checks == 6
    assert stats.successful_checks == 4
    assert stats.failure_count == 2
    assert stats.degraded_count == 1
    assert stats.availability_percent == pytest.approx(66.67, abs=0.01)
    assert stats.failure_frequency_percent == pytest.approx(33.33, abs=0.01)
    assert stats.current_status == "TIMEOUT"
    assert stats.status_counts["HEALTHY"] == 3


def test_a_timeout_does_not_skew_response_times(store):
    store.save(RUN)
    stats = store.stats(URL)

    assert stats.avg_response_time_ms == pytest.approx(430.0)   # (100+200+300+1500+50)/5
    assert stats.max_response_time_ms == 1500.0                 # not the 5000ms timeout
    assert stats.min_response_time_ms == 50.0


def test_period_filtering(store):
    store.save([result(HealthStatus.UNHEALTHY, code=500, at=utcnow() - timedelta(days=3))])
    store.save([result(HealthStatus.HEALTHY)])

    assert store.stats(URL).availability_percent == 50.0

    recent = store.stats(URL, since=utcnow() - timedelta(hours=1))
    assert recent.total_checks == 1
    assert recent.availability_percent == 100.0


def test_unknown_endpoint_has_no_stats(store):
    store.save(RUN)
    assert store.stats("https://never-seen.test") is None


def test_stats_cover_every_endpoint(store):
    store.save([
        result(HealthStatus.HEALTHY, url="https://a.test", name="A"),
        result(HealthStatus.TIMEOUT, code=None, url="https://b.test", name="B"),
    ])
    stats = {s.url: s for s in store.stats_all()}

    assert stats["https://a.test"].availability_percent == 100.0
    assert stats["https://b.test"].availability_percent == 0.0


def test_the_name_sticks_when_a_later_check_omits_it(store):
    store.save([result(HealthStatus.HEALTHY, name="Payments API")])
    store.save([result(HealthStatus.HEALTHY, name=None)])

    assert store.stats(URL).name == "Payments API"
