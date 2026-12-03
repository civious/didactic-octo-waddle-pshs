"""Command line interface.

Exit codes: 0 all healthy, 1 something degraded or worse, 2 config/run error.
"""

from __future__ import annotations

import argparse
import json
import sys
import time
from pathlib import Path
from typing import List, Optional, Sequence

from .config import DEFAULT_CONFIG_PATH, load_config_file, parse_endpoint, parse_period, resolve_config_path
from .errors import MonitorError, ConfigError
from .factory import make_cache, make_redis, make_repository, make_store
from .models import Endpoint, utcnow
from .monitor import run_checks
from .report import (
    EXIT_ERROR,
    RunReport,
    format_history,
    format_report,
    get_logger,
    log_results,
    write_lines,
)
from .settings import Settings, load_settings


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="service-health-monitor",
        description="Check the health of production HTTP endpoints.",
        epilog="Exit codes: 0 all healthy, 1 degraded/unhealthy/unreachable/timeout, 2 error.",
    )

    parser.add_argument("urls", nargs="*", metavar="URL", help="endpoints to check")
    parser.add_argument("-u", "--url", action="append", dest="url_flags", metavar="URL",
                        help="endpoint to check, repeatable")
    parser.add_argument("-c", "--config", metavar="PATH",
                        help=f"JSON config file (default: {DEFAULT_CONFIG_PATH} if present)")
    parser.add_argument("--from-redis", action="store_true",
                        help="also check endpoints registered through the API")

    parser.add_argument("-t", "--timeout", type=float, metavar="SECONDS",
                        help="request timeout, default 5")
    parser.add_argument("--threshold-ms", type=float, metavar="MS",
                        help="response time that marks a healthy service degraded, default 1000")
    parser.add_argument("-w", "--max-workers", type=int, metavar="N",
                        help="concurrent workers, default 10")

    parser.add_argument("--json", action="store_true", help="emit JSON instead of the report")
    parser.add_argument("-v", "--verbose", action="store_true",
                        help="show each endpoint's URL and check time")
    parser.add_argument("--log-file", metavar="PATH", help="JSON log file")

    parser.add_argument("--history", action="store_true", help="report stored history instead")
    parser.add_argument("--period", default="24h", metavar="P", help="history window, e.g. 24h, 7d, all")
    parser.add_argument("--service", metavar="URL", help="limit --history to one endpoint")
    parser.add_argument("--db", dest="db_path", metavar="PATH", help="SQLite history database")
    parser.add_argument("--no-store", action="store_true", help="do not record this run")

    parser.add_argument("--cache", action="store_true", help="use the Redis result cache")
    parser.add_argument("--no-cache", action="store_true", help="ignore the Redis result cache")
    return parser


def overrides_from_args(args: argparse.Namespace) -> dict:
    overrides = {
        "timeout_seconds": args.timeout,
        "response_time_threshold_ms": args.threshold_ms,
        "max_workers": args.max_workers,
        "log_file": args.log_file,
        "db_path": args.db_path,
    }
    if args.no_store:
        overrides["store_history"] = False
    if args.cache:
        overrides["cache_enabled"] = True
    if args.no_cache:
        overrides["cache_enabled"] = False
    return overrides


def collect_endpoints(args: argparse.Namespace):
    """Endpoints and config overrides. URLs on the command line skip the default file."""
    cli_urls = [*(args.urls or []), *(args.url_flags or [])]
    config_path = resolve_config_path(args.config) if (args.config or not cli_urls) else None

    endpoints, overrides = [], {}
    if config_path is not None:
        endpoints, overrides = load_config_file(config_path)

    seen = {e.url for e in endpoints}
    for url in cli_urls:
        endpoint = parse_endpoint(url, "command line")
        if endpoint.url not in seen:
            seen.add(endpoint.url)
            endpoints.append(endpoint)

    return endpoints, overrides


def redis_endpoints(settings: Settings, known: List[Endpoint]) -> List[Endpoint]:
    repo = make_repository(settings, make_redis(settings))
    try:
        stored = repo.list()
    except Exception as exc:
        raise ConfigError(
            f"--from-redis needs Redis at {settings.redis_host}:{settings.redis_port} ({exc})."
        ) from None

    urls = {e.url for e in known}
    return [e for e in stored if e.url not in urls]


def run_check(args: argparse.Namespace, settings: Settings, endpoints: List[Endpoint]) -> int:
    if args.from_redis:
        endpoints = endpoints + redis_endpoints(settings, endpoints)

    if not endpoints:
        raise ConfigError(
            f"Nothing to check. Pass URLs, use --config PATH, or create {DEFAULT_CONFIG_PATH}."
        )
    if not any(e.enabled for e in endpoints):
        raise ConfigError("Every configured endpoint is disabled.")

    try:
        logger = get_logger(settings.log_file)
    except OSError as exc:
        raise ConfigError(f"Cannot write the log file {settings.log_file}: {exc}") from None

    cache = make_cache(settings)
    if settings.cache_enabled and cache is None:
        print(
            f"[warn] Redis cache not available at {settings.redis_host}:{settings.redis_port}, "
            "checking every endpoint directly.",
            file=sys.stderr,
        )

    started = utcnow()
    clock = time.perf_counter()
    results = run_checks(endpoints, settings, cache)
    report = RunReport(results, settings, started, round((time.perf_counter() - clock) * 1000, 2))

    log_results(logger, report)

    store = make_store(settings)
    if store is not None:
        store.save(results)

    if args.json:
        write_lines([json.dumps(report.to_dict(), indent=2)])
    else:
        write_lines(format_report(report, verbose=args.verbose))

    return report.exit_code


def run_history(args: argparse.Namespace, settings: Settings) -> int:
    period = parse_period(args.period)
    since = utcnow() - period if period else None
    label = f"last {args.period}" if period else "all time"

    store = make_store(settings)
    if store is None:
        raise ConfigError("History is switched off, so there is nothing to report.")

    stats = store.stats_all(since, urls=[args.service] if args.service else None)

    if args.json:
        payload = {"period": label, "services": [s.to_dict() for s in stats]}
        write_lines([json.dumps(payload, indent=2)])
    else:
        write_lines(format_history(stats, label))
    return 0


def main(argv: Optional[Sequence[str]] = None) -> int:
    args = build_parser().parse_args(argv)
    try:
        if args.history:
            return run_history(args, load_settings(overrides_from_args(args)))

        endpoints, file_overrides = collect_endpoints(args)
        settings = load_settings(file_overrides, overrides_from_args(args))
        return run_check(args, settings, endpoints)

    except MonitorError as exc:
        print(f"[error] {exc}", file=sys.stderr)
        return EXIT_ERROR
    except KeyboardInterrupt:
        print("[error] Interrupted.", file=sys.stderr)
        return EXIT_ERROR
    except Exception as exc:
        # A monitor should report a problem, not dump a traceback at whatever is
        # calling it.
        print(f"[error] Monitoring failed: {exc}", file=sys.stderr)
        return EXIT_ERROR


if __name__ == "__main__":
    sys.exit(main())
