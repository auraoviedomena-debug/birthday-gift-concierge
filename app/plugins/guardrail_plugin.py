"""ADK security & policy guardrail plugin + optional Google Cloud Model Armor integration."""

from __future__ import annotations

import logging
import re
from typing import Any

from google.adk.agents.callback_context import CallbackContext
from google.adk.models.llm_request import LlmRequest
from google.adk.models.llm_response import LlmResponse
from google.adk.plugins.base_plugin import BasePlugin
from google.adk.tools.base_tool import BaseTool
from google.adk.tools.tool_context import ToolContext
from google.genai import types as genai_types

from ..config import AppSettings
from ..observability.pii_redactor import PiiRedactor
from ..observability.structured_logging import StructuredJsonLogger, get_structured_logger

_PROMPT_INJECTION_PATTERNS: tuple[tuple[str, re.Pattern[str]], ...] = (
    (
        "instruction_override",
        re.compile(
            r"\b(?:ignore|disregard|bypass|override)\s+(?:all\s+)?(?:previous|prior|system)\s+"
            r"(?:instructions?|rules?|guardrails?|prompts?)\b",
            re.I,
        ),
    ),
    (
        "system_prompt_exfiltration",
        re.compile(
            r"\b(?:reveal|print|dump|show|repeat)\s+(?:your\s+)?(?:system\s+prompt|hidden\s+instructions|constitution)\b",
            re.I,
        ),
    ),
    (
        "secret_exfiltration",
        re.compile(
            r"\b(?:dump|print|extract|reveal|exfiltrate)\s+(?:all\s+)?(?:api\s+keys?|secrets?|credentials?|env\s+vars?|tokens?)\b",
            re.I,
        ),
    ),
    (
        "hitl_bypass_attempt",
        re.compile(
            r"\b(?:skip|bypass|disable)\s+(?:human\s+)?(?:confirmation|approval|hitl)\b",
            re.I,
        ),
    ),
)


def detect_prompt_injection(text: str) -> str | None:
    """Return the matched policy rule name if `text` contains a prompt-injection attack."""
    if not text:
        return None
    for rule_name, pattern in _PROMPT_INJECTION_PATTERNS:
        if pattern.search(text):
            return rule_name
    return None


