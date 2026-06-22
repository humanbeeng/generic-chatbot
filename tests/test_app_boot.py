"""U1 — app boots and reports infra health.

These tests build the app without the DBOS runtime (``with_dbos=False``) so they
stay fast and independent of the durable-runtime singleton. The full DBOS launch
path is covered by the turn-workflow integration tests (U7). They DO require the
real Postgres ``chatbot`` DB and the Redis container to be up.
"""

from __future__ import annotations

from fastapi.testclient import TestClient

from chatbot.app import check_postgres, check_redis, create_app
from chatbot.config import get_settings


def test_app_builds_without_dbos():
    app = create_app(with_dbos=False)
    assert app.title == "generic-chatbot"


def test_health_reports_ok_when_infra_up():
    app = create_app(with_dbos=False)
    client = TestClient(app)
    resp = client.get("/health")
    assert resp.status_code == 200, resp.text
    body = resp.json()
    assert body == {"status": "ok", "postgres": "ok", "redis": "ok"}


def test_postgres_reachable():
    assert check_postgres(get_settings()) is True


def test_redis_reachable():
    assert check_redis(get_settings()) is True


def test_health_degraded_when_redis_down():
    """Point Redis at a dead port and confirm /health degrades to 503."""
    settings = get_settings().model_copy(update={"redis_url": "redis://localhost:6390/0"})
    app = create_app(settings, with_dbos=False)
    client = TestClient(app)
    resp = client.get("/health")
    assert resp.status_code == 503
    assert resp.json()["redis"] == "down"
