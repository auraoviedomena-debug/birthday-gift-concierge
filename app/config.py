"""Application configuration, strategic model routing, and Secret Manager access."""

from __future__ import annotations

from dataclasses import dataclass, field
from enum import Enum
import os
from typing import Any


# Models retired or scheduled for near-term deprecation (as of late 2026).
DEPRECATED_MODEL_PREFIXES: tuple[str, ...] = (
    "gemini-1.0",
    "gemini-1.5",
    "gemini-2.0",
    "gemini-2.5",
    "gemini-3.5-flash",
    "gemini-4-argon",
    "text-embedding-004",
    "text-embedding-005",
)


class ModelTaskTier(str, Enum):
    """Task tiers for strategic cost/latency vs. reasoning model routing."""

    FAST = "fast"
    BALANCED = "balanced"
    REASONING = "reasoning"
    EMBEDDING = "embedding"


def assert_model_not_deprecated(model_name: str) -> str:
    """Validate that a configured Gemini model ID is not deprecated or near retirement."""
    normalized = model_name.strip().lower()
    if not normalized:
        raise ValueError("Model name must be a non-empty string.")
    for deprecated_prefix in DEPRECATED_MODEL_PREFIXES:
        if normalized.startswith(deprecated_prefix):
            raise ValueError(
                f"Configured model '{model_name}' matches deprecated or retiring prefix "
                f"'{deprecated_prefix}'. Use a current GA model such as 'gemini-4-hydrogen', "
                "'gemini-4-neon', 'gemini-4-carbon', or 'gemini-embedding-001'."
            )
    return model_name.strip()


@dataclass(frozen=True)
class ModelRouter:
    """Routes each agent role to the most appropriate non-deprecated Gemini GA model.

    - FAST (`gemini-4-hydrogen`): coordinator triage, calendar scanning, memory lookup,
      quality critique, history compaction summarization, and eval judging.
    - BALANCED (`gemini-4-neon`): structured background preference extraction.
    - REASONING (`gemini-4-carbon`): deep multi-constraint gift ideation & rationale synthesis.
    - EMBEDDING (`gemini-embedding-001`): semantic vector retrieval over friend interactions.
    """

    fast_model: str = "gemini-4-hydrogen"
    balanced_model: str = "gemini-4-neon"
    reasoning_model: str = "gemini-4-carbon"
    embedding_model: str = "gemini-embedding-001"

    def __post_init__(self) -> None:
        assert_model_not_deprecated(self.fast_model)
        assert_model_not_deprecated(self.balanced_model)
        assert_model_not_deprecated(self.reasoning_model)
        assert_model_not_deprecated(self.embedding_model)

    def resolve(self, tier: ModelTaskTier) -> str:
        """Return the validated GA model identifier for the given task tier."""
        mapping = {
            ModelTaskTier.FAST: self.fast_model,
            ModelTaskTier.BALANCED: self.balanced_model,
            ModelTaskTier.REASONING: self.reasoning_model,
            ModelTaskTier.EMBEDDING: self.embedding_model,
        }
        return mapping[tier]

    def routing_table(self) -> dict[str, str]:
        """Expose the active routing table for observability and diagnostics."""
        return {tier.value: self.resolve(tier) for tier in ModelTaskTier}


class SecretNotFoundError(RuntimeError):
    """Raised when a required secret cannot be retrieved securely."""


