"""Active PII scrubbing pipeline with Google Cloud DLP integration and deterministic local fallback."""

from __future__ import annotations

from dataclasses import dataclass, field
import re
from typing import Any


@dataclass(frozen=True)
class RedactionReport:
    """Summary of PII entities scrubbed from a text string."""

    redacted_text: str
    redactions_count: int
    entity_types_found: list[str] = field(default_factory=list)
    backend: str = "local_regex"


_PII_PATTERNS: tuple[tuple[str, re.Pattern[str], str], ...] = (
    (
        "API_KEY_OR_TOKEN",
        re.compile(
            r"\b(?:AIza[0-9A-Za-z\-_]{20,}|sk-[A-Za-z0-9\-_]{16,}|ghp_[A-Za-z0-9]{20,}|"
            r"ya29\.[0-9A-Za-z\-_]+|Bearer\s+[A-Za-z0-9\-._~+/]+=*)\b"
        ),
        "[REDACTED_SECRET]",
    ),
    (
        "EMAIL_ADDRESS",
        re.compile(r"\b[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}\b"),
        "[REDACTED_EMAIL]",
    ),
    (
        "US_SOCIAL_SECURITY_NUMBER",
        re.compile(r"\b\d{3}-\d{2}-\d{4}\b"),
        "[REDACTED_SSN]",
    ),
    (
        "CREDIT_CARD_NUMBER",
        re.compile(r"\b(?:\d[ -]*?){13,19}\b"),
        "[REDACTED_CARD]",
    ),
    (
        "PHONE_NUMBER",
        re.compile(
            r"(?<!\w)(?:\+?1[-.\s]?)?(?:\(\d{3}\)|\d{3})[-.\s]?\d{3}[-.\s]?\d{4}(?!\w)"
        ),
        "[REDACTED_PHONE]",
    ),
    (
        "STREET_ADDRESS",
        re.compile(
            r"\b\d{1,5}\s+[A-Za-z0-9.\s]{2,40}\s+"
            r"(?:Street|St|Avenue|Ave|Road|Rd|Boulevard|Blvd|Lane|Ln|Drive|Dr|Court|Ct|Way|Terrace|Ter)\b\.?",
            re.IGNORECASE,
        ),
        "[REDACTED_ADDRESS]",
    ),
)

_SENSITIVE_KEY_SUBSTRINGS = (
    "api_key",
    "secret",
    "token",
    "password",
    "authorization",
    "credential",
    "ssn",
    "credit_card",
)


class PiiRedactor:
    """Scrubs sensitive PII and credentials before text reaches logs or persistent memory.

    When `enable_cloud_dlp=True` and a valid `project_id` is provided, invokes the
    Google Cloud Sensitive Data Protection (Cloud DLP) `deidentify_content` API first,
    then runs the deterministic local regex pass as defense-in-depth.
    """

    DEFAULT_DLP_INFO_TYPES: tuple[str, ...] = (
        "EMAIL_ADDRESS",
        "PHONE_NUMBER",
        "STREET_ADDRESS",
        "CREDIT_CARD_NUMBER",
        "US_SOCIAL_SECURITY_NUMBER",
        "GCP_API_KEY",
    )

    def __init__(
        self,
        *,
        project_id: str | None = None,
        enable_cloud_dlp: bool = False,
        dlp_client: Any | None = None,
    ) -> None:
        self._project_id = project_id or ""
        self._enable_cloud_dlp = enable_cloud_dlp
        self._dlp_client = dlp_client

    def _get_dlp_client(self) -> Any | None:
        if not self._enable_cloud_dlp or not self._project_id:
            return None
        if self._dlp_client is not None:
            return self._dlp_client
        try:
            from google.cloud import dlp_v2

            self._dlp_client = dlp_v2.DlpServiceClient()
            return self._dlp_client
        except Exception:
            return None

    def _redact_with_cloud_dlp(self, text: str) -> tuple[str, bool]:
        client = self._get_dlp_client()
        if client is None or not text:
            return text, False
        try:
            parent = f"projects/{self._project_id}/locations/global"
            inspect_config = {
                "info_types": [{"name": t} for t in self.DEFAULT_DLP_INFO_TYPES],
            }
            deidentify_config = {
                "info_type_transformations": {
                    "transformations": [
                        {
                            "primitive_transformation": {
                                "replace_with_info_type_config": {}
                            }
                        }
                    ]
                }
            }
            response = client.deidentify_content(
                request={
                    "parent": parent,
                    "deidentify_config": deidentify_config,
                    "inspect_config": inspect_config,
                    "item": {"value": text},
                }
            )
            return response.item.value, True
        except Exception:
            # Fail safely into deterministic local scrubbing rather than crashing the request.
            return text, False

    def redact_text_with_report(self, text: str) -> RedactionReport:
        """Scrub PII from a string and return both the sanitized text and audit metadata."""
        if not text:
            return RedactionReport(redacted_text=text, redactions_count=0)

        working_text, used_dlp = self._redact_with_cloud_dlp(text)
        total_redactions = 0
        found_types: list[str] = []

        if used_dlp and working_text != text:
            found_types.append("CLOUD_DLP_DEIDENTIFIED")
            total_redactions += 1

        for entity_type, pattern, replacement in _PII_PATTERNS:
            working_text, count = pattern.subn(replacement, working_text)
            if count > 0:
                total_redactions += count
                if entity_type not in found_types:
                    found_types.append(entity_type)

        backend = "cloud_dlp+local_regex" if used_dlp else "local_regex"
        return RedactionReport(
            redacted_text=working_text,
            redactions_count=total_redactions,
            entity_types_found=found_types,
            backend=backend,
        )

    def redact_text(self, text: str) -> str:
        """Return PII-scrubbed text."""
        return self.redact_text_with_report(text).redacted_text

    def redact_payload(self, value: Any) -> Any:
        """Recursively scrub strings and sensitive keys across arbitrary JSON-like structures."""
        if isinstance(value, str):
            return self.redact_text(value)
        if isinstance(value, list):
            return [self.redact_payload(item) for item in value]
        if isinstance(value, tuple):
            return [self.redact_payload(item) for item in value]
        if isinstance(value, dict):
            sanitized: dict[str, Any] = {}
            for key, item in value.items():
                key_str = str(key)
                if any(token in key_str.lower() for token in _SENSITIVE_KEY_SUBSTRINGS):
                    sanitized[key_str] = "[REDACTED_SECRET]"
                else:
                    sanitized[key_str] = self.redact_payload(item)
            return sanitized
        return value
