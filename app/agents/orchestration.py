"""Multi-agent orchestration: Coordinator -> Sequential(Parallel Research + Strategist/Critic Loop)."""

from __future__ import annotations

import asyncio
from typing import AsyncGenerator

from google.adk.agents import (
    BaseAgent,
    LlmAgent,
    LoopAgent,
    ParallelAgent,
    SequentialAgent,
)
from google.adk.agents.callback_context import CallbackContext
from google.adk.agents.invocation_context import InvocationContext
from google.adk.events import Event, EventActions
from google.adk.tools import FunctionTool
from google.adk.tools.preload_memory_tool import PreloadMemoryTool

from ..config import AppSettings, ModelTaskTier
from ..observability.structured_logging import get_structured_logger
from ..prompts import (
    CALENDAR_SCOUT_INSTRUCTION,
    COORDINATOR_INSTRUCTION,
    GIFT_QUALITY_CRITIC_INSTRUCTION,
    GIFT_STRATEGIST_INSTRUCTION,
    RELATIONSHIP_MEMORY_INSTRUCTION,
)
from ..schemas import QualityCritiqueResult
from ..tools.calendar_tools import (
    fetch_upcoming_birthdays_in_window,
    schedule_birthday_reminder_event,
)
from ..tools.gift_tools import (
    reserve_synthetic_gift_order,
    search_synthetic_gift_catalog,
)
from ..tools.memory_tools import (
    check_past_gifts_for_duplicates,
    record_friend_interaction_note,
    retrieve_friend_interaction_memories,
)


class QualityEscalationChecker(BaseAgent):
    """Custom ADK `BaseAgent` terminating the refinement `LoopAgent` once self-eval passes."""

    async def _run_async_impl(
        self, ctx: InvocationContext
    ) -> AsyncGenerator[Event, None]:
        critique = ctx.session.state.get("quality_critique")
        verdict = None
        if isinstance(critique, dict):
            verdict = critique.get("verdict")
        elif hasattr(critique, "verdict"):
            verdict = critique.verdict

        if verdict == "pass":
            yield Event(author=self.name, actions=EventActions(escalate=True))
        else:
            yield Event(author=self.name)


async def schedule_async_session_memory_sync(callback_context: CallbackContext) -> None:
    """After-agent callback offloading ADK Memory Bank sync to a non-blocking background task."""
    logger = get_structured_logger("gift_scout.memory_sync")
    add_session = getattr(callback_context, "add_session_to_memory", None)
    if not callable(add_session):
        return None

    async def _persist_memory_in_background() -> None:
        try:
            await add_session()
            logger.emit(
                "async_session_memory_synced",
                "Persisted session events to long-term memory service asynchronously.",
                agent_name=getattr(callback_context, "agent_name", None),
                outcome_status="success",
            )
        except Exception as exc:
            logger.emit(
                "async_session_memory_sync_skipped",
                f"Background session memory sync skipped cleanly: {type(exc).__name__}",
                agent_name=getattr(callback_context, "agent_name", None),
                outcome_status="skipped",
            )

    asyncio.create_task(_persist_memory_in_background(), name="adk-session-memory-sync")
    return None


def create_calendar_scout_agent(settings: AppSettings) -> LlmAgent:
    """Fast-tier specialist fetching upcoming birthdays >= 30 days ahead."""
    return LlmAgent(
        name="calendar_scout_agent",
        model=settings.model_router.resolve(ModelTaskTier.FAST),
        description=(
            "Scans upcoming friend birthdays at least 30 days ahead and surfaces urgent "
            "<30-day alerts with order-by deadlines."
        ),
        instruction=CALENDAR_SCOUT_INSTRUCTION,
        tools=[fetch_upcoming_birthdays_in_window],
        output_key="calendar_report",
    )


def create_relationship_memory_agent(settings: AppSettings) -> LlmAgent:
    """Fast-tier specialist retrieving persistent friend memories, allergies, and past gifts."""
    return LlmAgent(
        name="relationship_memory_agent",
        model=settings.model_router.resolve(ModelTaskTier.FAST),
        description=(
            "Retrieves persistent semantic interaction memories, consolidated likes/dislikes, "
            "allergies, and past gifts to prevent duplicates."
        ),
        instruction=RELATIONSHIP_MEMORY_INSTRUCTION,
        tools=[
            PreloadMemoryTool(),
            retrieve_friend_interaction_memories,
            check_past_gifts_for_duplicates,
        ],
        output_key="relationship_dossier",
    )


