"""OpenTelemetry distributed tracing setup with Cloud Trace and local exporters."""

from __future__ import annotations

from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import dataclass
import secrets
from typing import Any, Iterator

try:
    from opentelemetry import trace as otel_trace
    from opentelemetry.sdk.resources import Resource
    from opentelemetry.sdk.trace import TracerProvider
    from opentelemetry.sdk.trace.export import (
        BatchSpanProcessor,
        ConsoleSpanExporter,
        SimpleSpanProcessor,
        SpanExporter,
    )

    _OTEL_AVAILABLE = True
except ImportError:  # pragma: no cover - fallback when running in stdlib-only environments
    otel_trace = None  # type: ignore[assignment]
    Resource = None  # type: ignore[assignment]
    TracerProvider = None  # type: ignore[assignment]
    BatchSpanProcessor = None  # type: ignore[assignment]
    ConsoleSpanExporter = None  # type: ignore[assignment]
    SimpleSpanProcessor = None  # type: ignore[assignment]
    SpanExporter = Any  # type: ignore[assignment,misc]
    _OTEL_AVAILABLE = False


@dataclass(frozen=True)
class TraceContextSnapshot:
    """W3C-compatible trace and span identifiers for log correlation."""

    trace_id: str
    span_id: str


_FALLBACK_TRACE_CTX: ContextVar[TraceContextSnapshot | None] = ContextVar(
    "gift_scout_fallback_trace_ctx", default=None
)
_TRACING_CONFIGURED = False


class _FallbackSpan:
    """Lightweight span wrapper mirroring OpenTelemetry's interface when OTel SDK is absent."""

    def __init__(self, name: str, trace_id: str, span_id: str, parent_span_id: str | None) -> None:
        self.name = name
        self.trace_id = trace_id
        self.span_id = span_id
        self.parent_span_id = parent_span_id
        self.attributes: dict[str, Any] = {}
        self.status: str = "OK"
        self.error_message: str | None = None

    def set_attribute(self, key: str, value: Any) -> None:
        self.attributes[key] = value

    def record_exception(self, exc: BaseException) -> None:
        self.status = "ERROR"
        self.error_message = f"{type(exc).__name__}: {exc}"


_FALLBACK_RECORDED_SPANS: list[_FallbackSpan] = []


def get_fallback_recorded_spans() -> list[_FallbackSpan]:
    """Return spans captured by the lightweight fallback tracer (for stdlib test verification)."""
    return list(_FALLBACK_RECORDED_SPANS)


def clear_fallback_recorded_spans() -> None:
    """Clear spans recorded by the lightweight fallback tracer."""
    _FALLBACK_RECORDED_SPANS.clear()


def configure_tracing(
    *,
    service_name: str = "birthday-gift-concierge",
    exporter_type: str = "console",
    project_id: str | None = None,
    custom_exporter: Any | None = None,
) -> Any:
    """Initialize OpenTelemetry TracerProvider linked to Cloud Trace or local exporter."""
    global _TRACING_CONFIGURED
    if not _OTEL_AVAILABLE:
        _TRACING_CONFIGURED = True
        return None

    resource = Resource.create(
        {
            "service.name": service_name,
            "service.namespace": "gift-scout",
            "service.version": "0.1.0",
        }
    )
    provider = TracerProvider(resource=resource)

    exporter = custom_exporter
    if exporter is None:
        if exporter_type == "google_cloud_trace" and project_id:
            try:
                from opentelemetry.exporter.cloud_trace import CloudTraceSpanExporter

                exporter = CloudTraceSpanExporter(project_id=project_id)
            except Exception:
                exporter = ConsoleSpanExporter()
        elif exporter_type == "console":
            exporter = ConsoleSpanExporter()

    if exporter is not None:
        if exporter_type == "google_cloud_trace":
            provider.add_span_processor(BatchSpanProcessor(exporter))
        else:
            provider.add_span_processor(SimpleSpanProcessor(exporter))

    otel_trace.set_tracer_provider(provider)
    _TRACING_CONFIGURED = True
    return provider


def get_tracer(instrumentation_name: str = "birthday_gift_concierge") -> Any:
    """Return an OpenTelemetry tracer (or None in stdlib-only fallback mode)."""
    if _OTEL_AVAILABLE:
        return otel_trace.get_tracer(instrumentation_name)
    return None


def current_trace_context() -> TraceContextSnapshot:
    """Extract the active trace_id and span_id for structured JSON log correlation."""
    if _OTEL_AVAILABLE:
        span = otel_trace.get_current_span()
        ctx = span.get_span_context() if span is not None else None
        if ctx is not None and ctx.is_valid:
            return TraceContextSnapshot(
                trace_id=f"{ctx.trace_id:032x}",
                span_id=f"{ctx.span_id:016x}",
            )

    fallback = _FALLBACK_TRACE_CTX.get()
    if fallback is not None:
        return fallback
    return TraceContextSnapshot(trace_id="0" * 32, span_id="0" * 16)


@contextmanager
def trace_span(
    span_name: str,
    *,
    attributes: dict[str, Any] | None = None,
    instrumentation_name: str = "birthday_gift_concierge",
) -> Iterator[Any]:
    """Create a linked child span (using OpenTelemetry SDK when installed)."""
    if _OTEL_AVAILABLE:
        tracer = otel_trace.get_tracer(instrumentation_name)
        with tracer.start_as_current_span(span_name) as span:
            if attributes:
                for key, value in attributes.items():
                    if value is not None:
                        span.set_attribute(key, str(value) if not isinstance(value, (bool, int, float, str)) else value)
            try:
                yield span
            except Exception as exc:
                span.record_exception(exc)
                raise
        return

    parent = _FALLBACK_TRACE_CTX.get()
    trace_id = parent.trace_id if parent is not None else secrets.token_hex(16)
    span_id = secrets.token_hex(8)
    span = _FallbackSpan(
        name=span_name,
        trace_id=trace_id,
        span_id=span_id,
        parent_span_id=parent.span_id if parent is not None else None,
    )
    if attributes:
        for key, value in attributes.items():
            if value is not None:
                span.set_attribute(key, value)
    token = _FALLBACK_TRACE_CTX.set(TraceContextSnapshot(trace_id=trace_id, span_id=span_id))
    try:
        yield span
    except Exception as exc:
        span.record_exception(exc)
        raise
    finally:
        _FALLBACK_RECORDED_SPANS.append(span)
        _FALLBACK_TRACE_CTX.reset(token)