class SecretProvider:
    """Secure secret loader backed by Google Cloud Secret Manager.

    Secrets are never hardcoded in source control. In GCP deployments, secrets are
    fetched via the Secret Manager API using Workload Identity / service-account ADC.
    Local development may opt into environment variable fallback only when
    `allow_env_fallback=True` is explicitly set.
    """

    def __init__(
        self,
        project_id: str | None = None,
        *,
        allow_env_fallback: bool = True,
        client: Any | None = None,
    ) -> None:
        self._project_id = project_id or os.getenv("GOOGLE_CLOUD_PROJECT", "")
        self._allow_env_fallback = allow_env_fallback
        self._client = client
        self._cache: dict[tuple[str, str], str] = {}

    def _get_client(self) -> Any:
        if self._client is not None:
            return self._client
        try:
            from google.cloud import secretmanager
        except ImportError as exc:
            raise SecretNotFoundError(
                "google-cloud-secret-manager is not installed; install dependencies "
                "or enable local env fallback for non-production development."
            ) from exc
        self._client = secretmanager.SecretManagerServiceClient()
        return self._client

    def build_resource_name(self, secret_name: str, version: str = "latest") -> str:
        """Construct the canonical Secret Manager resource path."""
        if not self._project_id:
            raise SecretNotFoundError(
                "GOOGLE_CLOUD_PROJECT must be set to resolve Secret Manager resource paths."
            )
        return f"projects/{self._project_id}/secrets/{secret_name}/versions/{version}"

    def get_secret(
        self,
        secret_name: str,
        *,
        version: str = "latest",
        env_var: str | None = None,
        required: bool = False,
    ) -> str | None:
        """Retrieve a secret from Google Cloud Secret Manager (with optional dev env fallback)."""
        cache_key = (secret_name, version)
        if cache_key in self._cache:
            return self._cache[cache_key]

        # 1. Primary path: Google Cloud Secret Manager when project_id is configured.
        if self._project_id and self._project_id != "your-gcp-project-id":
            try:
                client = self._get_client()
                resource_name = self.build_resource_name(secret_name, version=version)
                response = client.access_secret_version(request={"name": resource_name})
                value = response.payload.data.decode("utf-8").strip()
                if value:
                    self._cache[cache_key] = value
                    return value
            except Exception as exc:
                if not self._allow_env_fallback:
                    raise SecretNotFoundError(
                        f"Failed to access Secret Manager secret '{secret_name}': {exc}"
                    ) from exc

        # 2. Controlled non-production fallback via injected environment variable.
        if self._allow_env_fallback and env_var:
            env_value = os.getenv(env_var, "").strip()
            if env_value:
                self._cache[cache_key] = env_value
                return env_value

        if required:
            raise SecretNotFoundError(
                f"Required secret '{secret_name}' is unavailable. Store it in Google Cloud "
                "Secret Manager and grant roles/secretmanager.secretAccessor to the runtime SA."
            )
        return None


def _parse_bool(value: str | None, default: bool) -> bool:
    if value is None:
        return default
    return value.strip().lower() in {"1", "true", "yes", "on"}


