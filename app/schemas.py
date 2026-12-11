"""Strict Pydantic v2 JSON schemas for all tool contracts and structured agent outputs."""

from __future__ import annotations

from datetime import date
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator


class StrictSchema(BaseModel):
    """Base schema rejecting unexpected properties to strictly constrain LLM arguments."""

    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)


# ---------------------------------------------------------------------------
# Guided Error Recovery Schema
# ---------------------------------------------------------------------------


class GuidedToolError(StrictSchema):
    """Structured error response providing actionable recovery instructions to the LLM."""

    status: Literal["error"] = "error"
    error_code: str = Field(
        ...,
        description="Machine-readable error identifier (e.g., INVALID_DATE_WINDOW, FRIEND_NOT_FOUND).",
    )
    message: str = Field(..., description="Human-readable explanation of what failed.")
    recovery_instructions: str = Field(
        ...,
        description="Explicit step-by-step instructions telling the LLM how to recover.",
    )
    retryable: bool = Field(
        default=True,
        description="Whether calling the tool again with corrected parameters can succeed.",
    )
    valid_examples: list[str] = Field(
        default_factory=list,
        description="Concrete valid parameter values or friend identifiers to guide retry.",
    )


# ---------------------------------------------------------------------------
# Calendar Tool Schemas
# ---------------------------------------------------------------------------


class FetchUpcomingBirthdaysInput(StrictSchema):
    """Validated input schema for `fetch_upcoming_birthdays_in_window`."""

    min_days_ahead: int = Field(
        default=30,
        ge=0,
        le=365,
        description=(
            "Minimum number of days from reference_date to qualify for proactive planning. "
            "Use 30 to target birthdays at least one month out."
        ),
    )
    max_days_ahead: int = Field(
        default=60,
        ge=1,
        le=365,
        description="Maximum lookahead horizon in days from reference_date.",
    )
    include_urgent_under_min_days: bool = Field(
        default=True,
        description="If true, also return birthdays sooner than min_days_ahead in a separate urgent list.",
    )
    reference_date: str | None = Field(
        default=None,
        description="Optional ISO-8601 date (YYYY-MM-DD) used as 'today' for deterministic planning.",
    )

    @field_validator("reference_date")
    @classmethod
    def _validate_iso_date(cls, value: str | None) -> str | None:
        if value is None:
            return None
        date.fromisoformat(value)
        return value

    @model_validator(mode="after")
    def _validate_window_order(self) -> FetchUpcomingBirthdaysInput:
        if self.max_days_ahead < self.min_days_ahead:
            raise ValueError(
                f"max_days_ahead ({self.max_days_ahead}) must be greater than or equal to "
                f"min_days_ahead ({self.min_days_ahead})."
            )
        return self


class UpcomingBirthdayRecord(StrictSchema):
    """A single friend birthday returned by the calendar tool."""

    friend_id: str = Field(..., description="Stable synthetic friend identifier.")
    friend_name: str = Field(..., description="Friend display name.")
    relationship: str = Field(..., description="Relationship context (e.g., college friend).")
    birthday_iso: str = Field(..., description="Next upcoming birthday date in YYYY-MM-DD format.")
    days_until_birthday: int = Field(..., ge=0, description="Whole days remaining until birthday.")
    planning_tier: Literal["proactive_window", "urgent_under_threshold"] = Field(
        ...,
        description="Whether the birthday falls in the >=30-day planning window or is urgent.",
    )
    recommended_order_by_iso: str = Field(
        ...,
        description="Suggested order deadline (10 days prior to birthday) in YYYY-MM-DD format.",
    )
    default_budget_usd: float = Field(..., gt=0, description="Preferred gift budget cap in USD.")


class FetchUpcomingBirthdaysOutput(StrictSchema):
    """Structured response from `fetch_upcoming_birthdays_in_window`."""

    status: Literal["success"] = "success"
    calendar_source: str = Field(..., description="Backend used (synthetic or google_calendar).")
    reference_date: str = Field(..., description="Reference date used for lead-time calculation.")
    window_days: dict[str, int] = Field(..., description="Active min_days_ahead and max_days_ahead.")
    proactive_birthdays: list[UpcomingBirthdayRecord] = Field(default_factory=list)
    urgent_birthdays: list[UpcomingBirthdayRecord] = Field(default_factory=list)


