"""Production FastAPI server for Cloud Run with Cloud Trace, persistent sessions, and Pub/Sub triggers."""

from __future__ import annotations

from pathlib import Path

from fastapi import FastAPI
from google.adk.cli.fast_api import get_fast_api_app

from .config import get_settings
from .observability.tracing import configure_tracing

_SETTINGS = get_settings()

configure_tracing(
    service_name=_SETTINGS.otel_service_name,
    exporter_type=_SETTINGS.otel_exporter,
    project_id=_SETTINGS.project_id or None,
)


def _resolve_session_service_uri() -> str:
    """Resolve persistent session URI from Secret Manager (Cloud SQL) or local SQLite."""
    secret_provider = _SETTINGS.create_secret_provider()
    dsn = secret_provider.get_secret(
        "gift-scout-session-db-dsn",
        env_var="GIFTSCOUT_SESSION_DB_DSN",
        required=False,
    )
    if dsn:
        return dsn
    if _SETTINGS.session_backend == "vertex_ai" and _SETTINGS.vertex_agent_engine_id:
        return f"agentengine://{_SETTINGS.vertex_agent_engine_id}"
    session_db = Path(_SETTINGS.db_path).with_name("adk_sessions.db")
    session_db.parent.mkdir(parents=True, exist_ok=True)
    return f"sqlite+aiosqlite:///{session_db.resolve()}"


def _resolve_memory_service_uri() -> str | None:
    """Resolve managed Vertex AI Memory Bank URI when configured."""
    if _SETTINGS.memory_backend == "vertex_memory_bank" and _SETTINGS.vertex_agent_engine_id:
        return f"agentengine://{_SETTINGS.vertex_agent_engine_id}"
    return None


# `agents_dir` points to the repository root containing the `app/` ADK directory.
_AGENTS_DIR = str(Path(__file__).resolve().parent.parent)

fastapi_app: FastAPI = get_fast_api_app(
    agents_dir=_AGENTS_DIR,
    session_service_uri=_resolve_session_service_uri(),
    memory_service_uri=_resolve_memory_service_uri(),
    web=False,
    otel_to_cloud=True,
    trigger_sources=["pubsub"],
)


@fastapi_app.get("/healthz")
async def health_check() -> dict[str, object]:
    """Liveness and model-routing diagnostic endpoint for Cloud Run."""
    return {
        "status": "ok",
        "service": _SETTINGS.otel_service_name,
        "models": _SETTINGS.model_router.routing_table(),
        "min_lead_days": _SETTINGS.min_lead_days,
        "calendar_backend": _SETTINGS.calendar_backend,
    }
