"""Check history in SQLite.

Timestamps are stored as ISO-8601 UTC strings. They sort lexicographically, so
filtering by period is an indexed string comparison.
"""

from __future__ import annotations

import os
import sqlite3
import threading
from contextlib import contextmanager
from datetime import datetime, timezone
from typing import List, Optional

from ..errors import StorageError
from ..models import AVAILABLE, FAILED, CheckResult, HealthStatus, utcnow
from .base import EndpointStats, ResultStore

_AVAILABLE = tuple(sorted(s.value for s in AVAILABLE))
_FAILED = tuple(sorted(s.value for s in FAILED))

SCHEMA = """
CREATE TABLE IF NOT EXISTS endpoints (
    id         INTEGER PRIMARY KEY AUTOINCREMENT,
    url        TEXT    NOT NULL UNIQUE,
    name       TEXT,
    created_at TEXT    NOT NULL
);

CREATE TABLE IF NOT EXISTS check_results (
    id               INTEGER PRIMARY KEY AUTOINCREMENT,
    endpoint_id      INTEGER NOT NULL REFERENCES endpoints(id) ON DELETE CASCADE,
    status           TEXT    NOT NULL,
    status_code      INTEGER,
    response_time_ms REAL,
    error            TEXT,
    checked_at       TEXT    NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_results_endpoint_time
    ON check_results (endpoint_id, checked_at DESC);
CREATE INDEX IF NOT EXISTS idx_results_checked_at ON check_results (checked_at);
"""


def _iso(moment: datetime) -> str:
    if moment.tzinfo is None:
        moment = moment.replace(tzinfo=timezone.utc)
    return moment.astimezone(timezone.utc).isoformat()


def _marks(values) -> str:
    return ", ".join("?" for _ in values)