def create_gift_strategist_agent(settings: AppSettings) -> LlmAgent:
    """Reasoning-tier (`gemini-4-carbon`) specialist synthesizing personalized gift plans."""
    return LlmAgent(
        name="gift_strategist_agent",
        model=settings.model_router.resolve(ModelTaskTier.REASONING),
        description=(
            "Uses frontier reasoning to synthesize ranked, budget-compliant, allergy-safe, "
            "non-repetitive gift recommendations grounded in ongoing interaction memories."
        ),
        instruction=GIFT_STRATEGIST_INSTRUCTION,
        tools=[
            search_synthetic_gift_catalog,
            check_past_gifts_for_duplicates,
        ],
        output_key="draft_gift_plan",
    )


def create_gift_quality_critic_agent(settings: AppSettings) -> LlmAgent:
    """Fast-tier self-evaluation guardrail auditing every draft gift recommendation plan."""
    return LlmAgent(
        name="gift_quality_critic_agent",
        model=settings.model_router.resolve(ModelTaskTier.FAST),
        description=(
            "Self-evaluation critic checking budget compliance, allergy/dislike safety, "
            "zero-duplicate history, shipping lead time, and memory citations."
        ),
        instruction=GIFT_QUALITY_CRITIC_INSTRUCTION,
        output_schema=QualityCritiqueResult,
        output_key="quality_critique",
    )


def build_birthday_gift_pipeline(settings: AppSettings) -> SequentialAgent:
    """Construct the multi-stage research -> strategist/critic refinement workflow."""
    parallel_research_stage = ParallelAgent(
        name="parallel_research_stage",
        description=(
            "Runs calendar birthday scouting and persistent relationship memory lookup concurrently."
        ),
        sub_agents=[
            create_calendar_scout_agent(settings),
            create_relationship_memory_agent(settings),
        ],
    )

    gift_refinement_loop = LoopAgent(
        name="gift_refinement_loop",
        description=(
            "Iteratively drafts personalized gifts on the frontier reasoning model and self-evaluates "
            "them against budget, allergy, novelty, and evidence constraints."
        ),
        sub_agents=[
            create_gift_strategist_agent(settings),
            create_gift_quality_critic_agent(settings),
            QualityEscalationChecker(name="quality_escalation_checker"),
        ],
        max_iterations=2,
    )

    return SequentialAgent(
        name="birthday_gift_pipeline",
        description=(
            "End-to-end birthday gift recommendation pipeline combining parallel calendar + "
            "memory research with a self-evaluating gift ideation refinement loop."
        ),
        sub_agents=[parallel_research_stage, gift_refinement_loop],
    )


def build_gift_scout_coordinator(settings: AppSettings) -> LlmAgent:
    """Construct the root Coordinator agent with HITL-gated external action tools."""
    # Mandatory Human-in-the-Loop confirmation gates on high-stakes write/purchase tools.
    confirmed_reminder_tool = FunctionTool(
        func=schedule_birthday_reminder_event,
        require_confirmation=True,
    )
    confirmed_reservation_tool = FunctionTool(
        func=reserve_synthetic_gift_order,
        require_confirmation=True,
    )

    return LlmAgent(
        name="gift_scout_coordinator",
        model=settings.model_router.resolve(ModelTaskTier.FAST),
        description=(
            "GiftScout Birthday Gift Concierge coordinator for proactive >=30-day birthday "
            "planning, ongoing interaction capture, and human-confirmed actions."
        ),
        instruction=COORDINATOR_INSTRUCTION,
        tools=[
            fetch_upcoming_birthdays_in_window,
            record_friend_interaction_note,
            retrieve_friend_interaction_memories,
            confirmed_reminder_tool,
            confirmed_reservation_tool,
        ],
        sub_agents=[build_birthday_gift_pipeline(settings)],
        after_agent_callback=schedule_async_session_memory_sync,
    )
