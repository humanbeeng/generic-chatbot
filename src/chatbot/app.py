"""FastAPI application factory + DBOS initialization.

Run locally with uvicorn's factory form (keeps DBOS's global singleton out of
import-time, which matters under ``--reload`` and in tests)::

    uv run uvicorn --factory chatbot.app:create_app --reload

``create_app(with_dbos=False)`` builds a DBOS-free app for fast health/boot tests;
the full durable runtime is exercised by the turn-workflow integration tests (U7).
"""

from __future__ import annotations

import psycopg
import redis as redis_lib
from fastapi import FastAPI
from fastapi.responses import JSONResponse

from .config import Settings, get_settings


def check_postgres(settings: Settings) -> bool:
    """True if the Postgres source-of-truth DB is reachable."""
    try:
        with psycopg.connect(settings.database_url, connect_timeout=3) as conn:
            with conn.cursor() as cur:
                cur.execute("SELECT 1")
                row = cur.fetchone()
                return bool(row and row[0] == 1)
    except Exception:
        return False


def check_redis(settings: Settings) -> bool:
    """True if the Redis fast-path store is reachable."""
    try:
        client = redis_lib.from_url(settings.redis_url, socket_connect_timeout=3)
        return bool(client.ping())
    except Exception:
        return False


def configure_dbos(app: FastAPI, settings: Settings) -> None:
    """Initialize the DBOS durable runtime bound to this FastAPI app.

    DBOS is a process-global singleton; ``DBOS(fastapi=app)`` registers startup
    hooks that launch the runtime when FastAPI starts. Importing the turn module
    registers the ``@DBOS.workflow`` definitions (added in U7).
    """
    from dbos import DBOS, DBOSConfig

    config: DBOSConfig = {
        "name": "chatbot",
        "database_url": settings.database_url,
    }
    DBOS(config=config, fastapi=app)
    # Importing the turn module registers its @DBOS.workflow / @DBOS.step / Queue.
    from .turn import workflow

    workflow.configure(settings)


def create_app(settings: Settings | None = None, *, with_dbos: bool = True) -> FastAPI:
    settings = settings or get_settings()
    app = FastAPI(title="generic-chatbot", version="0.1.0")

    if with_dbos:
        configure_dbos(app, settings)
        from .api.routes import router

        app.include_router(router)

    @app.get("/health")
    def health() -> JSONResponse:
        pg_ok = check_postgres(settings)
        redis_ok = check_redis(settings)
        healthy = pg_ok and redis_ok
        body = {
            "status": "ok" if healthy else "degraded",
            "postgres": "ok" if pg_ok else "down",
            "redis": "ok" if redis_ok else "down",
        }
        return JSONResponse(status_code=200 if healthy else 503, content=body)

    return app
