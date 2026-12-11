"""Non-blocking asynchronous memory consolidation worker."""

from __future__ import annotations

import asyncio
from dataclasses import dataclass, field
import re
import time
from typing import Any
import uuid

from ..observability.pii_redactor import PiiRedactor
from ..observability.structured_logging import StructuredJsonLogger, get_structured_logger
from ..observability.tracing import trace_span
from .store import FriendMemoryStore


@dataclass(frozen=True)
class ConsolidationJob:
    """Queued background consolidation request."""

    job_id: str
    friend_id: str
    memory_id: str
    raw_note: str


@dataclass(frozen=True)
class ConsolidationJobResult:
    """Outcome emitted once an async consolidation job finishes."""

    job_id: str
    friend_id: str
    memory_id: str
    extracted_likes: list[str] = field(default_factory=list)
    extracted_dislikes: list[str] = field(default_factory=list)
    extracted_allergies: list[str] = field(default_factory=list)
    extracted_tags: list[str] = field(default_factory=list)
    latency_ms: float = 0.0
    status: str = "completed"


_LIKE_PATTERNS: tuple[re.Pattern[str], ...] = (
    re.compile(r"\b(?:loves?|likes?|wants?|admired|into|collecting|obsessed with)\s+([^.,;!?]{3,60})", re.I),
    re.compile(r"\b(?:wish(?:es)?\s+for|looking\s+for)\s+([^.,;!?]{3,60})", re.I),
)
_DISLIKE_PATTERNS: tuple[re.Pattern[str], ...] = (
    re.compile(r"\b(?:hates?|dislikes?|avoids?|can't stand|headaches?\s+from)\s+([^.,;!?]{3,60})", re.I),
)
_ALLERGY_PATTERNS: tuple[re.Pattern[str], ...] = (
    re.compile(r"\b(?:allergic\s+to|allergy\s+to|intolerant\s+to)\s+([^.,;!?]{3,50})", re.I),
)
_DOMAIN_TAG_KEYWORDS: dict[str, tuple[str, ...]] = {
    "coffee": ("coffee", "espresso", "pour-over", "kettle", "latte", "matcha"),
    "ceramic": ("ceramic", "stoneware", "pottery", "mug"),
    "photography": ("camera", "lens", "photography", "photo", "tripod"),
    "hiking": ("hike", "hiking", "trail", "camping", "outdoors"),
    "sourdough": ("sourdough", "banneton", "bread", "baking", "loaf"),
    "board_games": ("board game", "tabletop", "wingspan", "playmat", "dice"),
    "vinyl": ("vinyl", "turntable", "record", "jazz", "lo-fi"),
    "running": ("run", "running", "marathon", "roller", "recovery"),
    "cycling": ("bike", "cycling", "commute", "bicycle"),
    "keyboards": ("keyboard", "keycap", "switch", "tactile"),
}


def extract_preference_signals(note_text: str) -> dict[str, list[str]]:
    """Deterministically extract likes, dislikes, allergies, and tags from scrubbed text."""
    likes: list[str] = []
    dislikes: list[str] = []
    allergies: list[str] = []
    tags: set[str] = set()

    for pattern in _LIKE_PATTERNS:
        for match in pattern.findall(note_text):
            cleaned = match.strip(" .,:;")
            if cleaned and cleaned not in likes:
                likes.append(cleaned)

    for pattern in _DISLIKE_PATTERNS:
        for match in pattern.findall(note_text):
            cleaned = match.strip(" .,:;")
            if cleaned and cleaned not in dislikes:
                dislikes.append(cleaned)

    for pattern in _ALLERGY_PATTERNS:
        for match in pattern.findall(note_text):
            cleaned = match.strip(" .,:;")
            if cleaned and cleaned not in allergies:
                allergies.append(cleaned)

    lowered = note_text.lower()
    for tag, keywords in _DOMAIN_TAG_KEYWORDS.items():
        if any(kw in lowered for kw in keywords):
            tags.add(tag)

    return {
        "likes": likes,
        "dislikes": dislikes,
        "allergies": allergies,
        "tags": sorted(tags),
    }


