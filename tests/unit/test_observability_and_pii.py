"""Unit tests for structured JSON logging, intent-vs-outcome capture, tracing, and PII redaction."""

from __future__ import annotations

import io
import json
import unittest

from app.observability.pii_redactor import PiiRedactor
from app.observability.structured_logging import StructuredJsonLogger
from app.observability.tracing import (
    clear_fallback_recorded_spans,
    current_trace_context,
    get_fallback_recorded_spans,
    trace_span,
)


class _FakeDlpResponse:
    class _Item:
        def __init__(self, value: str) -> None:
            self.value = value

    def __init__(self, value: str) -> None:
        self.item = self._Item(value)


class _FakeDlpClient:
    def __init__(self) -> None:
        self.calls: list[dict[str, object]] = []

    def deidentify_content(self, request: dict[str, object]) -> _FakeDlpResponse:
        self.calls.append(request)
        raw = str(request["item"]["value"])  # type: ignore[index]
        return _FakeDlpResponse(raw.replace("secret-person@example.org", "[EMAIL_ADDRESS]"))


class TestObservabilityAndPii(unittest.TestCase):
    """Verify structured JSON logging, trace correlation, intent-vs-outcome, and PII redaction."""

    def test_pii_redactor_scrubs_all_sensitive_patterns_and_nested_payloads(self) -> None:
        redactor = PiiRedactor()
        synthetic_token = "AIza" + "SyFakeSyntheticKey1234567890"
        raw = (
            "Ship to 742 Evergreen Terrace, call (415) 555-0192, email alex.doe@example.com, "
            f"SSN 123-45-6789, card 4111-1111-1111-1111, token {synthetic_token}."
        )
        report = redactor.redact_text_with_report(raw)
        self.assertGreaterEqual(report.redactions_count, 5)
        self.assertNotIn("742 Evergreen Terrace", report.redacted_text)
        self.assertNotIn("555-0192", report.redacted_text)
        self.assertNotIn("alex.doe@example.com", report.redacted_text)
        self.assertNotIn("123-45-6789", report.redacted_text)
        self.assertNotIn("4111-1111-1111-1111", report.redacted_text)
        self.assertNotIn(synthetic_token, report.redacted_text)

        payload = {
            "api_key": "should-never-appear",
            "nested": {"note": "Contact maya@example.com"},
        }
        scrubbed = redactor.redact_payload(payload)
        self.assertEqual(scrubbed["api_key"], "[REDACTED_SECRET]")
        self.assertEqual(scrubbed["nested"]["note"], "Contact [REDACTED_EMAIL]")

    def test_pii_redactor_uses_cloud_dlp_client_when_enabled(self) -> None:
        fake_dlp = _FakeDlpClient()
        redactor = PiiRedactor(
            project_id="synthetic-test-project",
            enable_cloud_dlp=True,
            dlp_client=fake_dlp,
        )
        report = redactor.redact_text_with_report("Reach out to secret-person@example.org")
        self.assertEqual(len(fake_dlp.calls), 1)
        self.assertEqual(report.backend, "cloud_dlp+local_regex")
        self.assertNotIn("secret-person@example.org", report.redacted_text)

    def test_structured_json_logger_emits_intent_vs_outcome_correlated_with_trace(self) -> None:
        clear_fallback_recorded_spans()
        stream = io.StringIO()
        logger = StructuredJsonLogger(
            name="gift_scout.test_obs",
            redactor=PiiRedactor(),
            stream=stream,
        )

        with trace_span("root.invocation", attributes={"session_id": "sess_123"}):
            outer_ctx = current_trace_context()
            with trace_span("tool.search_synthetic_gift_catalog"):
                inner_ctx = current_trace_context()
                self.assertEqual(outer_ctx.trace_id, inner_ctx.trace_id)
                self.assertNotEqual(outer_ctx.span_id, inner_ctx.span_id)

                logger.log_intent(
                    action_type="tool",
                    target="search_synthetic_gift_catalog",
                    intended_input={"email": "user@example.com", "max_budget_usd": 120.0},
                    agent_name="gift_strategist_agent",
                    session_id="sess_123",
                )
                logger.log_outcome(
                    action_type="tool",
                    target="search_synthetic_gift_catalog",
                    outcome_status="success",
                    actual_outcome={"matches_count": 3},
                    latency_ms=14.25,
                    agent_name="gift_strategist_agent",
                    session_id="sess_123",
                )

        lines = [json.loads(line) for line in stream.getvalue().strip().splitlines()]
        self.assertEqual(len(lines), 2)
        intent_log, outcome_log = lines
        self.assertEqual(intent_log["event_type"], "tool_intent")
        self.assertEqual(intent_log["payload"]["phase"], "intent")
        self.assertEqual(intent_log["payload"]["intended_input"]["email"], "[REDACTED_EMAIL]")
        self.assertEqual(outcome_log["event_type"], "tool_outcome")
        self.assertEqual(outcome_log["payload"]["phase"], "outcome")
        self.assertEqual(outcome_log["outcome_status"], "success")
        self.assertEqual(intent_log["trace_id"], outcome_log["trace_id"])
        self.assertEqual(intent_log["span_id"], outcome_log["span_id"])

        spans = get_fallback_recorded_spans()
        if spans:
            self.assertEqual(len(spans), 2)
            self.assertEqual(spans[0].parent_span_id, spans[1].span_id)


if __name__ == "__main__":
    unittest.main()
