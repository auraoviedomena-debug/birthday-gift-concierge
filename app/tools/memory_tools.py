"""Relationship memory tools for semantic retrieval, async note ingestion, and duplicate checks."""

from __future__ import annotations

import re
from typing import Any

from pydantic import ValidationError

from ..config import get_settings
from ..memory.async_consolidator import AsyncMemoryConsolidator
from ..memory.store import get_default_memory_store
from ..observability.pii_redactor import PiiRedactor
from ..observability.tracing import trace_span
from ..schemas import (
    CheckPastGiftsInput,
    GuidedToolError,
    InteractionMemoryItem,
    RecordInteractionNoteInput,
    RetrieveFriendMemoriesInput,
    RetrieveFriendMemoriesOutput,
)

_CONSOLIDATOR: AsyncMemoryConsolidator | None = None
_WORD_RE = re.compile(r"[a-z0-9]{3,}")


def get_async_consolidator() -> AsyncMemoryConsolidator:
    """Return process-wide AsyncMemoryConsolidator bound to the persistent FriendMemoryStore."""
    global _CONSOLIDATOR
    if _CONSOLIDATOR is None:
        settings = get_settings()
        redactor = PiiRedactor(
            project_id=settings.project_id,
            enable_cloud_dlp=settings.enable_cloud_dlp,
        )
        _CONSOLIDATOR = AsyncMemoryConsolidator(
            store=get_default_memory_store(),
            redactor=redactor,
        )
    return _CONSOLIDATOR


def reset_async_consolidator(consolidator: AsyncMemoryConsolidator | None = None) -> None:
    """Override or clear the cached AsyncMemoryConsolidator (for isolated unit tests)."""
    global _CONSOLIDATOR
    _CONSOLIDATOR = consolidator


def retrieve_friend_interaction_memories(
    friend_identifier: str,
    semantic_query: str,
    top_k: int,
) -> dict[str, Any]:
    """Retrieve consolidated preferences and semantically relevant interaction memories for a friend.

    Queries the persistent vector-backed `FriendMemoryStore` to surface a friend's likes,
    dislikes, allergies/restrictions, budget preference, and top-K ongoing interaction notes
    ranked by semantic similarity to `semantic_query`.

    Args:
        friend_identifier: Friend ID (e.g., `friend_maya_lin`) or display name (e.g., `Maya Lin`).
        semantic_query: Natural-language topic query (e.g., `coffee hobbies wishlist dislikes`).
        top_k: Maximum number of interaction memories to return (between 1 and 25).

    Returns:
        Dictionary conforming to `RetrieveFriendMemoriesOutput` on success, or `GuidedToolError`
        listing valid synthetic friends if the friend identifier could not be resolved.
    """
    with trace_span(
        "tool.retrieve_friend_interaction_memories",
        attributes={"friend_identifier": friend_identifier, "top_k": top_k},
    ):
        try:
            validated = RetrieveFriendMemoriesInput(
                friend_identifier=friend_identifier,
                semantic_query=semantic_query,
                top_k=top_k,
            )
        except ValidationError as exc:
            return GuidedToolError(
                error_code="INVALID_MEMORY_QUERY",
                message=f"Memory query validation failed: {exc.errors()[0]['msg']}",
                recovery_instructions=(
                    "Supply a non-empty friend_identifier, a semantic_query of at least 2 chars, "
                    "and top_k between 1 and 25."
                ),
                retryable=True,
                valid_examples=["friend_identifier='Maya Lin', semantic_query='hobbies wishlist', top_k=5"],
            ).model_dump()

        store = get_default_memory_store()
        friend = store.resolve_friend(validated.friend_identifier)
        if friend is None:
            valid_friends = [f"{f['friend_id']} ({f['friend_name']})" for f in store.list_friends()]
            return GuidedToolError(
                error_code="FRIEND_NOT_FOUND",
                message=f"Could not find a unique friend matching '{validated.friend_identifier}'.",
                recovery_instructions=(
                    "Select an exact friend_id or full display name from valid_examples and retry "
                    "retrieve_friend_interaction_memories."
                ),
                retryable=True,
                valid_examples=valid_friends,
            ).model_dump()

        memories = store.semantic_search_memories(
            friend_id=friend["friend_id"],
            query=validated.semantic_query,
            top_k=validated.top_k,
        )
        return RetrieveFriendMemoriesOutput(
            friend_id=friend["friend_id"],
            friend_name=friend["friend_name"],
            relationship=friend["relationship"],
            default_budget_usd=friend["default_budget_usd"],
            consolidated_likes=friend["likes"],
            consolidated_dislikes=friend["dislikes"],
            allergies_and_restrictions=friend["allergies"],
            memories=[InteractionMemoryItem(**m) for m in memories],
            retrieval_backend=get_settings().memory_backend,
        ).model_dump()


