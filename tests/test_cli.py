import json

import pytest
import requests

from health_monitor.cli import main


@pytest.fixture
def run(tmp_path, fake_http):
    """Run the CLI against stubbed HTTP, with log and database in tmp_path."""
    log_file = tmp_path / "monitor.log"
    db_file = tmp_path / "history.db"

    def call(*args, store=False):
        argv = [*args, "--log-file", str(log_file)]
        argv += ["--db", str(db_file)] if store else ["--no-store"]
        return main(argv)

    call.log_file = log_file
    call.db_file = db_file
    call.routes = fake_http
    return call


def config_file(tmp_path, payload):
    path = tmp_path / "cfg.json"
    path.write_text(json.dumps(payload), encoding="utf-8")
    return str(path)


def test_healthy_run_exits_zero(run):
    run.routes["https://ok.test"] = 200
    assert run("https://ok.test") == 0


def test_degraded_exits_one(run):
    run.routes["https://slow.test"] = {"code": 200, "delay_s": 0.05}
    assert run("https://slow.test", "--threshold-ms", "10") == 1


@pytest.mark.parametrize("behaviour", [
    503,
    requests.exceptions.ConnectionError("refused"),
])
def test_failures_exit_one(run, behaviour):
    run.routes["https://bad.test"] = behaviour
    assert run("https://bad.test") == 1


def test_timeout_exits_one(run):
    run.routes["https://hang.test"] = {"code": 200, "delay_s": 3}
    assert run("https://hang.test", "--timeout", "0.2") == 1


def test_a_redirect_alone_exits_zero(run):
    run.routes["https://moved.test"] = 301
    assert run("https://moved.test") == 0


@pytest.mark.parametrize("args", [
    ("not-a-url",),
    ("https://ok.test", "--timeout", "0"),
    ("https://ok.test", "-w", "0"),
])
def test_bad_input_exits_two(run, args):
    assert run(*args) == 2


def test_missing_config_exits_two(run, tmp_path):
    assert run("--config", str(tmp_path / "absent.json")) == 2


def test_nothing_to_check_exits_two(run, tmp_path):
    assert run("--config", config_file(tmp_path, {"endpoints": []})) == 2
    disabled = {"endpoints": [{"url": "https://off.test", "enabled": False}]}
    assert run("--config", config_file(tmp_path, disabled)) == 2


def test_several_urls_from_the_command_line(run, capsys):
    run.routes.update({"https://a.test": 200, "https://b.test": 200})

    assert run("https://a.test", "-u", "https://b.test") == 0
    assert "Total Endpoints: 2" in capsys.readouterr().out


def test_config_file_supplies_names_and_settings(run, tmp_path, capsys):
    payload = {
        "timeout": 7,
        "response_time_threshold_ms": 250,
        "max_workers": 3,
        "endpoints": [{"name": "1Gov Workspace", "url": "https://workspace.test/health"}],
    }
    run.routes["https://workspace.test/health"] = 200

    assert run("--config", config_file(tmp_path, payload)) == 0
    out = capsys.readouterr().out
    assert "1Gov Workspace" in out
    assert "Timeout: 7 seconds" in out
    assert "Response Threshold: 250ms" in out
    assert "Concurrent Workers: 3" in out


def test_flags_override_the_config_file(run, tmp_path, capsys):
    payload = {"timeout": 7, "endpoints": ["https://a.test"]}
    run.routes["https://a.test"] = 200

    assert run("--config", config_file(tmp_path, payload), "--timeout", "2") == 0
    assert "Timeout: 2 seconds" in capsys.readouterr().out


def test_json_output(run, capsys):
    run.routes["https://bad.test"] = 500
    assert run("https://bad.test", "--json") == 1

    payload = json.loads(capsys.readouterr().out)
    assert payload["overall_status"] == "CRITICAL"
    assert payload["exit_code"] == 1
    assert payload["results"][0]["status_code"] == 500


def test_results_reach_the_log_file(run):
    run.routes["https://ok.test"] = 200
    run("https://ok.test")

    records = [json.loads(l) for l in run.log_file.read_text().splitlines() if l.strip()]
    summary = next(r for r in records if r["message"] == "run_summary")

    assert any(r["message"] == "endpoint_check" for r in records)
    assert summary["overall_status"] == "HEALTHY"
    assert summary["exit_code"] == 0


def test_history_is_recorded_and_reported(run, capsys):
    run.routes["https://tracked.test"] = 200
    run("https://tracked.test", store=True)
    capsys.readouterr()

    assert run("--history", "--period", "24h", store=True) == 0
    out = capsys.readouterr().out
    assert "HISTORICAL PERFORMANCE" in out
    assert "tracked.test" in out
    assert "100.00%" in out


def test_history_as_json_for_one_service(run, capsys):
    run.routes.update({"https://a.test": 503, "https://b.test": 200})
    run("https://a.test", "https://b.test", store=True)
    capsys.readouterr()

    assert run("--history", "--service", "https://a.test", "--json", store=True) == 0
    payload = json.loads(capsys.readouterr().out)
    service = payload["services"][0]

    assert [s["url"] for s in payload["services"]] == ["https://a.test"]
    assert service["availability_percent"] == 0.0
    assert service["failure_count"] == 1


def test_bad_period_exits_two(run):
    assert run("--history", "--period", "whenever", store=True) == 2


def test_no_store_writes_no_database(run):
    run.routes["https://ok.test"] = 200
    run("https://ok.test")
    assert not run.db_file.exists()
