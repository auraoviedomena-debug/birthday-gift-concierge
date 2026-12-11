"""Structured Cloud Logging-compatible JSON logger with trace correlation and PII scrubbing."""

from __future__ import annotations

from datetime import datetime, timezone
import json
import logging
import sys
from typing import Any

from .pii_redactor import PiiRedactor
from .tracing import current_trace_context


class StructuredJsonFormatter(logging.Formatter):
    """Formats every log record as a single-line JSON object compatible with Cloud Logging."""

    def __init__(self, redactor: PiiRedactor | None = None) -> None:
        super().__init__()
        self._redactor = redactor or PiiRedactor()

    def format(self, record: logging.LogRecord) -> str:
        trace_ctx = current_trace_context()
        entry: dict[str, Any] = {
            "timestamp": datetime.now(timezone.utc).isoformat(),
            "severity": record.levelname,
            "logger": record.name,
            "event_type": getattr(record, "event_type", "application_log"),
            "message": self._redactor.redact_text(record.getMessage()),
            "trace_id": getattr(record, "trace_id", None) or trace_ctx.trace_id,
            "span_id": getattr(record, "span_id", None) or trace_ctx.span_id,
        }

        for optional_key in (
            "session_id",
            "invocation_id",
            "agent_name",
            "tool_name",
            "model",
            "latency_ms",
            "outcome_status",
        ):
            val = getattr(record, optional_key, None)
            if val is not None:
                entry[optional_key] = val

        payload = getattr(record, "payload", None)
        if payload is not None:
            entry["payload"] = self._redactor.redact_payload(payload)

        if record.exc_info:
            entry["exception"] = self._redactor.redact_text(
                self.formatException(record.exc_info)
            )

        return json.dumps(entry, default=str, ensure_ascii=False)


class StructuredJsonLogger:
    """High-level structured logger capturing explicit Intent vs. Outcome telemetry."""

    def __init__(
        self,
        name: str = "gift_scout",
        *,
        level: str = "INFO",
        redactor: PiiRedactor | None = None,
        stream: Any | None = None,
    ) -> None:
        self._redactor = redactor or PiiRedactor()
        self._logger = logging.getLogger(name)
        self._logger.setLevel(getattr(logging, level.upper(), logging.INFO))
        self._logger.propagate = False

        if not self._logger.handlers:
            handler = logging.StreamHandler(stream or sys.stdout)
            handler.setFormatter(StructuredJsonFormatter(redactor=self._redactor))
            self._logger.addHandler(handler)

    @property
    def raw_logger(self) -> logging.Logger:
        return self._logger

    def emit(
        self,
        event_type: str,
        message: str,
        *,
        level: int = logging.INFO,
        payload: dict[str, Any] | None = None,
        session_id: str | None = None,
        invocation_id: str | None = None,
        agent_name: str | None = None,
        tool_name: str | None = None,
        model: str | None = None,
        latency_ms: float | None = None,
        outcome_status: str | None = None,
    ) -> dict[str, Any]:
        """Emit a PII-scrubbed structured JSON log record and return the emitted dict."""
        trace_ctx = current_trace_context()
        extra = {
            "event_type": event_type,
            "payload": payload or {},
            "session_id": session_id,
            "invocation_id": invocation_id,
            "agent_name": agent_name,
            "tool_name": tool_name,
            "model": model,
            "latency_ms": round(latency_ms, 2) if latency_ms is not None else None,
            "outcome_status": outcome_status,
            "trace_id": trace_ctx.trace_id,
            "span_id": trace_ctx.span_id,
        }
        self._logger.log(level, message, extra=extra)
        return {
            "event_type": event_type,
            "message": self._redactor.redact_text(message),
            "trace_id": trace_ctx.trace_id,
            "span_id": trace_ctx.span_id,
            "session_id": session_id,
            "agent_name": agent_name,
            "tool_name": tool_name,
            "model": model,
            "latency_ms": extra["latency_ms"],
            "outcome_status": outcome_status,
            "payload": self._redactor.redact_payload(payload or {}),
        }

    def log_intent(
        self,
        *,
        action_type: str,
        target: str,
        intended_input: dict[str, Any],
        agent_name: str | None = None,
        session_id: str | None = None,
        invocation_id: str | None = None,
        model: str | None = None,
    ) -> dict[str, Any]:
        """Explicitly log an agent's INTENDED action BEFORE execution."""
        return self.emit(
            event_type=f"{action_type}_intent",
            message=f"INTENT: {action_type} -> {target}",
            payload={"phase": "intent", "target": target, "intended_input": intended_input},
            agent_name=agent_name,
            tool_name=target if action_type == "tool" else None,
            session_id=session_id,
            invocation_id=invocation_id,
            model=model,
        )

    def log_outcome(
        self,
        *,
        action_type: str,
        target: str,
        outcome_status: str,
        actual_outcome: dict[str, Any],
        latency_ms: float,
        agent_name: str | None = None,
        session_id: str | None = None,
        invocation_id: str | None = None,
        model: str | None = None,
        level: int = logging.INFO,
    ) -> dict[str, Any]:
        """Explicitly log the ACTUAL outcome AFTER execution for intent-vs-outcome auditing."""
        return self.emit(
            event_type=f"{action_type}_outcome",
            message=f"OUTCOME ({outcome_status}): {action_type} -> {target}",
            level=level,
            payload={"phase": "outcome", "target": target, "actual_outcome": actual_outcome},
            agent_name=agent_name,
            tool_name=target if action_type == "tool" else None,
            session_id=session_id,
            invocation_id=invocation_id,
            model=model,
            latency_ms=latency_ms,
            outcome_status=outcome_status,
        )


_LOGGER_CACHE: dict[str, StructuredJsonLogger] = {}


def get_structured_logger(
    name: str = "gift_scout",
    *,
    level: str = "INFO",
    redactor: PiiRedactor | None = None,
) -> StructuredJsonLogger:
    """Return a cached StructuredJsonLogger instance."""
    if name not in _LOGGER_CACHE:
        _LOGGER_CACHE[name] = StructuredJsonLogger(name=name, level=level, redactor=redactor)
    return _LOGGER_CACHE[name]
