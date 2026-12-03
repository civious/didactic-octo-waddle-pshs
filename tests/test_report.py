import json

import pytest

from health_monitor.models import CheckResult, HealthStatus
from health_monitor.report import (
    NAME_W,
    RunReport,
    build_summary,
    exit_code_for,
    format_report,
    overall_status,
)


def result(status, code=200, ms=100.0, url="https://svc.test", name="Svc", error=None):
    return CheckResult(url=url, name=name, status=status, status_code=code,
                       response_time_ms=ms, error=error)


RUN = [
    result(HealthStatus.HEALTHY, 200, 120, "https://a.test", "1Gov Workspace"),
    result(HealthStatus.DEGRADED, 200, 1450, "https://b.test", "ECMS"),
    result(HealthStatus.UNHEALTHY, 503, 320, "https://c.test", "CuBOSS"),
    result(HealthStatus.TIMEOUT, None, 5000, "https://d.test", "GovOTP",
           error="Request timed out after 5s"),
]


def test_summary_counts():
    assert build_summary(RUN) == {
        "total": 4, "healthy": 1, "degraded": 1, "redirected": 0,
        "unhealthy": 1, "unreachable": 0, "timeout": 1,
    }


def test_healthy_run_exits_zero():
    assert exit_code_for([result(HealthStatus.HEALTHY)]) == 0


@pytest.mark.parametrize("status", [
    HealthStatus.DEGRADED,
    HealthStatus.UNHEALTHY,
    HealthStatus.UNREACHABLE,
    HealthStatus.TIMEOUT,
])
def test_degraded_or_worse_exits_one(status):
    assert exit_code_for([result(HealthStatus.HEALTHY), result(status)]) == 1


def test_a_redirect_warns_but_does_not_fail_the_run():
    results = [result(HealthStatus.HEALTHY), result(HealthStatus.REDIRECTED, 301)]
    assert exit_code_for(results) == 0
    assert overall_status(results) == "WARNING"


@pytest.mark.parametrize("statuses, expected", [
    ([HealthStatus.HEALTHY], "HEALTHY"),
    ([HealthStatus.HEALTHY, HealthStatus.DEGRADED], "WARNING"),
    ([HealthStatus.DEGRADED, HealthStatus.TIMEOUT], "CRITICAL"),
    ([], "UNKNOWN"),
])
def test_overall_status(statuses, expected):
    assert overall_status([result(s) for s in statuses]) == expected


def test_report_shows_everything_it_should(settings):
    text = "\n".join(format_report(RunReport(RUN, settings, duration_ms=1500.0), verbose=True))

    assert "PRODUCTION SERVICE HEALTH MONITOR" in text
    assert "Check Timestamp:" in text
    assert "Total Endpoints: 4" in text
    assert "Timeout: 5 seconds" in text
    assert "Response Threshold: 1000ms" in text
    assert "Concurrent Workers: 5" in text

    for name in ("1Gov Workspace", "ECMS", "CuBOSS", "GovOTP"):
        assert name in text
    assert "503" in text and "N/A" in text
    assert "120ms" in text and "1450ms" in text
    for status in ("HEALTHY", "DEGRADED", "UNHEALTHY", "TIMEOUT"):
        assert status in text
    assert "https://d.test" in text
    assert "Request timed out after 5s" in text
    assert "Timed Out:" in text
    assert "OVERALL STATUS: CRITICAL" in text

    text.encode("ascii")  # must stay printable on a Windows console


def test_urls_only_show_with_verbose(settings):
    text = "\n".join(format_report(RunReport(RUN, settings)))
    assert "https://a.test" not in text
    assert "Request timed out after 5s" in text   # errors always show


def test_long_names_are_cut_not_wrapped(settings):
    name = "A Very Long Enterprise Service Name That Overflows"
    lines = format_report(RunReport([result(HealthStatus.HEALTHY, name=name)], settings))
    rows = [l for l in lines if l.startswith("A Very Long")]

    assert len(rows) == 1
    assert rows[0][:NAME_W].strip().endswith("...")
    assert rows[0].rstrip().endswith("HEALTHY")


def test_json_payload(settings):
    payload = RunReport(RUN, settings, duration_ms=1500.0).to_dict()

    assert payload["overall_status"] == "CRITICAL"
    assert payload["exit_code"] == 1
    assert payload["summary"]["timeout"] == 1
    assert payload["configuration"]["timeout_seconds"] == 5.0
    assert len(payload["results"]) == 4
    json.dumps(payload)   # has to be serialisable
