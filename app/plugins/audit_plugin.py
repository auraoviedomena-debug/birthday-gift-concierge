"""ADK BasePlugin capturing explicit Intent vs. Outcome telemetry with PII redaction."""

from __future__ import annotations

from collections import deque
import logging
import time
from typing import Any

from google.adk.agents.callback_context import CallbackContext
from google.adk.models.llm_request import LlmRequest
from google.adk.models.llm_response import LlmResponse
from google.adk.plugins.base_plugin import BasePlugin
from google.adk.tools.base_tool import BaseTool
from google.adk.tools.tool_context import ToolContext

from ..observability.pii_redactor import PiiRedactor
from ..observability.structured_logging import StructuredJsonLogger, get_structured_logger


class ObservabilityAuditPlugin(BasePlugin):
    """Logs explicit INTENT before every tool/model invocation and ACTUAL OUTCOME afterwards.

    Every logged payload is actively scrubbed for PII and correlated with the active
    OpenTelemetry `trace_id` and `span_id`.
    """

    def __init__(
        self,
        *,
        name: str = "observability_audit_plugin",
        logger: StructuredJsonLogger | None = None,
        redactor: PiiRedactor | None = None,
        max_audit_entries: int = 200,
    ) -> None:
        super().__init__(name=name)
        self._redactor = redactor or PiiRedactor()
        self._logger = logger or get_structured_logger(
            "gift_scout.audit", redactor=self._redactor
        )
        self._start_times: dict[str, float] = {}
        self._audit_trail: deque[dict[str, Any]] = deque(maxlen=max_audit_entries)

    @property
    def audit_trail(self) -> list[dict[str, Any]]:
        """Return recent intent/outcome audit records (for inspection and tests)."""
        return list(self._audit_trail)

    @staticmethod
    def _context_ids(ctx: Any) -> tuple[str | None, str | None, str | None]:
        invocation_id = getattr(ctx, "invocation_id", None)
        agent_name = getattr(ctx, "agent_name", None)
        session = getattr(ctx, "session", None)
        session_id = getattr(session, "id", None) if session is not None else None
        return session_id, invocation_id, agent_name

    async def before_model_callback(
        self,
        *,
        callback_context: CallbackContext,
        llm_request: LlmRequest,
    ) -> LlmResponse | None:
        """Record model invocation INTENT before sending the prompt to Gemini."""
        session_id, invocation_id, agent_name = self._context_ids(callback_context)
        key = f"model:{invocation_id}:{agent_name}"
        self._start_times[key] = time.perf_counter()

        model_name = getattr(llm_request, "model", None) or "unknown"
        contents = getattr(llm_request, "contents", None) or []
        record = self._logger.log_intent(
            action_type="model",
            target=str(model_name),
            intended_input={"message_count": len(contents)},
            agent_name=agent_name,
            session_id=session_id,
            invocation_id=invocation_id,
            model=str(model_name),
        )
        self._audit_trail.append(record)
        return None

    async def after_model_callback(
        self,
        *,
        callback_context: CallbackContext,
        llm_response: LlmResponse,
    ) -> LlmResponse | None:
        """Record actual model invocation OUTCOME and token/latency metadata."""
        session_id, invocation_id, agent_name = self._context_ids(callback_context)
        key = f"model:{invocation_id}:{agent_name}"
        start = self._start_times.pop(key, time.perf_counter())
        latency_ms = (time.perf_counter() - start) * 1000.0

        usage = getattr(llm_response, "usage_metadata", None)
        prompt_tokens = getattr(usage, "prompt_token_count", None) if usage else None
        output_tokens = getattr(usage, "candidates_token_count", None) if usage else None
        model_version = getattr(llm_response, "model_version", None) or "unknown"

        record = self._logger.log_outcome(
            action_type="model",
            target=str(model_version),
            outcome_status="success",
            actual_outcome={
                "prompt_tokens": prompt_tokens,
                "output_tokens": output_tokens,
                "has_content": getattr(llm_response, "content", None) is not None,
            },
            latency_ms=latency_ms,
            agent_name=agent_name,
            session_id=session_id,
            invocation_id=invocation_id,
            model=str(model_version),
        )
        self._audit_trail.append(record)
        return None

    async def on_model_error_callback(
        self,
        *,
        callback_context: CallbackContext,
        llm_request: LlmRequest,
        error: Exception,
    ) -> LlmResponse | None:
        """Record failed model OUTCOME with exception class and elapsed latency."""
        session_id, invocation_id, agent_name = self._context_ids(callback_context)
        key = f"model:{invocation_id}:{agent_name}"
        start = self._start_times.pop(key, time.perf_counter())
        latency_ms = (time.perf_counter() - start) * 1000.0

        model_name = getattr(llm_request, "model", None) or "unknown"
        record = self._logger.log_outcome(
            action_type="model",
            target=str(model_name),
            outcome_status="error",
            actual_outcome={"error_type": type(error).__name__, "error": str(error)},
            latency_ms=latency_ms,
            agent_name=agent_name,
            session_id=session_id,
            invocation_id=invocation_id,
            model=str(model_name),
            level=logging.ERROR,
        )
        self._audit_trail.append(record)
        return None

    async def before_tool_callback(
        self,
        *,
        tool: BaseTool,
        tool_args: dict[str, Any],
        tool_context: ToolContext,
    ) -> dict[str, Any] | None:
        """Record explicit tool INTENT and sanitized arguments before tool execution."""
        session_id, invocation_id, agent_name = self._context_ids(tool_context)
        key = f"tool:{invocation_id}:{tool.name}"
        self._start_times[key] = time.perf_counter()

        record = self._logger.log_intent(
            action_type="tool",
            target=tool.name,
            intended_input={"tool_args": self._redactor.redact_payload(tool_args)},
            agent_name=agent_name,
            session_id=session_id,
            invocation_id=invocation_id,
        )
        self._audit_trail.append(record)
        return None

    async def after_tool_callback(
        self,
        *,
        tool: BaseTool,
        tool_args: dict[str, Any],
        tool_context: ToolContext,
        result: dict[str, Any],
    ) -> dict[str, Any] | None:
        """Record actual tool OUTCOME (including guided errors) and compare with intent."""
        del tool_args  # Already recorded in before_tool_callback.
        session_id, invocation_id, agent_name = self._context_ids(tool_context)
        key = f"tool:{invocation_id}:{tool.name}"
        start = self._start_times.pop(key, time.perf_counter())
        latency_ms = (time.perf_counter() - start) * 1000.0

        result_status = result.get("status", "success") if isinstance(result, dict) else "success"
        record = self._logger.log_outcome(
            action_type="tool",
            target=tool.name,
            outcome_status=str(result_status),
            actual_outcome={
                "status": result_status,
                "error_code": result.get("error_code") if isinstance(result, dict) else None,
                "result_keys": sorted(result.keys()) if isinstance(result, dict) else [],
            },
            latency_ms=latency_ms,
            agent_name=agent_name,
            session_id=session_id,
            invocation_id=invocation_id,
            level=logging.WARNING if result_status == "error" else logging.INFO,
        )
        self._audit_trail.append(record)
        return None

    async def on_tool_error_callback(
        self,
        *,
        tool: BaseTool,
        tool_args: dict[str, Any],
        tool_context: ToolContext,
        error: Exception,
    ) -> dict[str, Any] | None:
        """Capture unexpected tool exceptions and convert them into guided recovery dicts."""
        del tool_args
        session_id, invocation_id, agent_name = self._context_ids(tool_context)
        key = f"tool:{invocation_id}:{tool.name}"
        start = self._start_times.pop(key, time.perf_counter())
        latency_ms = (time.perf_counter() - start) * 1000.0

        record = self._logger.log_outcome(
            action_type="tool",
            target=tool.name,
            outcome_status="exception",
            actual_outcome={"error_type": type(error).__name__, "error": str(error)},
            latency_ms=latency_ms,
            agent_name=agent_name,
            session_id=session_id,
            invocation_id=invocation_id,
            level=logging.ERROR,
        )
        self._audit_trail.append(record)
        return {
            "status": "error",
            "error_code": "UNEXPECTED_TOOL_FAILURE",
            "message": f"Tool '{tool.name}' encountered an unexpected error ({type(error).__name__}).",
            "recovery_instructions": (
                "Verify the arguments against the tool schema and retry once, or explain the "
                "temporary failure cleanly to the user."
            ),
            "retryable": True,
        }
