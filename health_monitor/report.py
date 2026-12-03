"""Console report, summary, JSON output and logging.

The report is ASCII only so it looks the same on a Windows console as it does
in a UTF-8 terminal.
"""

from __future__ import annotations

import json
import logging
import os
import sys
from collections import Counter
from dataclasses import dataclass, field
from datetime import datetime
from logging.handlers import RotatingFileHandler
from typing import List, Optional, Sequence

try:
    from pythonjsonlogger.json import JsonFormatter
except ImportError:  # python-json-logger 2.x
    from pythonjsonlogger.jsonlogger import JsonFormatter

from .models import FAILED, NOT_OK, CheckResult, HealthStatus, utcnow
from .settings import Settings

WIDTH = 57
NAME_W, CODE_W, TIME_W = 22, 9, 15
TIME_FORMAT = "%Y-%m-%d %H:%M:%S"

EXIT_OK = 0
EXIT_UNHEALTHY = 1
EXIT_ERROR = 2


def build_summary(results: Sequence[CheckResult]) -> dict:
    counts = Counter(r.status for r in results)
    return {
        "total": len(results),
        "healthy": counts[HealthStatus.HEALTHY],
        "degraded": counts[HealthStatus.DEGRADED],
        "redirected": counts[HealthStatus.REDIRECTED],
        "unhealthy": counts[HealthStatus.UNHEALTHY],
        "unreachable": counts[HealthStatus.UNREACHABLE],
        "timeout": counts[HealthStatus.TIMEOUT],
    }


def overall_status(results: Sequence[CheckResult]) -> str:
    if not results:
        return "UNKNOWN"
    statuses = {r.status for r in results}
    if statuses & FAILED:
        return "CRITICAL"
    if statuses & {HealthStatus.DEGRADED, HealthStatus.REDIRECTED}:
        return "WARNING"
    return "HEALTHY"


def exit_code_for(results: Sequence[CheckResult]) -> int:
    """0 if everything is healthy, 1 once anything is degraded or worse.

    A 3xx does not fail the run: the service answered. It shows up as WARNING.
    """
    return EXIT_UNHEALTHY if any(r.status in NOT_OK for r in results) else EXIT_OK


def _ms(value: Optional[float]) -> str:
    return "-" if value is None else f"{value:.0f}ms"


def _code(value: Optional[int]) -> str:
    return "N/A" if value is None else str(value)


def _cut(text: str, width: int) -> str:
    text = " ".join(str(text).split())
    return text if len(text) <= width else text[: width - 3] + "..."


def _clock(iso: str, with_date: bool = False) -> str:
    try:
        parsed = datetime.fromisoformat(iso)
    except (TypeError, ValueError):
        return str(iso)
    return parsed.strftime(TIME_FORMAT if with_date else "%H:%M:%S")


@dataclass
class RunReport:
    results: List[CheckResult]
    settings: Settings
    started_at: datetime = field(default_factory=utcnow)
    duration_ms: Optional[float] = None

    @property
    def summary(self) -> dict:
        return build_summary(self.results)

    @property
    def overall_status(self) -> str:
        return overall_status(self.results)

    @property
    def exit_code(self) -> int:
        return exit_code_for(self.results)

    def to_dict(self) -> dict:
        return {
            "check_timestamp": self.started_at.isoformat(),
            "duration_ms": self.duration_ms,
            "configuration": {
                "timeout_seconds": self.settings.timeout_seconds,
                "response_time_threshold_ms": self.settings.response_time_threshold_ms,
                "max_workers": self.settings.max_workers,
            },
            "overall_status": self.overall_status,
            "exit_code": self.exit_code,
            "summary": self.summary,
            "results": [r.to_dict() for r in self.results],
        }