class SQLiteResultStore(ResultStore):
    def __init__(self, db_path: str):
        self.db_path = db_path
        self._lock = threading.Lock()
        directory = os.path.dirname(os.path.abspath(db_path))
        if directory:
            os.makedirs(directory, exist_ok=True)
        with self._lock, self._connect() as conn:
            conn.executescript(SCHEMA)

    @contextmanager
    def _connect(self):
        try:
            conn = sqlite3.connect(self.db_path, timeout=10.0)
        except sqlite3.Error as exc:
            raise StorageError(f"Could not open {self.db_path}: {exc}") from exc
        conn.row_factory = sqlite3.Row
        try:
            conn.execute("PRAGMA journal_mode=WAL")
            conn.execute("PRAGMA foreign_keys=ON")
            yield conn
            conn.commit()
        except sqlite3.Error as exc:
            conn.rollback()
            raise StorageError(f"Database error: {exc}") from exc
        finally:
            conn.close()

    def save(self, results: List[CheckResult]) -> None:
        if not results:
            return
        with self._lock, self._connect() as conn:
            for r in results:
                conn.execute(
                    """
                    INSERT INTO endpoints (url, name, created_at) VALUES (?, ?, ?)
                    ON CONFLICT(url) DO UPDATE SET name = COALESCE(excluded.name, endpoints.name)
                    """,
                    (r.url, r.name, _iso(utcnow())),
                )
                endpoint_id = conn.execute(
                    "SELECT id FROM endpoints WHERE url = ?", (r.url,)
                ).fetchone()["id"]
                conn.execute(
                    """
                    INSERT INTO check_results
                        (endpoint_id, status, status_code, response_time_ms, error, checked_at)
                    VALUES (?, ?, ?, ?, ?, ?)
                    """,
                    (
                        endpoint_id,
                        r.status.value,
                        r.status_code,
                        r.response_time_ms,
                        r.error,
                        r.checked_at,
                    ),
                )

    def latest(self, url: str) -> Optional[CheckResult]:
        found = self.history(url, limit=1)
        return found[0] if found else None

    def history(self, url: str, limit: int = 100) -> List[CheckResult]:
        with self._connect() as conn:
            rows = conn.execute(
                """
                SELECT e.url, e.name, r.status, r.status_code, r.response_time_ms,
                       r.error, r.checked_at
                FROM check_results r
                JOIN endpoints e ON e.id = r.endpoint_id
                WHERE e.url = ?
                ORDER BY r.checked_at DESC, r.id DESC
                LIMIT ?
                """,
                (url, max(1, int(limit))),
            ).fetchall()

        return [
            CheckResult(
                url=row["url"],
                name=row["name"],
                status=HealthStatus(row["status"]),
                status_code=row["status_code"],
                response_time_ms=row["response_time_ms"],
                error=row["error"],
                checked_at=row["checked_at"],
            )
            for row in rows
        ]

    def stats(self, url: str, since: Optional[datetime] = None) -> Optional[EndpointStats]:
        found = self.stats_all(since, urls=[url])
        return found[0] if found else None

    def stats_all(
        self, since: Optional[datetime] = None, urls: Optional[List[str]] = None
    ) -> List[EndpointStats]:
        filters, params = ["1=1"], []
        if since is not None:
            filters.append("r.checked_at >= ?")
            params.append(_iso(since))
        if urls:
            filters.append(f"e.url IN ({_marks(urls)})")
            params.extend(urls)
        where = " AND ".join(filters)

        totals_sql = f"""
            SELECT e.url AS url,
                   COALESCE(e.name, e.url) AS name,
                   COUNT(r.id) AS total_checks,
                   SUM(CASE WHEN r.status IN ({_marks(_AVAILABLE)}) THEN 1 ELSE 0 END) AS ok,
                   SUM(CASE WHEN r.status IN ({_marks(_FAILED)}) THEN 1 ELSE 0 END) AS failed,
                   SUM(CASE WHEN r.status = 'DEGRADED' THEN 1 ELSE 0 END) AS degraded,
                   AVG(CASE WHEN r.status_code IS NOT NULL THEN r.response_time_ms END) AS avg_ms,
                   MAX(CASE WHEN r.status_code IS NOT NULL THEN r.response_time_ms END) AS max_ms,
                   MIN(CASE WHEN r.status_code IS NOT NULL THEN r.response_time_ms END) AS min_ms,
                   MIN(r.checked_at) AS first_at,
                   MAX(r.checked_at) AS last_at
            FROM endpoints e
            JOIN check_results r ON r.endpoint_id = e.id
            WHERE {where}
            GROUP BY e.id
            ORDER BY name, e.url
        """

        breakdown_sql = f"""
            SELECT e.url AS url, r.status AS status, COUNT(*) AS hits
            FROM endpoints e
            JOIN check_results r ON r.endpoint_id = e.id
            WHERE {where}
            GROUP BY e.url, r.status
        """

        current_sql = f"""
            SELECT url, status FROM (
                SELECT e.url AS url, r.status AS status,
                       ROW_NUMBER() OVER (
                           PARTITION BY e.id ORDER BY r.checked_at DESC, r.id DESC
                       ) AS rn
                FROM endpoints e
                JOIN check_results r ON r.endpoint_id = e.id
                WHERE {where}
            ) WHERE rn = 1
        """

        with self._connect() as conn:
            totals = conn.execute(totals_sql, [*_AVAILABLE, *_FAILED, *params]).fetchall()
            breakdown_rows = conn.execute(breakdown_sql, params).fetchall()
            current_rows = conn.execute(current_sql, params).fetchall()

        breakdown = {}
        for row in breakdown_rows:
            breakdown.setdefault(row["url"], {})[row["status"]] = row["hits"]
        current = {row["url"]: row["status"] for row in current_rows}

        def rounded(value):
            return None if value is None else round(float(value), 2)

        return [
            EndpointStats(
                url=row["url"],
                name=row["name"],
                total_checks=row["total_checks"] or 0,
                successful_checks=row["ok"] or 0,
                failure_count=row["failed"] or 0,
                degraded_count=row["degraded"] or 0,
                avg_response_time_ms=rounded(row["avg_ms"]),
                max_response_time_ms=rounded(row["max_ms"]),
                min_response_time_ms=rounded(row["min_ms"]),
                status_counts=breakdown.get(row["url"], {}),
                current_status=current.get(row["url"]),
                first_check_at=row["first_at"],
                last_check_at=row["last_at"],
                period_start=_iso(since) if since else None,
            )
            for row in totals
        ]
