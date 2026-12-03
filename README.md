# Service Health Monitor

Checks production HTTP endpoints concurrently, tells availability apart from
performance, records every result, and returns an exit code a scheduler can act
on.

```bash
python main.py --config config/endpoints.json
```

Only `requests` is needed for the monitor itself. History goes to SQLite, which
is in the standard library. Redis and the HTTP API are optional.

## Setup

```bash
python -m venv .venv
.venv\Scripts\activate          # source .venv/bin/activate on Linux/macOS
pip install -r requirements.txt
```

Python 3.10+ (built on 3.12).

## Usage

```bash
python main.py                            # reads config/endpoints.json
python main.py --config config/demo.json
python main.py https://ecms.example.com/health https://cuboss.example.com/health
python main.py --timeout 3 --threshold-ms 800 --max-workers 20
python main.py --json                     # for another monitoring system
python main.py -v                         # add each endpoint's URL and check time
python main.py --history --period 7d      # stored history
```

`python main.py --help` lists everything. `python -m health_monitor` works too.

Config and flags layer up: defaults, then `.env`/environment, then the config
file, then command line flags.

## Configuration

```json
{
  "timeout": 5,
  "response_time_threshold_ms": 1000,
  "max_workers": 5,
  "endpoints": [
    { "name": "1Gov Workspace", "url": "https://workspace.example.com/health" },
    { "name": "ECMS",           "url": "https://ecms.example.com/health" }
  ]
}
```

An endpoint can be a plain URL string instead, and can override the defaults
when one service is legitimately slower than the rest:

```json
{ "name": "Reports", "url": "https://reports.example.com/health",
  "timeout_override": 15, "threshold_override": 5000, "enabled": true }
```

Environment variables (see `.env.example`): `HM_TIMEOUT_SECONDS`,
`HM_THRESHOLD_MS`, `HM_MAX_WORKERS`, `HM_LOG_FILE`, `HM_DB_PATH`,
`HM_STORE_HISTORY`, `HM_CACHE_ENABLED`, `REDIS_*`.

`config/demo.json` points at public test endpoints and produces one of every
status, which is handy for checking the output.

## Statuses

| Condition | Status |
|---|---|
| 2xx within the threshold | `HEALTHY` |
| 2xx over the threshold | `DEGRADED` |
| 3xx | `REDIRECTED` |
| 4xx / 5xx | `UNHEALTHY` |
| DNS, refused connection, TLS failure | `UNREACHABLE` |
| Timeout | `TIMEOUT` |

The status code decides availability; response time only downgrades a response
that was otherwise fine. Redirects are not followed, so a 3xx on a health
endpoint stays visible instead of being silently chased.

## Exit codes

| Code | Meaning |
|---|---|
| 0 | Everything healthy |
| 1 | Something degraded, unhealthy, unreachable or timed out |
| 2 | Configuration or execution error |

Exit 2 covers a missing or malformed config file, a bad URL or setting, nothing
to check, and an unwritable log file, each with a message on stderr.

A `REDIRECTED` endpoint does not fail the run, since the service answered. It
does show up as `WARNING` in the overall status, because a 3xx on a health
endpoint usually means a route is misconfigured.

```bash
*/5 * * * * cd /opt/health-monitor && python main.py || /usr/local/bin/alert.sh
```

## Output