class ScheduleBirthdayReminderInput(StrictSchema):
    """Validated input schema for `schedule_birthday_reminder_event` (HITL-gated)."""

    friend_id: str = Field(..., min_length=2, max_length=64)
    reminder_date_iso: str = Field(
        ...,
        description="ISO-8601 date (YYYY-MM-DD) when the reminder should fire.",
    )
    title: str = Field(..., min_length=3, max_length=120)
    notes: str = Field(default="", max_length=500)

    @field_validator("reminder_date_iso")
    @classmethod
    def _validate_date(cls, value: str) -> str:
        date.fromisoformat(value)
        return value


# ---------------------------------------------------------------------------
# Relationship Memory Tool Schemas
# ---------------------------------------------------------------------------


class RetrieveFriendMemoriesInput(StrictSchema):
    """Validated input schema for `retrieve_friend_interaction_memories`."""

    friend_identifier: str = Field(
        ...,
        min_length=2,
        max_length=100,
        description="Friend ID (e.g., 'friend_maya_lin') or full/partial display name.",
    )
    semantic_query: str = Field(
        default="hobbies interests wish list gift hints dislikes allergies",
        min_length=2,
        max_length=300,
        description="Natural-language query for semantic similarity ranking across memories.",
    )
    top_k: int = Field(default=6, ge=1, le=25, description="Maximum number of memories to return.")


class InteractionMemoryItem(StrictSchema):
    """A single persisted interaction memory with relevance metadata."""

    memory_id: str
    interaction_date: str
    channel: str
    summary: str
    tags: list[str]
    relevance_score: float = Field(..., ge=0.0, le=1.0)


class RetrieveFriendMemoriesOutput(StrictSchema):
    """Structured response from `retrieve_friend_interaction_memories`."""

    status: Literal["success"] = "success"
    friend_id: str
    friend_name: str
    relationship: str
    default_budget_usd: float
    consolidated_likes: list[str]
    consolidated_dislikes: list[str]
    allergies_and_restrictions: list[str]
    memories: list[InteractionMemoryItem]
    retrieval_backend: str


class RecordInteractionNoteInput(StrictSchema):
    """Validated input schema for `record_friend_interaction_note`."""

    friend_identifier: str = Field(..., min_length=2, max_length=100)
    note_text: str = Field(..., min_length=5, max_length=2000)
    channel: Literal["coffee_chat", "text_message", "phone_call", "dinner", "email_note", "other"] = (
        Field(default="coffee_chat")
    )
    interaction_date: str | None = Field(
        default=None,
        description="Optional ISO-8601 date (YYYY-MM-DD); defaults to today.",
    )

    @field_validator("interaction_date")
    @classmethod
    def _validate_optional_date(cls, value: str | None) -> str | None:
        if value is None:
            return None
        date.fromisoformat(value)
        return value


class CheckPastGiftsInput(StrictSchema):
    """Validated input schema for `check_past_gifts_for_duplicates`."""

    friend_identifier: str = Field(..., min_length=2, max_length=100)
    candidate_gift_titles: list[str] = Field(
        default_factory=list,
        max_length=20,
        description="Optional candidate gift ideas to check against past gift history.",
    )


# ---------------------------------------------------------------------------
# Gift Catalog & Reservation Tool Schemas
# ---------------------------------------------------------------------------


class SearchGiftCatalogInput(StrictSchema):
    """Validated input schema for `search_synthetic_gift_catalog`."""

    interest_keywords: list[str] = Field(
        ...,
        min_length=1,
        max_length=12,
        description="Keywords extracted from friend's ongoing interactions (e.g., ['coffee', 'ceramic']).",
    )
    max_budget_usd: float = Field(..., gt=0, le=2500.0)
    max_shipping_days: int = Field(
        default=21,
        ge=1,
        le=90,
        description="Maximum acceptable fulfillment/shipping lead time in days.",
    )
    excluded_tags: list[str] = Field(
        default_factory=list,
        max_length=20,
        description="Allergens, dislikes, or categories to strictly exclude.",
    )
    limit: int = Field(default=5, ge=1, le=15)