def record_friend_interaction_note(
    friend_identifier: str,
    note_text: str,
    channel: str,
    interaction_date: str,
) -> dict[str, Any]:
    """Record a new ongoing interaction with a friend and enqueue async background consolidation.

    Automatically scrubs sensitive PII (emails, phones, addresses, payment cards, secrets)
    before storing the interaction in SQLite, then schedules non-blocking preference extraction
    and profile consolidation via `AsyncMemoryConsolidator` so the user turn is never blocked.

    Args:
        friend_identifier: Friend ID (e.g., `friend_maya_lin`) or display name (`Maya Lin`).
        note_text: Natural-language summary of what the friend mentioned, liked, or disliked.
        channel: Interaction channel (`coffee_chat`, `text_message`, `phone_call`, `dinner`,
            `email_note`, or `other`).
        interaction_date: Optional ISO-8601 date (`YYYY-MM-DD`). Pass `""` for today's date.

    Returns:
        Dictionary containing the persisted `memory_id`, PII scrubbing count, and async
        consolidation `job_id`, or a `GuidedToolError` with recovery instructions.
    """
    with trace_span(
        "tool.record_friend_interaction_note",
        attributes={"friend_identifier": friend_identifier, "channel": channel},
    ):
        try:
            validated = RecordInteractionNoteInput(
                friend_identifier=friend_identifier,
                note_text=note_text,
                channel=channel,  # type: ignore[arg-type]
                interaction_date=interaction_date or None,
            )
        except ValidationError as exc:
            return GuidedToolError(
                error_code="INVALID_INTERACTION_NOTE",
                message=f"Interaction note failed validation: {exc.errors()[0]['msg']}",
                recovery_instructions=(
                    "Use a note_text of 5-2000 chars, channel in "
                    "['coffee_chat', 'text_message', 'phone_call', 'dinner', 'email_note', 'other'], "
                    "and an optional YYYY-MM-DD interaction_date (or '')."
                ),
                retryable=True,
                valid_examples=[
                    "channel='coffee_chat', interaction_date=''",
                ],
            ).model_dump()

        store = get_default_memory_store()
        friend = store.resolve_friend(validated.friend_identifier)
        if friend is None:
            valid_friends = [f"{f['friend_id']} ({f['friend_name']})" for f in store.list_friends()]
            return GuidedToolError(
                error_code="FRIEND_NOT_FOUND",
                message=f"Unable to record note: no friend matches '{validated.friend_identifier}'.",
                recovery_instructions=(
                    "Retry with one of the exact friend identifiers listed in valid_examples."
                ),
                retryable=True,
                valid_examples=valid_friends,
            ).model_dump()

        stored = store.add_interaction_memory(
            friend_id=friend["friend_id"],
            note_text=validated.note_text,
            channel=validated.channel,
            interaction_date=validated.interaction_date,
            consolidated=False,
        )
        consolidation_job = get_async_consolidator().enqueue_interaction(
            friend_id=friend["friend_id"],
            memory_id=stored["memory_id"],
            raw_note=stored["summary"],
        )
        return {
            "status": "success",
            "friend_id": friend["friend_id"],
            "friend_name": friend["friend_name"],
            "memory_id": stored["memory_id"],
            "scrubbed_summary": stored["summary"],
            "pii_redactions_count": stored["pii_redactions_count"],
            "pii_entities_scrubbed": stored["pii_entities_scrubbed"],
            "async_consolidation": consolidation_job,
        }


