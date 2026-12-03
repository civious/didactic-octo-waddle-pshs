import fakeredis
import pytest

from api import create_app
from health_monitor.storage.sqlite_store import SQLiteResultStore


@pytest.fixture
def client(settings, tmp_path):
    app = create_app(
        redis_client=fakeredis.FakeStrictRedis(decode_responses=True),
        settings=settings,
        store=SQLiteResultStore(str(tmp_path / "api.db")),
    )
    return app.test_client()


def test_healthz(client):
    assert client.get("/healthz").status_code == 200


def test_register_list_and_delete(client):
    posted = client.post("/endpoints", json={"endpoints": [
        {"name": "ECMS", "url": "https://ecms.test"},
        "https://plain.test",
    ]})
    assert posted.status_code == 201
    assert posted.get_json()["total_stored"] == 2

    stored = client.get("/endpoints").get_json()["endpoints"]
    assert {e["url"] for e in stored} == {"https://ecms.test", "https://plain.test"}
    assert next(e["name"] for e in stored if e["url"] == "https://ecms.test") == "ECMS"

    assert client.delete("/endpoints", json={"url": "https://ecms.test"}).status_code == 200
    assert client.delete("/endpoints", json={"url": "https://ecms.test"}).status_code == 404


def test_registering_the_same_url_twice_does_not_duplicate(client):
    client.post("/endpoints", json={"endpoints": ["https://a.com"]})
    again = client.post("/endpoints", json={"endpoints": ["https://a.com"]})
    assert again.get_json()["total_stored"] == 1


def test_invalid_endpoints_are_reported_but_valid_ones_kept(client):
    posted = client.post("/endpoints", json={"endpoints": ["not-a-url", "https://ok.com"]})
    body = posted.get_json()

    assert posted.status_code == 201
    assert body["added"] == ["https://ok.com"]
    assert body["invalid"] == ["not-a-url"]

    assert client.post("/endpoints", json={"endpoints": ["nope"]}).status_code == 400
    assert client.post("/endpoints", data="x", content_type="application/json").status_code == 400


def test_check_needs_endpoints_first(client):
    assert client.get("/check").status_code == 404


def test_check_reports_health(client, fake_http):
    fake_http["https://ok.test"] = 200
    client.post("/endpoints", json={"endpoints": [{"name": "OK", "url": "https://ok.test"}]})

    response = client.get("/check")
    body = response.get_json()

    assert response.status_code == 200
    assert body["overall_status"] == "HEALTHY"
    assert body["results"][0]["name"] == "OK"


def test_check_answers_503_when_something_is_broken(client, fake_http):
    fake_http["https://bad.test"] = 500
    client.post("/endpoints", json={"endpoints": ["https://bad.test"]})

    response = client.get("/check")
    assert response.status_code == 503
    assert response.get_json()["overall_status"] == "CRITICAL"


def test_history_and_stats(client, fake_http):
    fake_http["https://ok.test"] = 200
    client.post("/endpoints", json={"endpoints": ["https://ok.test"]})
    client.get("/check")
    client.get("/check?cache=false")

    history = client.get("/history?url=https://ok.test").get_json()
    assert history["count"] == 2
    assert history["results"][0]["status"] == "HEALTHY"

    stats = client.get("/stats?period=24h").get_json()
    assert stats["services"][0]["total_checks"] == 2
    assert stats["services"][0]["availability_percent"] == 100.0

    assert client.get("/history").status_code == 400
    assert client.get("/stats?period=whenever").status_code == 400
