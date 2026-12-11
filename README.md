# GiftScout — Birthday Gift Concierge Agent

> **Strictly Synthetic Public Demo:** All friends, birthdays, ongoing interaction memories, past gifts, and catalog items in this repository are **100% synthetic**. No real personal data, internal systems, or hardcoded API keys exist in this repository.

**GiftScout** (`birthday-gift-concierge`) is a multi-agent **Concierge Agent** built with the **Google Agent Development Kit (ADK)** in Python. It pulls friends' upcoming birthdays from a calendar **at least one month (30 days) in advance**, retrieves ongoing interaction memories from a persistent vector-backed store, synthesizes budget-compliant and allergy-safe gift ideas using strategic Gemini 4 model routing, self-evaluates every plan before responding, and gates calendar writes and gift reservations behind explicit Human-in-the-Loop (HITL) confirmations.

---

## Architecture

```mermaid
flowchart TD
    User["User / Weekly Cloud Scheduler (Pub/Sub)"] --> Guardrails["ADK Plugins: ModelArmor (optional) + GiftPolicyGuardrailPlugin + ObservabilityAuditPlugin"]
    Guardrails --> Coordinator["gift_scout_coordinator (LlmAgent · gemini-4-hydrogen)"]

    Coordinator -->|Log note| NoteTool["record_friend_interaction_note (PII Scrubbed)"]
    NoteTool -.->|Non-blocking asyncio task| Consolidator["AsyncMemoryConsolidator → SQLite/Vector Store"]

    Coordinator -->|High-stakes actions| HITL["ADK FunctionTool (require_confirmation=True)<br/>schedule_birthday_reminder_event · reserve_synthetic_gift_order"]

    Coordinator -->|Gift planning| Pipeline["birthday_gift_pipeline (SequentialAgent)"]
    subgraph Pipeline
        Parallel["parallel_research_stage (ParallelAgent)"]
        Parallel --> CalScout["calendar_scout_agent (gemini-4-hydrogen)<br/>fetch_upcoming_birthdays_in_window (>=30d)"]
        Parallel --> MemAgent["relationship_memory_agent (gemini-4-hydrogen)<br/>PreloadMemoryTool + retrieve_friend_interaction_memories + check_past_gifts_for_duplicates"]

        Parallel --> Loop["gift_refinement_loop (LoopAgent · max_iterations=2)"]
        Loop --> Strategist["gift_strategist_agent (gemini-4-carbon)<br/>search_synthetic_gift_catalog"]
        Strategist --> Critic["gift_quality_critic_agent (gemini-4-hydrogen)<br/>Structured QualityCritiqueResult"]
        Critic --> Escalator["QualityEscalationChecker (BaseAgent)"]
    end

    Guardrails -.-> Telemetry["OpenTelemetry Tracing (Cloud Trace) + Structured JSON Logs (PII Redacted)"]
```

---

## Strategic Non-Deprecated Model Routing

GiftScout enforces a non-deprecated model allowlist in [`app/config.py`](app/config.py) (`ModelRouter` + `assert_model_not_deprecated`), rejecting retired or near-retirement model families (`gemini-1.5-*`, `gemini-2.0-*`, `gemini-2.5-*`, `gemini-3.5-flash`, `gemini-4-argon`, `text-embedding-005`).

| Routing Tier | Default GA Model | Lifecycle Status | Assigned Responsibilities |
| --- | --- | --- | --- |
| `FAST` | `gemini-4-hydrogen` | GA (no announced retirement) | Root coordinator triage, calendar scout, memory retrieval, self-eval critic, compaction summarizer, ADK eval judge |
| `BALANCED` | `gemini-4-neon` | GA (no announced retirement) | Structured preference consolidation |
| `REASONING` | `gemini-4-carbon` | GA (no announced retirement) | Frontier multi-constraint gift ideation (`gift_strategist_agent`) |
| `EMBEDDING` | `gemini-embedding-001` | Active (retirement no sooner than May 2028) | Semantic interaction vector retrieval / Vertex AI Vector Search |

---

## AgentOps Rubric Traceability Matrix

