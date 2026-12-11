"""Factory for persistent ADK SessionService and MemoryService backends."""

from __future__ import annotations

from pathlib import Path
from typing import Any

from ..config import AppSettings


def build_session_service(settings: AppSettings) -> Any:
    """Create the configured persistent ADK SessionService.

    - `vertex_ai`: Managed `VertexAiSessionService` backed by Vertex AI Agent Engine.
    - `sqlite`: Persistent `DatabaseSessionService` backed by SQLite / Cloud SQL.
    - `memory`: Ephemeral `InMemorySessionService` for quick local unit tests.
    """
    backend = settings.session_backend.strip().lower()
    if backend == "vertex_ai":
        from google.adk.sessions import VertexAiSessionService

        return VertexAiSessionService(
            project=settings.project_id,
            location=settings.location,
            agent_engine_id=settings.vertex_agent_engine_id or None,
        )

    if backend == "sqlite":
        from google.adk.sessions import DatabaseSessionService

        session_db = Path(settings.db_path).with_name("adk_sessions.db")
        session_db.parent.mkdir(parents=True, exist_ok=True)
        return DatabaseSessionService(db_url=f"sqlite+aiosqlite:///{session_db.resolve()}")

    from google.adk.sessions import InMemorySessionService

    return InMemorySessionService()


def build_adk_memory_service(settings: AppSettings) -> Any:
    """Create the configured ADK MemoryService (Vertex AI Memory Bank or local fallback)."""
    backend = settings.memory_backend.strip().lower()
    if backend == "vertex_memory_bank" and settings.project_id and settings.vertex_agent_engine_id:
        from google.adk.memory import VertexAiMemoryBankService

        return VertexAiMemoryBankService(
            project=settings.project_id,
            location=settings.location,
            agent_engine_id=settings.vertex_agent_engine_id,
        )

    from google.adk.memory import InMemoryMemoryService

    return InMemoryMemoryService()
