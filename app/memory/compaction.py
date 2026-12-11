"""History compaction utilities and ADK EventsCompactionConfig / ContextCacheConfig builders."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from ..config import AppSettings, ModelTaskTier


@dataclass(frozen=True)
class CompactedHistoryResult:
    """Result of token-bounded sliding-window compaction over conversation turns."""

    summary_preamble: str
    retained_turns: list[dict[str, str]]
    original_turn_count: int
    compacted_turn_count: int
    estimated_tokens_before: int
    estimated_tokens_after: int


class SlidingWindowCompactor:
    """Token-aware sliding-window compactor preventing context bloat in long sessions.

    Retains the most recent `retention_window` raw turns verbatim while collapsing older
    turns into a concise, structured summary preserving friend mentions and key preferences.
    """

    def __init__(
        self,
        *,
        max_token_budget: int = 2000,
        retention_window: int = 4,
    ) -> None:
        if max_token_budget <= 0:
            raise ValueError("max_token_budget must be positive.")
        if retention_window < 1:
            raise ValueError("retention_window must be at least 1.")
        self._max_token_budget = max_token_budget
        self._retention_window = retention_window

    @staticmethod
    def estimate_tokens(text: str) -> int:
        """Estimate token count using a conservative ~4 chars/token heuristic."""
        return max(1, (len(text) + 3) // 4)

    def _turns_tokens(self, turns: list[dict[str, str]]) -> int:
        return sum(self.estimate_tokens(f"{t.get('role', '')}: {t.get('text', '')}") for t in turns)

    def compact(self, turns: list[dict[str, str]]) -> CompactedHistoryResult:
        """Compact older conversation turns whenever token budget is exceeded."""
        tokens_before = self._turns_tokens(turns)
        if tokens_before <= self._max_token_budget or len(turns) <= self._retention_window:
            return CompactedHistoryResult(
                summary_preamble="",
                retained_turns=list(turns),
                original_turn_count=len(turns),
                compacted_turn_count=0,
                estimated_tokens_before=tokens_before,
                estimated_tokens_after=tokens_before,
            )

        older_turns = turns[: -self._retention_window]
        retained = list(turns[-self._retention_window :])

        bullet_lines: list[str] = []
        for idx, turn in enumerate(older_turns, start=1):
            role = turn.get("role", "user")
            snippet = " ".join(turn.get("text", "").split())[:140]
            bullet_lines.append(f"- Turn {idx} ({role}): {snippet}")

        summary_preamble = (
            f"[Compacted History Summary — {len(older_turns)} earlier turns condensed]\n"
            + "\n".join(bullet_lines)
        )
        tokens_after = self.estimate_tokens(summary_preamble) + self._turns_tokens(retained)
        return CompactedHistoryResult(
            summary_preamble=summary_preamble,
            retained_turns=retained,
            original_turn_count=len(turns),
            compacted_turn_count=len(older_turns),
            estimated_tokens_before=tokens_before,
            estimated_tokens_after=tokens_after,
        )


def build_compaction_config(settings: AppSettings) -> Any:
    """Construct an ADK `EventsCompactionConfig` backed by a fast Gemini 4 summarizer."""
    from google.adk.apps.app import EventsCompactionConfig
    from google.adk.apps.llm_event_summarizer import LlmEventSummarizer
    from google.adk.models import Gemini

    summarizer_model = settings.model_router.resolve(ModelTaskTier.FAST)
    return EventsCompactionConfig(
        compaction_interval=settings.compaction_interval,
        overlap_size=settings.compaction_overlap_size,
        token_threshold=settings.compaction_token_threshold,
        event_retention_size=settings.compaction_event_retention_size,
        summarizer=LlmEventSummarizer(llm=Gemini(model=summarizer_model)),
    )


def build_context_cache_config(settings: AppSettings) -> Any:
    """Construct an ADK `ContextCacheConfig` to cache stable constitutional prompts & schemas."""
    from google.adk.agents.context_cache_config import ContextCacheConfig

    return ContextCacheConfig(
        min_tokens=settings.context_cache_min_tokens,
        ttl_seconds=settings.context_cache_ttl_seconds,
        cache_intervals=10,
    )