```
=========================================================
            PRODUCTION SERVICE HEALTH MONITOR
=========================================================

Check Timestamp: 2026-12-03 00:29:02 UTC
Total Endpoints: 8
Timeout: 5 seconds
Response Threshold: 1000ms
Concurrent Workers: 5
Run Duration: 2842ms

---------------------------------------------------------
SERVICE               STATUS   RESPONSE TIME  RESULT
---------------------------------------------------------
Google (healthy)      200      512ms          HEALTHY
Httpbin 200 (healthy) 200      814ms          HEALTHY
Httpbin slow (degr... 200      2836ms         DEGRADED
Httpbin 301 (redir... 301      814ms          REDIRECTED
Httpbin 404 (unhea... 404      804ms          UNHEALTHY
Httpbin 503 (unhea... 503      798ms          UNHEALTHY
Slow API (timeout)    N/A      2015ms         TIMEOUT
    ERROR  Request timed out after 2.0s
Bad DNS (unreachable) N/A      42ms           UNREACHABLE
    ERROR  Connection error: Failed to resolve 'this-domain-does-not...
---------------------------------------------------------

SUMMARY
---------------------------------------------------------
Total Monitored:    8
Healthy:            2
Degraded:           1
Redirected:         1
Unhealthy:          2
Unreachable:        1
Timed Out:          1

OVERALL STATUS: CRITICAL

=========================================================
```

Eight endpoints, one of them blocking for nearly three seconds, finish in 2.8s:
a slow endpoint only delays itself.

Every run also appends JSON lines to `logs/health_monitor.log` (5 MB rotation,
five backups), one per endpoint plus a run summary:

```json
{"asctime": "2026-12-03 00:29:02,114", "levelname": "INFO", "message": "endpoint_check",
 "service": "ECMS", "url": "https://ecms.example.com/health", "status": "DEGRADED",
 "status_code": 200, "response_time_ms": 1450.2, "error": null}
```

## History

Each run is written to `data/health_monitor.db` (`--db` to move it, `--no-store`
to skip it).

```bash
python main.py --history --period 24h     # 30m, 24h, 7d, 2w or all
python main.py --history --service https://ecms.example.com/health --json
```

```
---------------------------------------------------------
ECMS
    https://ecms.example.com/health
---------------------------------------------------------
  Total Checks:           288
  Successful Checks:      284
  Failures:               4
  Availability:           98.61%
  Failure Frequency:      1.39%
  Avg Response Time:      430ms
  Max Response Time:      1500ms
  Degraded Checks:        12
  Current Status:         HEALTHY
  Last Check:             2026-12-03 00:29:02 UTC
```

Availability is successful checks over total checks, where successful means the
service answered: healthy, degraded or redirected. Failure frequency is the same
sum for unhealthy, unreachable and timed out. Response times only count checks
that got an HTTP response, otherwise a 5 second timeout would drag the average
up and hide real latency.

Two tables, `endpoints` and `check_results`, indexed on `(endpoint_id,
checked_at DESC)`. `check_results` is append only.
`health_monitor/storage/postgres_store.py` has the Postgres DDL for the day one
database serves several monitors.

## HTTP API (optional)

`api.py` puts the same monitor behind Flask, with the endpoint list in Redis.
Needs `Flask` and `redis`.

```bash
python api.py                     # :8000
python scripts/seed_endpoints.py  # load config/endpoints.json into Redis
```

`GET /healthz`, `POST|GET|DELETE /endpoints`, `GET /check` (200 healthy, 503
otherwise), `GET /history?url=`, `GET /stats?period=24h`.

The Redis cache (`--cache`, or `/check?cache=true`) serves a recent result
instead of re-checking, which keeps frequent report requests off the monitored
services. If Redis is not answering the run carries on without it.

## Layout

```
main.py                  CLI entry point
api.py                   optional Flask API
config/                  endpoints.json, demo.json
health_monitor/
    cli.py               arguments, run modes, exit codes
    config.py            config file parsing and validation
    settings.py          defaults, env, file and flag layering
    models.py            Endpoint, CheckResult, HealthStatus
    checker.py           one GET and its classification
    monitor.py           the thread pool
    report.py            report, summary, JSON, logging
    cache.py             optional Redis cache
    factory.py           builds clients and stores
    storage/             sqlite (history), redis (endpoints), postgres notes
tests/
```

## Tests

```bash
pytest
```

HTTP is stubbed with a fake session and Redis with `fakeredis`, so nothing needs
a network or a running service. The suite covers the status matrix, config
precedence and validation errors, the exit codes, the concurrency guarantee,
report rendering, the availability and latency maths, and the CLI end to end.