class ReserveGiftOrderInput(StrictSchema):
    """Validated input schema for `reserve_synthetic_gift_order` (HITL-gated)."""

    friend_id: str = Field(..., min_length=2, max_length=64)
    catalog_item_id: str = Field(..., min_length=2, max_length=64)
    max_budget_usd: float = Field(..., gt=0, le=2500.0)
    gift_message: str = Field(default="", max_length=300)


# ---------------------------------------------------------------------------
# Multi-Agent Structured Outputs (Strategist & Self-Evaluation Critic)
# ---------------------------------------------------------------------------


class RankedGiftOption(StrictSchema):
    """One personalized gift recommendation tied directly to interaction evidence."""

    rank: int = Field(..., ge=1, le=5)
    catalog_item_id: str = Field(..., description="Synthetic catalog SKU.")
    title: str = Field(..., description="Gift name.")
    estimated_price_usd: float = Field(..., gt=0)
    shipping_lead_days: int = Field(..., ge=1)
    personalization_rationale: str = Field(
        ...,
        description="Why this fits the friend, citing concrete ongoing interaction memories.",
    )
    cited_memory_ids: list[str] = Field(
        ...,
        min_length=1,
        description="IDs of persisted interaction memories backing this recommendation.",
    )
    safety_and_novelty_check: str = Field(
        ...,
        description="Explicit confirmation that allergies, dislikes, and past gifts were checked.",
    )


class GiftRecommendationPlan(StrictSchema):
    """Structured gift plan produced by `gift_strategist_agent`."""

    friend_id: str
    friend_name: str
    birthday_iso: str
    days_until_birthday: int
    budget_cap_usd: float
    recommended_order_by_iso: str
    recommendations: list[RankedGiftOption] = Field(..., min_length=1, max_length=3)
    suggested_hitl_next_steps: list[str] = Field(
        default_factory=list,
        description="Actionable external steps (reminder / reservation) awaiting human approval.",
    )


class QualityCritiqueResult(StrictSchema):
    """Structured self-evaluation result from `gift_quality_critic_agent`."""

    verdict: Literal["pass", "revise"] = Field(
        ...,
        description="'pass' only if every policy and personalization criterion is satisfied.",
    )
    budget_compliant: bool = Field(..., description="All options are within the friend's budget cap.")
    allergy_and_dislike_safe: bool = Field(
        ..., description="No option conflicts with recorded allergies or dislikes."
    )
    duplicate_free: bool = Field(
        ..., description="No option repeats a gift previously given to this friend."
    )
    lead_time_feasible: bool = Field(
        ..., description="Shipping lead times fit comfortably before the birthday."
    )
    evidence_grounded: bool = Field(
        ..., description="Each recommendation cites concrete interaction memories."
    )
    revision_feedback: str = Field(
        default="",
        description="Specific actionable corrections required if verdict == 'revise'.",
    )


def export_tool_json_schemas() -> dict[str, dict[str, Any]]:
    """Export explicit JSON Schema definitions for all tool input and structured output models."""
    models: dict[str, type[StrictSchema]] = {
        "fetch_upcoming_birthdays_in_window.input": FetchUpcomingBirthdaysInput,
        "fetch_upcoming_birthdays_in_window.output": FetchUpcomingBirthdaysOutput,
        "schedule_birthday_reminder_event.input": ScheduleBirthdayReminderInput,
        "retrieve_friend_interaction_memories.input": RetrieveFriendMemoriesInput,
        "retrieve_friend_interaction_memories.output": RetrieveFriendMemoriesOutput,
        "record_friend_interaction_note.input": RecordInteractionNoteInput,
        "check_past_gifts_for_duplicates.input": CheckPastGiftsInput,
        "search_synthetic_gift_catalog.input": SearchGiftCatalogInput,
        "reserve_synthetic_gift_order.input": ReserveGiftOrderInput,
        "gift_recommendation_plan.output": GiftRecommendationPlan,
        "quality_critique_result.output": QualityCritiqueResult,
        "guided_tool_error.output": GuidedToolError,
    }
    return {name: model.model_json_schema() for name, model in models.items()}