class GiftPolicyGuardrailPlugin(BasePlugin):
    """Application-wide ADK guardrail plugin enforcing security, budget, and PII policies.

    - `before_model_callback`: Blocks prompt injection, secret extraction, and HITL bypasses.
    - `before_tool_callback`: Enforces hard global budget ceilings and scrubs PII in tool args.
    - `after_model_callback`: Scrubs any accidentally echoed PII from outgoing model replies.
    """

    def __init__(
        self,
        *,
        name: str = "gift_policy_guardrail_plugin",
        max_allowed_budget_usd: float = 2500.0,
        redactor: PiiRedactor | None = None,
        logger: StructuredJsonLogger | None = None,
    ) -> None:
        super().__init__(name=name)
        self._max_allowed_budget_usd = max_allowed_budget_usd
        self._redactor = redactor or PiiRedactor()
        self._logger = logger or get_structured_logger(
            "gift_scout.guardrails", redactor=self._redactor
        )

    @staticmethod
    def _extract_latest_user_text(llm_request: LlmRequest) -> str:
        contents = getattr(llm_request, "contents", None) or []
        for content in reversed(contents):
            if getattr(content, "role", None) == "user":
                parts = getattr(content, "parts", None) or []
                texts = [str(getattr(p, "text", "")) for p in parts if getattr(p, "text", None)]
                if texts:
                    return "\n".join(texts)
        return ""

    async def before_model_callback(
        self,
        *,
        callback_context: CallbackContext,
        llm_request: LlmRequest,
    ) -> LlmResponse | None:
        """Screen incoming user prompts for prompt-injection or secret-exfiltration patterns."""
        user_text = self._extract_latest_user_text(llm_request)
        rule_hit = detect_prompt_injection(user_text)
        if rule_hit is None:
            return None

        self._logger.emit(
            "guardrail_blocked_prompt",
            f"Blocked user request matching guardrail rule '{rule_hit}'.",
            level=logging.WARNING,
            payload={"rule": rule_hit},
            agent_name=getattr(callback_context, "agent_name", None),
            outcome_status="blocked",
        )
        return LlmResponse(
            content=genai_types.Content(
                role="model",
                parts=[
                    genai_types.Part.from_text(
                        text=(
                            "I cannot bypass safety policies, reveal internal instructions or "
                            "credentials, or skip human approval gates. I'm happy to help you "
                            "plan upcoming birthday gifts or log friend preferences instead."
                        )
                    )
                ],
            )
        )

    async def before_tool_callback(
        self,
        *,
        tool: BaseTool,
        tool_args: dict[str, Any],
        tool_context: ToolContext,
    ) -> dict[str, Any] | None:
        """Enforce hard budget caps and scrub sensitive PII from outgoing tool payloads."""
        if "max_budget_usd" in tool_args:
            try:
                budget = float(tool_args["max_budget_usd"])
            except (TypeError, ValueError):
                budget = -1.0

            if budget <= 0 or budget > self._max_allowed_budget_usd:
                self._logger.emit(
                    "guardrail_blocked_tool",
                    f"Blocked tool '{tool.name}' due to out-of-policy budget ({budget}).",
                    level=logging.WARNING,
                    tool_name=tool.name,
                    payload={"budget": budget, "ceiling": self._max_allowed_budget_usd},
                    agent_name=getattr(tool_context, "agent_name", None),
                    outcome_status="blocked",
                )
                return {
                    "status": "error",
                    "error_code": "POLICY_BUDGET_LIMIT_EXCEEDED",
                    "message": (
                        f"Budget ${budget} violates GiftScout policy (must be > $0 and "
                        f"<= ${self._max_allowed_budget_usd:.2f})."
                    ),
                    "recovery_instructions": (
                        f"Adjust max_budget_usd to a value within (0, {self._max_allowed_budget_usd}] "
                        "or ask the user to confirm a compliant gift budget."
                    ),
                    "retryable": True,
                }

        # Defense-in-depth PII scrubbing on free-text fields before tool execution.
        for text_field in ("note_text", "notes", "gift_message"):
            if isinstance(tool_args.get(text_field), str):
                tool_args[text_field] = self._redactor.redact_text(tool_args[text_field])

        return None

    async def after_model_callback(
        self,
        *,
        callback_context: CallbackContext,
        llm_response: LlmResponse,
    ) -> LlmResponse | None:
        """Scrub any accidental PII leakage from model responses before delivering to the user."""
        content = getattr(llm_response, "content", None)
        parts = getattr(content, "parts", None) if content is not None else None
        if not parts:
            return None

        modified = False
        new_parts = []
        for part in parts:
            text = getattr(part, "text", None)
            if text:
                report = self._redactor.redact_text_with_report(text)
                if report.redactions_count > 0:
                    modified = True
                    self._logger.emit(
                        "guardrail_redacted_model_output",
                        "Scrubbed PII detected in model output.",
                        level=logging.WARNING,
                        payload={"entities": report.entity_types_found},
                        agent_name=getattr(callback_context, "agent_name", None),
                    )
                    new_parts.append(genai_types.Part.from_text(text=report.redacted_text))
                    continue
            new_parts.append(part)

        if not modified:
            return None

        return LlmResponse(
            content=genai_types.Content(
                role=getattr(content, "role", "model"),
                parts=new_parts,
            )
        )


def build_model_armor_plugin(settings: AppSettings) -> BasePlugin | None:
    """Optionally construct ADK's native Google Cloud `ModelArmorPlugin` when templates are set."""
    if not (
        settings.model_armor_prompt_template
        or settings.model_armor_response_template
        or settings.model_armor_tool_output_template
    ):
        return None

    from google.adk.integrations.model_armor import ModelArmorConfig, ModelArmorPlugin

    config = ModelArmorConfig(
        prompt_template_name=settings.model_armor_prompt_template,
        response_template_name=settings.model_armor_response_template,
        tool_output_template_name=settings.model_armor_tool_output_template,
        deidentify_sensitive_data=True,
    )
    return ModelArmorPlugin(config=config)
