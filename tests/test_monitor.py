from dataclasses import replace

import requests

from health_monitor.models import CheckResult, Endpoint, HealthStatus
from health_monitor.monitor import run_checks, worker_count


def test_checks_run_in_parallel(fake_http, settings):
    # Four endpoints that each block for 0.4s must not add up to 1.6s.
    urls = [f"https://slow{i}.test" for i in range(4)]
    for url in urls:
        fake_http[url] = {"code": 200, "delay_s": 0.4}

    import time
    start = time.perf_counter()
    results = run_checks([Endpoint(url=u) for u in urls], replace(settings, max_workers=4))
    elapsed_ms = (time.perf_counter() - start) * 1000

    assert len(results) == 4
    assert all(r.status is HealthStatus.HEALTHY for r in results)
    assert elapsed_ms < 1200, f"checks look serialised ({elapsed_ms:.0f}ms)"


def test_a_hanging_endpoint_does_not_hold_up_the_others(fake_http, settings):
    fake_http["https://hang.test"] = {"code": 200, "delay_s": 5}
    fake_http["https://fast.test"] = 200

    results = run_checks(
        [Endpoint(url="https://hang.test"), Endpoint(url="https://fast.test")],
        replace(settings, timeout_seconds=0.3),
    )
    by_url = {r.url: r.status for r in results}

    assert by_url["https://hang.test"] is HealthStatus.TIMEOUT
    assert by_url["https://fast.test"] is HealthStatus.HEALTHY


def test_results_come_back_in_configured_order(fake_http, settings):
    fake_http["https://first.test"] = {"code": 200, "delay_s": 0.3}
    fake_http["https://second.test"] = 200

    results = run_checks(
        [Endpoint(url="https://first.test"), Endpoint(url="https://second.test")], settings
    )
    assert [r.url for r in results] == ["https://first.test", "https://second.test"]


def test_disabled_endpoints_are_skipped(fake_http, settings):
    fake_http["https://on.test"] = 200
    endpoints = [Endpoint(url="https://on.test"), Endpoint(url="https://off.test", enabled=False)]

    assert [r.url for r in run_checks(endpoints, settings)] == ["https://on.test"]
    assert run_checks([], settings) == []


def test_worker_count_is_capped_by_endpoints(settings):
    assert worker_count(replace(settings, max_workers=10), 3) == 3
    assert worker_count(replace(settings, max_workers=2), 9) == 2
    assert worker_count(settings, 0) == 1


def test_a_cache_hit_skips_the_request(fake_http, settings):
    class Cache:
        def get(self, url):
            return CheckResult(url=url, status=HealthStatus.HEALTHY, status_code=200)

        def set(self, result):
            pass

    fake_http["https://cached.test"] = requests.exceptions.ConnectionError("should not be called")
    results = run_checks([Endpoint(url="https://cached.test")], settings, Cache())
    assert results[0].status is HealthStatus.HEALTHY


def test_a_broken_cache_does_not_break_the_run(fake_http, settings):
    class Cache:
        def get(self, url):
            raise RuntimeError("cache down")

        def set(self, result):
            raise RuntimeError("cache down")

    fake_http["https://svc.test"] = 200
    results = run_checks([Endpoint(url="https://svc.test")], settings, Cache())
    assert results[0].status is HealthStatus.HEALTHY


def test_an_unexpected_worker_error_still_produces_a_result(monkeypatch, settings):
    from health_monitor import monitor

    monkeypatch.setattr(monitor, "check_endpoint", lambda *a, **k: 1 / 0)
    results = run_checks([Endpoint(url="https://svc.test")], settings)

    assert results[0].status is HealthStatus.UNREACHABLE
    assert "Check failed unexpectedly" in results[0].error