def check_past_gifts_for_duplicates(
    friend_identifier: str,
    candidate_gift_titles: list[str],
) -> dict[str, Any]:
    """Inspect a friend's past gift history and flag any duplicate or near-duplicate candidates.

    Prevents embarrassing repeat gifts by returning all historical gifts for the friend and
    scoring each candidate title against past gifts using token overlap.

    Args:
        friend_identifier: Friend ID (e.g., `friend_maya_lin`) or full name (`Maya Lin`).
        candidate_gift_titles: List of candidate gift titles to verify (may be empty `[]` to
            simply inspect past gifts).

    Returns:
        Dictionary listing `past_gifts`, `duplicate_conflicts`, and `cleared_candidates`, or a
        `GuidedToolError` if the friend cannot be resolved.
    """
    with trace_span(
        "tool.check_past_gifts_for_duplicates",
        attributes={"friend_identifier": friend_identifier},
    ):
        try:
            validated = CheckPastGiftsInput(
                friend_identifier=friend_identifier,
                candidate_gift_titles=candidate_gift_titles,
            )
        except ValidationError as exc:
            return GuidedToolError(
                error_code="INVALID_DUPLICATE_CHECK_INPUT",
                message=f"Duplicate check input invalid: {exc.errors()[0]['msg']}",
                recovery_instructions=(
                    "Provide a valid friend_identifier and at most 20 candidate_gift_titles."
                ),
                retryable=True,
            ).model_dump()

        store = get_default_memory_store()
        friend = store.resolve_friend(validated.friend_identifier)
        if friend is None:
            valid_friends = [f"{f['friend_id']} ({f['friend_name']})" for f in store.list_friends()]
            return GuidedToolError(
                error_code="FRIEND_NOT_FOUND",
                message=f"Cannot inspect past gifts: unknown friend '{validated.friend_identifier}'.",
                recovery_instructions="Retry with an exact friend_id or name from valid_examples.",
                retryable=True,
                valid_examples=valid_friends,
            ).model_dump()

        past_gifts = store.get_past_gifts(friend["friend_id"])
        duplicate_conflicts: list[dict[str, Any]] = []
        cleared_candidates: list[str] = []

        for candidate in validated.candidate_gift_titles:
            cand_tokens = set(_WORD_RE.findall(candidate.lower()))
            matched_past: dict[str, Any] | None = None
            for past in past_gifts:
                past_tokens = set(_WORD_RE.findall(past["gift_title"].lower()))
                overlap = len(cand_tokens & past_tokens) / max(1, min(len(cand_tokens), len(past_tokens)))
                if candidate.lower().strip() == past["gift_title"].lower().strip() or overlap >= 0.6:
                    matched_past = past
                    break
            if matched_past is not None:
                duplicate_conflicts.append(
                    {
                        "candidate_title": candidate,
                        "conflicts_with_past_gift": matched_past["gift_title"],
                        "year_given": matched_past["year"],
                        "recovery_hint": (
                            f"Drop '{candidate}' and select a different interest area for "
                            f"{friend['friend_name']}."
                        ),
                    }
                )
            else:
                cleared_candidates.append(candidate)

        return {
            "status": "success",
            "friend_id": friend["friend_id"],
            "friend_name": friend["friend_name"],
            "past_gifts": past_gifts,
            "duplicate_conflicts": duplicate_conflicts,
            "cleared_candidates": cleared_candidates,
        }
