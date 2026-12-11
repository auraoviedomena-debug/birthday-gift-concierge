# DESIGN_SPEC.md — GiftScout (Birthday Gift Concierge Agent)

## Overview

**GiftScout** (`birthday-gift-concierge`) is a strictly synthetic multi-agent **Concierge Agent** built with the **Google Agent Development Kit (ADK)** in Python. It solves a practical personal-planning problem: tracking friends' birthdays across the year and proactively generating thoughtful, non-repetitive, personalized gift recommendations **at least 30 days in advance** based on ongoing interaction memories.

> **Public Repository Security Boundary:** All friends, birthdays, interaction histories, and catalog entries in this repository are **100% synthetic/fictional**. Zero real personal data, internal systems, or hardcoded credentials exist anywhere in the codebase.

## Example Use Cases

1. **Proactive Monthly Birthday Scan (`>= 30` days out):**
   - *User:* "Who has a birthday coming up at least a month from now, and what should I get them?"
   - *Flow:* Coordinator delegates to `birthday_gift_pipeline` (`SequentialAgent`). `calendar_scout_agent` fetches birthdays in the `[30, 60]` day planning window (flagging any `< 30` day urgent birthdays separately), `relationship_memory_agent` retrieves semantic interaction notes + past gifts, `gift_strategist_agent` (`gemini-4-carbon`) synthesizes personalized ranked recommendations, and `gift_quality_critic_agent` (`gemini-4-hydrogen`) audits the plan inside a `LoopAgent` before responding.
2. **Continuous Interaction Capture (Non-blocking Memory Consolidation):**
   - *User:* "Had coffee with Maya Lin today — she mentioned she wants a gooseneck pour-over kettle and hates overly floral scents."
   - *Flow:* Coordinator calls `record_friend_interaction_note`, scrubs PII before persistence, and queues non-blocking background consolidation in `AsyncMemoryConsolidator` so the UI returns immediately while structured preference facts and vector embeddings update asynchronously.
3. **Human-in-the-Loop (HITL) External Actions:**
   - *User:* "Schedule a reminder 35 days before Maya's birthday and reserve the Fellow Stagg kettle."
   - *Flow:* `schedule_birthday_reminder_event` and `reserve_synthetic_gift_order` both trigger ADK `FunctionTool(..., require_confirmation=...)` pauses (`ResumabilityConfig(is_resumable=True)`), requiring explicit human confirmation before mutating calendar events or reserving a synthetic order.

## Architecture & Multi-Agent Patterns

- **Root Coordinator:** `gift_scout_coordinator` (`LlmAgent`, `gemini-4-hydrogen`)
- **Planning Pipeline:** `birthday_gift_pipeline` (`SequentialAgent`)
  - **Stage 1 (`parallel_research_stage`, `ParallelAgent`):**
    - `calendar_scout_agent` (`gemini-4-hydrogen`) — upcoming birthdays in lead window
    - `relationship_memory_agent` (`gemini-4-hydrogen`) — interaction retrieval & duplicate gift checks
  - **Stage 2 (`gift_refinement_loop`, `LoopAgent`, `max_iterations=2`):**
    - `gift_strategist_agent` (`gemini-4-carbon`) — deep multi-constraint gift personalization
    - `gift_quality_critic_agent` (`gemini-4-hydrogen`) — structured self-evaluation (`QualityCritiqueResult`)
    - `quality_escalation_checker` (`BaseAgent`) — stops loop on `verdict == "pass"`

## Strategic Model Routing (Non-Deprecated Gemini 4 GA Models)

All model defaults use current Generally Available Gemini 4 / embedding models with no announced shutdown dates:

| Routing Tier | Default Model | Assigned Roles |
| --- | --- | --- |
| `FAST` | `gemini-4-hydrogen` | Coordinator triage, calendar scouting, memory retrieval, self-eval critic, event compaction summarizer, eval judge |
| `BALANCED` | `gemini-4-neon` | Async preference consolidation & mid-complexity structured extraction |
| `REASONING` | `gemini-4-carbon` | Multi-constraint creative gift synthesis (`gift_strategist_agent`) |
| `EMBEDDING` | `gemini-embedding-001` | Semantic interaction retrieval / Vertex AI Vector Search (retirement no sooner than May 2028) |

## Tools Required

| Tool | Purpose | HITL Confirmation |
| --- | --- | --- |
| `fetch_upcoming_birthdays_in_window` | Pull upcoming birthdays from synthetic/Google Calendar within `[min_days_ahead, max_days_ahead]` (default `30..60`) plus optional urgent `<30d` alerts | No |
| `retrieve_friend_interaction_memories` | Semantic vector + recency retrieval of ongoing interactions, likes, dislikes, allergies, and budget notes | No |
| `record_friend_interaction_note` | Persist a PII-redacted interaction note and enqueue async background profile consolidation | No |
| `check_past_gifts_for_duplicates` | Check historical gift log so recommendations never repeat prior gifts | No |
| `search_synthetic_gift_catalog` | Query synthetic gift catalog filtered by budget, shipping lead time, category, and excluded allergens/dislikes | No |
| `schedule_birthday_reminder_event` | Create a birthday prep reminder event on the calendar | **Yes (`require_confirmation=True`)** |
| `reserve_synthetic_gift_order` | Place a synthetic gift reservation / hold | **Yes (`require_confirmation=True`)** |

## Constraints & Safety Rules

- **Lead-Time Guarantee:** Prioritize birthdays at least `30` days away (`min_days_ahead >= 30`) so shipping and custom orders complete on time; explicitly label `< 30`-day birthdays as urgent/last-minute.
- **Zero Repeat Gifts:** Never recommend an item already recorded in a friend's past gifts history.
- **Allergy & Dislike Safety:** Never recommend gifts conflicting with recorded allergies or dislikes.
- **Budget Guardrail:** Enforce default max budget (`$150.00`) unless explicitly overridden; block negative or runaway amounts (`> $2,500`).
- **PII Protection:** Scrub emails, phone numbers, street addresses, SSNs, credit cards, and API keys via Google Cloud DLP (with local regex fallback) before writing structured logs or long-term memories.
- **Prompt Injection Defense:** Screen user prompts and tool arguments via `GiftPolicyGuardrailPlugin` and optional Google Cloud Model Armor (`ModelArmorPlugin`).
- **Secret Hygiene:** Load external credentials exclusively from Google Cloud Secret Manager (`SecretProvider`); never hardcode secrets.

## Success Criteria

- 100% pass rate on unit tests covering tool schemas, guided error recovery, persistent memory, async consolidation, history compaction, PII redaction, OTEL tracing, intent-vs-outcome logging, guardrails, model routing, and secret scanning.
- Golden evaluation dataset (`tests/eval/evalsets/birthday_gift_concierge.evalset.json`) passes trajectory, rubric quality, and safety thresholds (`>= 0.85`).
- `terraform fmt -check` and `terraform validate` pass cleanly in CI.