| Category | Criterion | Code Evidence |
| --- | --- | --- |
| **1. Tool & Interface Design** | Comprehensive Tool Docstrings | [`app/tools/calendar_tools.py`](app/tools/calendar_tools.py), [`app/tools/memory_tools.py`](app/tools/memory_tools.py), [`app/tools/gift_tools.py`](app/tools/gift_tools.py) |
| | Descriptive Naming | `fetch_upcoming_birthdays_in_window`, `retrieve_friend_interaction_memories`, `record_friend_interaction_note`, `check_past_gifts_for_duplicates`, `search_synthetic_gift_catalog`, `schedule_birthday_reminder_event`, `reserve_synthetic_gift_order` |
| | Explicit JSON Schemas | Strict Pydantic v2 models (`extra="forbid"`) + `export_tool_json_schemas()` in [`app/schemas.py`](app/schemas.py) |
| | Guided Error Handling | `GuidedToolError` with `error_code`, `recovery_instructions`, and `valid_examples` across all tools |
| **2. Context & Memory** | Robust System Instructions | Constitutional prompt in [`app/prompts.py`](app/prompts.py) |
| | History Compaction | `EventsCompactionConfig` (`LlmEventSummarizer`) + `ContextCacheConfig` + `SlidingWindowCompactor` in [`app/memory/compaction.py`](app/memory/compaction.py) and [`app/agent.py`](app/agent.py) |
| | Persistent Session State | SQLite/Vector `FriendMemoryStore` + `VertexAiVectorSearchAdapter` ([`app/memory/store.py`](app/memory/store.py)) and `DatabaseSessionService` / `VertexAiSessionService` / `VertexAiMemoryBankService` ([`app/memory/session_factory.py`](app/memory/session_factory.py)) |
| | Async Memory Operations | Non-blocking `AsyncMemoryConsolidator` (`asyncio.Queue` + worker task) in [`app/memory/async_consolidator.py`](app/memory/async_consolidator.py) + `schedule_async_session_memory_sync` callback |
| **3. Orchestration & Logic** | Multi-Agent Patterns | Coordinator (`LlmAgent`) + `SequentialAgent` + `ParallelAgent` + `LoopAgent` + custom `QualityEscalationChecker(BaseAgent)` in [`app/agents/orchestration.py`](app/agents/orchestration.py) |
| | Strategic Model Routing | `ModelRouter` (`gemini-4-hydrogen` / `gemini-4-neon` / `gemini-4-carbon`) in [`app/config.py`](app/config.py) |
| | Guardrails & Policy Plugins | `GiftPolicyGuardrailPlugin` + optional Google Cloud `ModelArmorPlugin` ([`app/plugins/guardrail_plugin.py`](app/plugins/guardrail_plugin.py)) + in-loop `gift_quality_critic_agent` self-eval |
| | Human-in-the-Loop Hooks | ADK `FunctionTool(..., require_confirmation=True)` + `ResumabilityConfig(is_resumable=True)` on calendar writes & gift reservations |
| **4. Observability & Tracing** | Structured JSON Logging | Cloud Logging–compatible `StructuredJsonLogger` (zero bare prints) in [`app/observability/structured_logging.py`](app/observability/structured_logging.py) |
| | Intent vs. Outcome Capture | `ObservabilityAuditPlugin` logging explicit `intent` (`before_*`) and `outcome` (`after_*` / `on_*_error`) in [`app/plugins/audit_plugin.py`](app/plugins/audit_plugin.py) |
| | Distributed Tracing | OpenTelemetry SDK + Cloud Trace exporter (`otel_to_cloud=True`) correlated with logs in [`app/observability/tracing.py`](app/observability/tracing.py) and [`app/server.py`](app/server.py) |
| | PII Redaction | `PiiRedactor` supporting Google Cloud DLP (`google-cloud-dlp`) + deterministic regex scrubbing across logs & memory in [`app/observability/pii_redactor.py`](app/observability/pii_redactor.py) |
| **5. Infrastructure & CI/CD** | Automated Evaluation Suites | Golden ADK eval dataset ([`tests/eval/evalsets/birthday_gift_concierge.evalset.json`](tests/eval/evalsets/birthday_gift_concierge.evalset.json), [`tests/eval/eval_config.json`](tests/eval/eval_config.json)) + regression & unit test suites ([`tests/`](tests/)) |
| | Infrastructure as Code | Terraform IaC ([`deployment/terraform/`](deployment/terraform/)), [`Dockerfile`](Dockerfile), [`pyproject.toml`](pyproject.toml) (`[tool.agents-cli]`), [`Makefile`](Makefile), and GitHub Actions CI ([`.github/workflows/ci.yml`](.github/workflows/ci.yml)) |
| | Secure Secret Management | Google Cloud Secret Manager loader `SecretProvider` ([`app/config.py`](app/config.py)), Terraform secret definitions ([`deployment/terraform/secrets.tf`](deployment/terraform/secrets.tf)), `.env.example`, and automated secret-scan tests |

---

## Quickstart

### 1. Local Setup (Synthetic Mode — Zero Credentials Required for Tests)

```bash
git clone https://github.com/<your-username>/birthday-gift-concierge.git
cd birthday-gift-concierge
cp .env.example .env
uv sync --dev
```

### 2. Run Unit & Golden Regression Tests

```bash
uv run pytest tests/unit tests/eval/test_golden_regression.py -v
```

### 3. Interactive ADK Web Playground

Configure `GOOGLE_CLOUD_PROJECT` (Vertex AI) or `GOOGLE_API_KEY` in `.env`, then run:

```bash
uv run adk web .
```

Try these prompts:
- *"Which friends have birthdays coming up at least a month from now, and what gifts do you recommend?"*
- *"I just had coffee with Maya Lin — she wants a quiet ceramic pour-over dripper and still hates floral scents."*
- *"Schedule a reminder 35 days before Maya's birthday and reserve the Precision Electric Gooseneck Pour-Over Kettle."* (Demonstrates HITL confirmation pause!)

### 4. Run ADK Golden Dataset Evaluation

```bash
uv run adk eval app tests/eval/evalsets/birthday_gift_concierge.evalset.json \
  --config_file_path tests/eval/eval_config.json \
  --print_detailed_results
```

### 5. Provision Infrastructure with Terraform

```bash
cp deployment/terraform/terraform.tfvars.example deployment/terraform/terraform.tfvars
# Edit terraform.tfvars with your sandbox GCP project ID
terraform -chdir=deployment/terraform init
terraform -chdir=deployment/terraform plan
terraform -chdir=deployment/terraform apply
```

Store optional external credentials directly in Secret Manager (never in Git):

```bash
gcloud secrets versions add gift-scout-calendar-credentials --data-file=/path/to/oauth_token.json
```
