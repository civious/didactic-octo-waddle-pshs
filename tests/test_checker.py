import pytest
import requests

from health_monitor.checker import check_endpoint, classify
from health_monitor.models import Endpoint, HealthStatus


@pytest.mark.parametrize(
    "code, elapsed_ms, expected",
    [
        (200, 120, HealthStatus.HEALTHY),
        (200, 1000, HealthStatus.HEALTHY),   # exactly on the threshold is fine
        (200, 1001, HealthStatus.DEGRADED),
        (301, 50, HealthStatus.REDIRECTED),
        (404, 50, HealthStatus.UNHEALTHY),
        (503, 320, HealthStatus.UNHEALTHY),
    ],
)
def test_classification(code, elapsed_ms, expected):
    assert classify(code, elapsed_ms, 1000) == expected


def test_slow_success_is_degraded_but_fast_error_is_not():
    assert classify(200, 2000, 1000) == HealthStatus.DEGRADED
    assert classify(503, 10, 1000) == HealthStatus.UNHEALTHY


def test_healthy_check_records_code_time_and_timestamp(fake_http):
    fake_http["https://ok.test/health"] = 200
    result = check_endpoint(Endpoint(url="https://ok.test/health", name="OK"), 5, 1000)

    assert result.status is HealthStatus.HEALTHY
    assert result.status_code == 200
    assert result.response_time_ms >= 0
    assert result.name == "OK"
    assert result.checked_at


def test_timeout(fake_http):
    fake_http["https://slow.test"] = requests.exceptions.ReadTimeout("too slow")
    result = check_endpoint(Endpoint(url="https://slow.test"), 2, 1000)

    assert result.status is HealthStatus.TIMEOUT
    assert result.status_code is None
    assert "timed out after 2s" in result.error


def test_connection_error(fake_http):
    fake_http["https://down.test"] = requests.exceptions.ConnectionError("refused")
    result = check_endpoint(Endpoint(url="https://down.test"), 5, 1000)

    assert result.status is HealthStatus.UNREACHABLE
    assert "Connection error" in result.error


def test_threshold_override(fake_http):
    fake_http["https://slowish.test"] = {"code": 200, "delay_s": 0.05}
    endpoint = Endpoint(url="https://slowish.test", threshold_override=10)
    assert check_endpoint(endpoint, 5, 5000).status is HealthStatus.DEGRADED


def test_zero_threshold_override_is_not_mistaken_for_unset(fake_http):
    fake_http["https://any.test"] = 200
    endpoint = Endpoint(url="https://any.test", threshold_override=0)
    assert check_endpoint(endpoint, 5, 1000).status is HealthStatus.DEGRADED


def test_name_defaults_to_the_host(fake_http):
    fake_http["https://api.example.com/health"] = 200
    result = check_endpoint(Endpoint(url="https://api.example.com/health"), 5, 1000)
    assert result.display_name == "api.example.com"