@dataclass(frozen=True)
class AppSettings:
    """Central runtime configuration for the GiftScout Birthday Gift Concierge."""

    app_name: str = "app"
    project_id: str = field(default_factory=lambda: os.getenv("GOOGLE_CLOUD_PROJECT", ""))
    location: str = field(default_factory=lambda: os.getenv("GOOGLE_CLOUD_LOCATION", "us-central1"))
    use_vertexai: bool = field(
        default_factory=lambda: _parse_bool(os.getenv("GOOGLE_GENAI_USE_VERTEXAI"), True)
    )

    # Model routing (strictly non-deprecated GA Gemini 4 / embedding models)
    model_router: ModelRouter = field(
        default_factory=lambda: ModelRouter(
            fast_model=os.getenv("GIFTSCOUT_FAST_MODEL", "gemini-4-hydrogen"),
            balanced_model=os.getenv("GIFTSCOUT_BALANCED_MODEL", "gemini-4-neon"),
            reasoning_model=os.getenv("GIFTSCOUT_REASONING_MODEL", "gemini-4-carbon"),
            embedding_model=os.getenv("GIFTSCOUT_EMBEDDING_MODEL", "gemini-embedding-001"),
        )
    )

    # Concierge domain rules
    min_lead_days: int = field(default_factory=lambda: int(os.getenv("GIFTSCOUT_MIN_LEAD_DAYS", "30")))
    max_lead_days: int = field(default_factory=lambda: int(os.getenv("GIFTSCOUT_MAX_LEAD_DAYS", "60")))
    default_budget_usd: float = field(
        default_factory=lambda: float(os.getenv("GIFTSCOUT_DEFAULT_BUDGET_USD", "150.0"))
    )
    max_allowed_budget_usd: float = field(
        default_factory=lambda: float(os.getenv("GIFTSCOUT_MAX_ALLOWED_BUDGET_USD", "2500.0"))
    )
    high_value_hitl_threshold_usd: float = field(
        default_factory=lambda: float(
            os.getenv("GIFTSCOUT_HIGH_VALUE_HITL_THRESHOLD_USD", "100.0")
        )
    )

    # Persistent storage & memory backends
    db_path: str = field(
        default_factory=lambda: os.getenv("GIFTSCOUT_DB_PATH", "./data/runtime/gift_scout.db")
    )
    session_backend: str = field(
        default_factory=lambda: os.getenv("GIFTSCOUT_SESSION_BACKEND", "sqlite")
    )
    memory_backend: str = field(
        default_factory=lambda: os.getenv("GIFTSCOUT_MEMORY_BACKEND", "sqlite_vector")
    )
    vertex_agent_engine_id: str = field(
        default_factory=lambda: os.getenv("VERTEX_AGENT_ENGINE_ID", "")
    )
    vertex_vector_search_endpoint: str = field(
        default_factory=lambda: os.getenv("VERTEX_VECTOR_SEARCH_INDEX_ENDPOINT", "")
    )

    # Calendar integration
    calendar_backend: str = field(
        default_factory=lambda: os.getenv("GIFTSCOUT_CALENDAR_BACKEND", "synthetic")
    )
    calendar_secret_name: str = field(
        default_factory=lambda: os.getenv(
            "GIFTSCOUT_CALENDAR_SECRET_NAME", "gift-scout-calendar-credentials"
        )
    )

    # Compaction & context caching
    compaction_interval: int = field(
        default_factory=lambda: int(os.getenv("GIFTSCOUT_COMPACTION_INTERVAL", "8"))
    )
    compaction_overlap_size: int = field(
        default_factory=lambda: int(os.getenv("GIFTSCOUT_COMPACTION_OVERLAP", "2"))
    )
    compaction_token_threshold: int = field(
        default_factory=lambda: int(os.getenv("GIFTSCOUT_COMPACTION_TOKEN_THRESHOLD", "12000"))
    )
    compaction_event_retention_size: int = field(
        default_factory=lambda: int(os.getenv("GIFTSCOUT_COMPACTION_RETENTION_SIZE", "4"))
    )
    context_cache_min_tokens: int = field(
        default_factory=lambda: int(os.getenv("GIFTSCOUT_CACHE_MIN_TOKENS", "2048"))
    )
    context_cache_ttl_seconds: int = field(
        default_factory=lambda: int(os.getenv("GIFTSCOUT_CACHE_TTL_SECONDS", "1800"))
    )

    # Security & Guardrails
    enable_cloud_dlp: bool = field(
        default_factory=lambda: _parse_bool(os.getenv("GIFTSCOUT_ENABLE_CLOUD_DLP"), False)
    )
    model_armor_prompt_template: str | None = field(
        default_factory=lambda: os.getenv("GIFTSCOUT_MODEL_ARMOR_PROMPT_TEMPLATE") or None
    )
    model_armor_response_template: str | None = field(
        default_factory=lambda: os.getenv("GIFTSCOUT_MODEL_ARMOR_RESPONSE_TEMPLATE") or None
    )
    model_armor_tool_output_template: str | None = field(
        default_factory=lambda: os.getenv("GIFTSCOUT_MODEL_ARMOR_TOOL_OUTPUT_TEMPLATE") or None
    )

    # Observability
    log_level: str = field(default_factory=lambda: os.getenv("GIFTSCOUT_LOG_LEVEL", "INFO"))
    otel_service_name: str = field(
        default_factory=lambda: os.getenv("OTEL_SERVICE_NAME", "birthday-gift-concierge")
    )
    otel_exporter: str = field(default_factory=lambda: os.getenv("OTEL_TRACES_EXPORTER", "console"))

    def create_secret_provider(self) -> SecretProvider:
        """Instantiate a SecretProvider bound to the configured GCP project."""
        allow_fallback = _parse_bool(os.getenv("GIFTSCOUT_ALLOW_ENV_SECRETS"), True)
        return SecretProvider(project_id=self.project_id, allow_env_fallback=allow_fallback)


_DEFAULT_SETTINGS: AppSettings | None = None


def get_settings() -> AppSettings:
    """Return process-wide cached AppSettings."""
    global _DEFAULT_SETTINGS
    if _DEFAULT_SETTINGS is None:
        _DEFAULT_SETTINGS = AppSettings()
    return _DEFAULT_SETTINGS


def reset_settings() -> None:
    """Clear cached AppSettings (primarily for isolated test runs)."""
    global _DEFAULT_SETTINGS
    _DEFAULT_SETTINGS = None
