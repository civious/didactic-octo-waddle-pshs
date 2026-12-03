"""Test fixtures. Also puts the project root on sys.path so `import api` works."""

import logging
import sys
import time
from pathlib import Path

import pytest
import requests

ROOT = Path(__file__).resolve().parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from health_monitor import checker
from health_monitor.settings import Settings


class FakeResponse:
    def __init__(self, status_code):
        self.status_code = status_code


class FakeSession:
    """Replaces requests.Session. Routes map a URL to a status code, an
    exception to raise, or {"code": .., "delay_s": ..} for a slow endpoint."""

    def __init__(self, routes):
        self.routes = routes

    def get(self, url, timeout=None, allow_redirects=True):
        behaviour = self.routes.get(url, 200)

        if isinstance(behaviour, BaseException):
            raise behaviour

        if isinstance(behaviour, dict):
            delay = float(behaviour.get("delay_s", 0))
            if timeout is not None and delay > timeout:
                time.sleep(timeout)
                raise requests.exceptions.ReadTimeout("timed out")
            time.sleep(delay)
            return FakeResponse(behaviour.get("code", 200))

        return FakeResponse(behaviour)


@pytest.fixture
def fake_http(monkeypatch):
    routes = {}
    monkeypatch.setattr(checker, "_session", lambda: FakeSession(routes))
    return routes


@pytest.fixture
def settings(tmp_path):
    return Settings(
        max_workers=5,
        log_file=str(tmp_path / "monitor.log"),
        db_path=str(tmp_path / "history.db"),
        store_history=False,
    )


@pytest.fixture(autouse=True)
def reset_logger():
    yield
    logger = logging.getLogger("health_monitor")
    for handler in list(logger.handlers):
        handler.close()
        logger.removeHandler(handler)
