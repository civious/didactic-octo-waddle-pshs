import json

import pytest

from health_monitor.config import load_config_file, parse_endpoint, parse_endpoints, parse_period
from health_monitor.errors import ConfigError
from health_monitor.settings import load_settings

SAMPLE = {
    "timeout": 5,
    "response_time_threshold_ms": 1000,
    "max_workers": 5,
    "endpoints": [
        {"name": "1Gov Workspace", "url": "https://workspace.example.com/health"},
        {"name": "ECMS", "url": "https://ecms.example.com/health"},
    ],
}


def write(tmp_path, payload):
    path = tmp_path / "endpoints.json"
    path.write_text(json.dumps(payload), encoding="utf-8")
    return path


def test_loads_endpoints_and_settings(tmp_path):
    endpoints, overrides = load_config_file(write(tmp_path, SAMPLE))

    assert [e.name for e in endpoints] == ["1Gov Workspace", "ECMS"]
    assert endpoints[0].url == "https://workspace.example.com/health"
    assert overrides == {
        "timeout_seconds": 5.0,
        "response_time_threshold_ms": 1000.0,
        "max_workers": 5,
    }


def test_command_line_beats_the_config_file(tmp_path):
    _, overrides = load_config_file(write(tmp_path, SAMPLE))
    settings = load_settings(overrides, {"timeout_seconds": 1.5, "max_workers": None})

    assert settings.timeout_seconds == 1.5   # flag wins
    assert settings.max_workers == 5         # None ignored, config kept


def test_defaults_apply_when_the_config_says_nothing(tmp_path):
    _, overrides = load_config_file(write(tmp_path, {"endpoints": ["https://a.test"]}))
    settings = load_settings(overrides)

    assert settings.timeout_seconds == 5.0
    assert settings.response_time_threshold_ms == 1000.0


def test_plain_urls_and_per_endpoint_overrides(tmp_path):
    payload = {
        "endpoints": [
            "https://plain.test",
            {"url": "https://tuned.test", "timeout_override": 2, "threshold_override": 250},
            {"url": "https://off.test", "enabled": False},
        ]
    }
    endpoints, _ = load_config_file(write(tmp_path, payload))

    assert endpoints[0].name is None
    assert endpoints[1].timeout_override == 2.0
    assert endpoints[1].threshold_override == 250.0
    assert endpoints[2].enabled is False


def test_duplicate_urls_are_dropped_in_order():
    endpoints = parse_endpoints(["https://b.test", "https://a.test", "https://b.test"])
    assert [e.url for e in endpoints] == ["https://b.test", "https://a.test"]


@pytest.mark.parametrize("item", ["not-a-url", "ftp://files.test", {"url": ""}, 42, None])
def test_bad_endpoints_are_rejected(item):
    with pytest.raises(ConfigError):
        parse_endpoint(item)


def test_missing_file(tmp_path):
    with pytest.raises(ConfigError, match="not found"):
        load_config_file(tmp_path / "nope.json")


def test_broken_json_reports_where(tmp_path):
    path = tmp_path / "bad.json"
    path.write_text('{"endpoints": [', encoding="utf-8")
    with pytest.raises(ConfigError, match="not valid JSON"):
        load_config_file(path)


def test_non_numeric_timeout(tmp_path):
    with pytest.raises(ConfigError, match="timeout"):
        load_config_file(write(tmp_path, {"timeout": "soon", "endpoints": []}))


@pytest.mark.parametrize("text, seconds", [("30s", 30), ("15m", 900), ("24h", 86400), ("7d", 604800)])
def test_periods(text, seconds):
    assert parse_period(text).total_seconds() == seconds


def test_period_all_means_no_limit():
    assert parse_period("all") is None


@pytest.mark.parametrize("text", ["24", "later", "1y"])
def test_bad_periods(text):
    with pytest.raises(ConfigError):
        parse_period(text)