class AsyncMemoryConsolidator:
    """Runs expensive memory consolidation & profile updates off the critical UI turn path.

    New interactions are enqueued in O(1) time without blocking the user response; a
    background `asyncio.Task` scrubs PII, extracts structured likes/dislikes/allergies,
    recomputes semantic vectors, and merges them into the persistent `FriendMemoryStore`.
    """

    def __init__(
        self,
        store: FriendMemoryStore,
        *,
        redactor: PiiRedactor | None = None,
        logger: StructuredJsonLogger | None = None,
    ) -> None:
        self._store = store
        self._redactor = redactor or PiiRedactor()
        self._logger = logger or get_structured_logger("gift_scout.memory_consolidator")
        self._queue: asyncio.Queue[ConsolidationJob] | None = None
        self._worker_task: asyncio.Task[None] | None = None
        self._completed: list[ConsolidationJobResult] = []
        self._loop: asyncio.AbstractEventLoop | None = None

    @property
    def completed_jobs(self) -> list[ConsolidationJobResult]:
        return list(self._completed)

    def _ensure_worker(self) -> asyncio.Queue[ConsolidationJob]:
        loop = asyncio.get_running_loop()
        if self._queue is None or self._loop is not loop:
            self._queue = asyncio.Queue()
            self._loop = loop
            self._worker_task = loop.create_task(self._worker_loop(), name="memory-consolidator")
        elif self._worker_task is None or self._worker_task.done():
            self._worker_task = loop.create_task(self._worker_loop(), name="memory-consolidator")
        return self._queue

    def enqueue_interaction(
        self,
        *,
        friend_id: str,
        memory_id: str,
        raw_note: str,
    ) -> dict[str, Any]:
        """Schedule memory consolidation asynchronously without blocking the caller."""
        job_id = f"cjob_{uuid.uuid4().hex[:10]}"
        job = ConsolidationJob(
            job_id=job_id,
            friend_id=friend_id,
            memory_id=memory_id,
            raw_note=raw_note,
        )
        try:
            queue = self._ensure_worker()
            queue.put_nowait(job)
            mode = "async_background_task"
        except RuntimeError:
            # No active event loop (e.g., synchronous CLI invocation): consolidate safely inline.
            self._consolidate_sync(job)
            mode = "inline_no_event_loop"

        return {
            "job_id": job_id,
            "friend_id": friend_id,
            "memory_id": memory_id,
            "execution_mode": mode,
        }

    def _consolidate_sync(self, job: ConsolidationJob) -> ConsolidationJobResult:
        start = time.perf_counter()
        with trace_span(
            "memory.consolidate_interaction",
            attributes={"job_id": job.job_id, "friend_id": job.friend_id},
        ):
            self._logger.log_intent(
                action_type="memory_consolidation",
                target=job.friend_id,
                intended_input={"job_id": job.job_id, "memory_id": job.memory_id},
                agent_name="async_memory_consolidator",
            )
            scrubbed = self._redactor.redact_text(job.raw_note)
            signals = extract_preference_signals(scrubbed)
            self._store.merge_consolidated_preferences(
                friend_id=job.friend_id,
                memory_id=job.memory_id,
                new_likes=signals["likes"],
                new_dislikes=signals["dislikes"],
                new_allergies=signals["allergies"],
                extracted_tags=signals["tags"],
            )
            elapsed_ms = (time.perf_counter() - start) * 1000.0
            result = ConsolidationJobResult(
                job_id=job.job_id,
                friend_id=job.friend_id,
                memory_id=job.memory_id,
                extracted_likes=signals["likes"],
                extracted_dislikes=signals["dislikes"],
                extracted_allergies=signals["allergies"],
                extracted_tags=signals["tags"],
                latency_ms=round(elapsed_ms, 2),
                status="completed",
            )
            self._completed.append(result)
            self._logger.log_outcome(
                action_type="memory_consolidation",
                target=job.friend_id,
                outcome_status="success",
                actual_outcome={
                    "job_id": job.job_id,
                    "likes_added": len(result.extracted_likes),
                    "dislikes_added": len(result.extracted_dislikes),
                    "allergies_added": len(result.extracted_allergies),
                    "tags_added": result.extracted_tags,
                },
                latency_ms=elapsed_ms,
                agent_name="async_memory_consolidator",
            )
            return result

    async def _worker_loop(self) -> None:
        assert self._queue is not None
        while True:
            job = await self._queue.get()
            try:
                # Offload SQLite + text processing to a worker thread to keep the event loop snappy.
                await asyncio.to_thread(self._consolidate_sync, job)
            finally:
                self._queue.task_done()

    async def flush(self, timeout_seconds: float = 5.0) -> None:
        """Wait for all queued background consolidation jobs to finish (used in tests/shutdown)."""
        if self._queue is not None:
            await asyncio.wait_for(self._queue.join(), timeout=timeout_seconds)

    async def close(self) -> None:
        """Gracefully drain pending jobs and cancel the background worker task."""
        if self._queue is not None:
            await self.flush()
        if self._worker_task is not None and not self._worker_task.done():
            self._worker_task.cancel()
            try:
                await self._worker_task
            except asyncio.CancelledError:
                pass
