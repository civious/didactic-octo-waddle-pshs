"""HTTP API over the monitor. Needs Flask and Redis; the CLI does not.

    GET    /healthz     liveness
    POST   /endpoints   register endpoints
    GET    /endpoints   list them
    DELETE /endpoints   remove one, body {"url": ...}
    GET    /check       check everything, 200 when healthy, 503 when not
    GET    /history     recent results for one endpoint, ?url=&limit=
    GET    /stats       history aggregates, ?period=24h&url=
"""

from __future__ import annotations

import time

import redis
from flask import Flask, jsonify, request

from health_monitor.config import parse_endpoint, parse_period
from health_monitor.errors import ConfigError, StorageError
from health_monitor.factory import make_cache, make_redis, make_repository, make_store
from health_monitor.models import utcnow
from health_monitor.monitor import run_checks
from health_monitor.report import RunReport, get_logger, log_results
from health_monitor.settings import load_settings

STORAGE_ERRORS = (redis.RedisError, OSError)
FALSEY = ("false", "0", "no", "off")


def create_app(redis_client=None, settings=None, store=None) -> Flask:
    app = Flask(__name__)
    settings = settings or load_settings()
    client = redis_client or make_redis(settings)

    repo = make_repository(settings, client)
    logger = get_logger(settings.log_file)
    history = store if store is not None else make_store(settings)

    @app.get("/healthz")
    def healthz():
        return jsonify(status="ok"), 200

    @app.post("/endpoints")
    def add_endpoints():
        body = request.get_json(silent=True)
        if body is None:
            return jsonify(error="Body must be valid JSON."), 400

        if isinstance(body, list):
            items = body
        elif isinstance(body, dict) and "endpoints" in body:
            items = body["endpoints"]
            if not isinstance(items, list):
                return jsonify(error="'endpoints' must be a list."), 400
        elif isinstance(body, dict) and "url" in body:
            items = [body]
        else:
            return jsonify(error="Send 'endpoints' (list) or 'url'."), 400

        added, invalid = [], []
        for item in items:
            try:
                added.append(parse_endpoint(item, "request body"))
            except ConfigError:
                invalid.append(item)

        if not added:
            return jsonify(error="No valid endpoints.", invalid=invalid), 400

        try:
            repo.add(added)
            total = repo.count()
        except STORAGE_ERRORS as exc:
            return jsonify(error=f"Storage error: {exc}"), 503

        return jsonify(added=[e.url for e in added], invalid=invalid, total_stored=total), 201

    @app.get("/endpoints")
    def list_endpoints():
        try:
            return jsonify(endpoints=[e.to_dict() for e in repo.list()])
        except STORAGE_ERRORS as exc:
            return jsonify(error=f"Storage error: {exc}"), 503

    @app.delete("/endpoints")
    def delete_endpoint():
        url = str((request.get_json(silent=True) or {}).get("url", "")).strip()
        if not url:
            return jsonify(error="Send 'url' to delete."), 400
        try:
            removed = repo.remove(url)
        except STORAGE_ERRORS as exc:
            return jsonify(error=f"Storage error: {exc}"), 503
        return jsonify(removed=removed, url=url), (200 if removed else 404)

    @app.get("/check")
    def check():
        wanted = request.args.get("cache")
        if wanted is not None and wanted.lower() in FALSEY:
            cache = None
        else:
            cache = make_cache(settings, client, force=wanted is not None)

        try:
            endpoints = repo.list()
        except STORAGE_ERRORS as exc:
            return jsonify(error=f"Storage error: {exc}"), 503

        if not endpoints:
            return jsonify(error="No endpoints registered. POST /endpoints first."), 404

        started, clock = utcnow(), time.perf_counter()
        results = run_checks(endpoints, settings, cache)
        report = RunReport(results, settings, started, round((time.perf_counter() - clock) * 1000, 2))
        log_results(logger, report)

        if history is not None:
            try:
                history.save(results)
            except StorageError as exc:
                app.logger.warning("could not save history: %s", exc)

        return jsonify(report.to_dict()), (200 if report.exit_code == 0 else 503)

    @app.get("/history")
    def endpoint_history():
        url = request.args.get("url", "").strip()
        if not url:
            return jsonify(error="Send 'url' as a query parameter."), 400
        if history is None:
            return jsonify(error="History is switched off."), 503
        try:
            limit = int(request.args.get("limit", 50))
        except ValueError:
            return jsonify(error="'limit' must be a number."), 400

        try:
            results = history.history(url, limit=limit)
        except StorageError as exc:
            return jsonify(error=str(exc)), 503
        return jsonify(url=url, count=len(results), results=[r.to_dict() for r in results])

    @app.get("/stats")
    def stats():
        if history is None:
            return jsonify(error="History is switched off."), 503

        raw = request.args.get("period", "24h")
        try:
            period = parse_period(raw)
        except ConfigError as exc:
            return jsonify(error=str(exc)), 400

        url = request.args.get("url")
        try:
            aggregates = history.stats_all(
                utcnow() - period if period else None, urls=[url] if url else None
            )
        except StorageError as exc:
            return jsonify(error=str(exc)), 503

        return jsonify(
            period=f"last {raw}" if period else "all time",
            services=[s.to_dict() for s in aggregates],
        )

    return app


app = create_app()


if __name__ == "__main__":
    app.run(host="0.0.0.0", port=8000)