def format_report(report: RunReport, verbose: bool = False) -> List[str]:
    settings, results = report.settings, report.results
    rule = "-" * WIDTH

    lines = [
        "=" * WIDTH,
        "PRODUCTION SERVICE HEALTH MONITOR".center(WIDTH),
        "=" * WIDTH,
        "",
        f"Check Timestamp: {report.started_at.strftime(TIME_FORMAT)} UTC",
        f"Total Endpoints: {len(results)}",
        f"Timeout: {settings.timeout_seconds:g} seconds",
        f"Response Threshold: {settings.response_time_threshold_ms:g}ms",
        f"Concurrent Workers: {settings.max_workers}",
    ]
    if report.duration_ms is not None:
        lines.append(f"Run Duration: {report.duration_ms:.0f}ms")

    lines += [
        "",
        rule,
        f"{'SERVICE':<{NAME_W}}{'STATUS':<{CODE_W}}{'RESPONSE TIME':<{TIME_W}}RESULT",
        rule,
    ]

    for r in results:
        lines.append(
            f"{_cut(r.display_name, NAME_W - 1):<{NAME_W}}"
            f"{_code(r.status_code):<{CODE_W}}"
            f"{_ms(r.response_time_ms):<{TIME_W}}"
            f"{r.status.value}"
        )
        if verbose:
            cached = "  [cached]" if r.from_cache else ""
            lines.append(f"    {r.url}  (checked {_clock(r.checked_at)} UTC){cached}")
        if r.error:
            lines.append(f"    ERROR  {_cut(r.error, 100)}")

    if not results:
        lines.append("(nothing to check)")

    summary = report.summary
    lines += [
        rule,
        "",
        "SUMMARY",
        rule,
        f"{'Total Monitored:':<20}{summary['total']}",
        f"{'Healthy:':<20}{summary['healthy']}",
        f"{'Degraded:':<20}{summary['degraded']}",
        f"{'Redirected:':<20}{summary['redirected']}",
        f"{'Unhealthy:':<20}{summary['unhealthy']}",
        f"{'Unreachable:':<20}{summary['unreachable']}",
        f"{'Timed Out:':<20}{summary['timeout']}",
        "",
        f"OVERALL STATUS: {report.overall_status}",
        "",
        "=" * WIDTH,
    ]
    return lines


def format_history(stats: Sequence, period_label: str) -> List[str]:
    rule = "-" * WIDTH
    lines = [
        "=" * WIDTH,
        "SERVICE HEALTH - HISTORICAL PERFORMANCE".center(WIDTH),
        "=" * WIDTH,
        "",
        f"Reporting Period: {period_label}",
        f"Services Tracked: {len(stats)}",
        "",
    ]

    if not stats:
        lines += ["No history yet. Run a check first.", "=" * WIDTH]
        return lines

    for s in stats:
        lines += [
            rule,
            _cut(s.name, WIDTH),
            f"    {s.url}",
            rule,
            f"{'  Total Checks:':<26}{s.total_checks}",
            f"{'  Successful Checks:':<26}{s.successful_checks}",
            f"{'  Failures:':<26}{s.failure_count}",
            f"{'  Availability:':<26}{s.availability_percent:.2f}%",
            f"{'  Failure Frequency:':<26}{s.failure_frequency_percent:.2f}%",
            f"{'  Avg Response Time:':<26}{_ms(s.avg_response_time_ms)}",
            f"{'  Max Response Time:':<26}{_ms(s.max_response_time_ms)}",
            f"{'  Degraded Checks:':<26}{s.degraded_count}",
            f"{'  Current Status:':<26}{s.current_status or 'UNKNOWN'}",
            f"{'  Last Check:':<26}{_clock(s.last_check_at, with_date=True)} UTC",
            "",
        ]

    lines.append("=" * WIDTH)
    return lines


def write_lines(lines: Sequence[str], stream=None) -> None:
    stream = stream or sys.stdout
    text = "\n".join(lines)
    try:
        print(text, file=stream)
    except UnicodeEncodeError:
        encoding = getattr(stream, "encoding", None) or "ascii"
        print(text.encode(encoding, "replace").decode(encoding), file=stream)


def get_logger(log_file: str) -> logging.Logger:
    """JSON logger writing to a rotating file."""
    logger = logging.getLogger("health_monitor")
    logger.setLevel(logging.INFO)
    logger.propagate = False

    path = os.path.abspath(log_file)
    for handler in logger.handlers:
        if os.path.abspath(getattr(handler, "baseFilename", "")) == path:
            return logger

    if os.path.dirname(path):
        os.makedirs(os.path.dirname(path), exist_ok=True)
    handler = RotatingFileHandler(path, maxBytes=5_000_000, backupCount=5, encoding="utf-8")
    handler.setFormatter(JsonFormatter("%(asctime)s %(levelname)s %(name)s %(message)s"))
    logger.addHandler(handler)
    return logger


def log_results(logger: logging.Logger, report: RunReport) -> None:
    for r in report.results:
        logger.info(
            "endpoint_check",
            extra={
                "service": r.display_name,
                "url": r.url,
                "status": r.status.value,
                "status_code": r.status_code,
                "response_time_ms": r.response_time_ms,
                "error": r.error,
                "checked_at": r.checked_at,
            },
        )
    logger.info(
        "run_summary",
        extra={
            "summary": report.summary,
            "overall_status": report.overall_status,
            "exit_code": report.exit_code,
            "duration_ms": report.duration_ms,
        },
    )
