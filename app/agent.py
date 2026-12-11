"""Top-level ADK application wiring (`root_agent` and `app`)."""

from __future__ import annotations

from google.adk.apps.app import App, ResumabilityConfig

from .agents.orchestration import build_gift_scout_coordinator
from .config import AppSettings, get_settings
from .memory.compaction import build_compaction_config, build_context_cache_config
from .observability.pii_redactor import PiiRedactor
from .observability.structured_logging import get_structured_logger
from .observability.tracing import configure_tracing
from .plugins.audit_plugin import ObservabilityAuditPlugin
from .plugins.guardrail_plugin import GiftPolicyGuardrailPlugin, build_model_armor_plugin


def build_app(settings: AppSettings | None = None) -> App:
    """Assemble the complete GiftScout ADK `App` with plugins, compaction, caching, and HITL."""
    cfg = settings or get_settings()

    configure_tracing(
        service_name=cfg.otel_service_name,
        exporter_type=cfg.otel_exporter,
        project_id=cfg.project_id or None,
    )

    redactor = PiiRedactor(
        project_id=cfg.project_id,
        enable_cloud_dlp=cfg.enable_cloud_dlp,
    )
    logger = get_structured_logger("gift_scout", level=cfg.log_level, redactor=redactor)

    plugins = [
        GiftPolicyGuardrailPlugin(
            max_allowed_budget_usd=cfg.max_allowed_budget_usd,
            redactor=redactor,
            logger=logger,
        ),
        ObservabilityAuditPlugin(
            logger=logger,
            redactor=redactor,
        ),
    ]

    model_armor_plugin = build_model_armor_plugin(cfg)
    if model_armor_plugin is not None:
        plugins.insert(0, model_armor_plugin)

    coordinator = build_gift_scout_coordinator(cfg)

    return App(
        name=cfg.app_name,
        root_agent=coordinator,
        plugins=plugins,
        events_compaction_config=build_compaction_config(cfg),
        context_cache_config=build_context_cache_config(cfg),
        resumability_config=ResumabilityConfig(is_resumable=True),
    )


app = build_app()
root_agent = app.root_agent
