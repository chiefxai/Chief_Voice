"""OpenTelemetry setup and safe, low-cardinality instrumentation helpers.

The application emits normal structured JSON logs and adds the current W3C
trace/span identifiers to those records. Exporters are opt-in through the
standard OTLP environment variables; local development does not require a
collector. Instrumentation never records prompts, transcripts, audio, phone
numbers, URLs, credentials, request bodies, or arbitrary exception text.
"""

from __future__ import annotations

from contextlib import contextmanager
import os
import re
import time
from typing import Any, Iterator, Mapping
from uuid import uuid4

_configured = False
_sqlite_instrumented = False
_tracer_provider = None
_meter_provider = None
_logger_provider = None
_tracer = None
_meter = None
_counters: dict[tuple[str, str], Any] = {}
_histograms: dict[tuple[str, str], Any] = {}
_active_http_requests = 0
_peak_http_requests = 0

_ATTRIBUTE_KEY = re.compile(r"^[a-zA-Z][a-zA-Z0-9_.-]{0,62}$")
_SAFE_VALUE = re.compile(r"^[a-zA-Z0-9_.:/{}*-]{1,128}$")


def _safe_attributes(attributes: Mapping[str, object] | None) -> dict[str, object]:
    """Keep only bounded, scalar, non-content telemetry attributes."""
    result: dict[str, object] = {}
    for key, value in (attributes or {}).items():
        if not isinstance(key, str) or not _ATTRIBUTE_KEY.fullmatch(key):
            continue
        if any(word in key.lower() for word in (
            "phone_number", "caller_id", "url", "uri", "token", "secret", "password", "prompt",
            "transcript", "audio_data", "audio_payload", "body", "content", "email",
            "authorization", "cookie",
        )):
            continue
        if isinstance(value, bool):
            result[key] = value
        elif isinstance(value, int) and not isinstance(value, bool):
            result[key] = value
        elif isinstance(value, float) and value == value and abs(value) < 1e12:
            result[key] = value
        elif isinstance(value, str) and _SAFE_VALUE.fullmatch(value):
            result[key] = value
    return result


def _resource_attributes() -> dict[str, str]:
    attributes = {"service.name": os.getenv("OTEL_SERVICE_NAME", "chiefvoice-api")}
    raw = os.getenv("OTEL_RESOURCE_ATTRIBUTES", "")
    for item in raw.split(","):
        key, sep, value = item.partition("=")
        if sep and key.strip() and value.strip() and key.strip() != "service.name":
            attributes[key.strip()] = value.strip()
    return attributes


def _install_providers() -> None:
    """Install SDK providers and attach OTLP exporters when configured."""
    global _tracer_provider, _meter_provider, _logger_provider
    from opentelemetry.sdk.resources import Resource
    from opentelemetry.sdk.trace import TracerProvider
    from opentelemetry.sdk.trace.sampling import ALWAYS_OFF, ALWAYS_ON, ParentBased, TraceIdRatioBased
    from opentelemetry.sdk.trace.export import BatchSpanProcessor
    from opentelemetry.sdk.metrics import MeterProvider
    from opentelemetry.sdk.metrics.export import PeriodicExportingMetricReader

    sampler_name = os.getenv("OTEL_TRACES_SAMPLER", "parentbased_always_on").lower()
    supported_samplers = {
        "always_on", "always_off", "traceidratio", "parentbased_always_on",
        "parentbased_always_off", "parentbased_traceidratio",
    }
    if sampler_name not in supported_samplers:
        raise ValueError("OTEL_TRACES_SAMPLER is not a supported standard sampler")
    ratio = 1.0
    if sampler_name in {"traceidratio", "parentbased_traceidratio"}:
        try:
            ratio = float(os.getenv("OTEL_TRACES_SAMPLER_ARG", "1.0"))
        except ValueError as exc:
            raise ValueError("OTEL_TRACES_SAMPLER_ARG must be between 0 and 1") from exc
        if not 0 <= ratio <= 1:
            raise ValueError("OTEL_TRACES_SAMPLER_ARG must be between 0 and 1")
    ratio_sampler = TraceIdRatioBased(ratio)
    samplers = {
        "always_on": ALWAYS_ON,
        "always_off": ALWAYS_OFF,
        "traceidratio": ratio_sampler,
        "parentbased_always_on": ParentBased(ALWAYS_ON),
        "parentbased_always_off": ParentBased(ALWAYS_OFF),
        "parentbased_traceidratio": ParentBased(ratio_sampler),
    }
    resource = Resource.create(_resource_attributes())
    _tracer_provider = TracerProvider(resource=resource, sampler=samplers[sampler_name])
    _meter_provider = MeterProvider(resource=resource)
    trace_enabled = bool(os.getenv("OTEL_EXPORTER_OTLP_ENDPOINT") or os.getenv("OTEL_EXPORTER_OTLP_TRACES_ENDPOINT"))
    metrics_enabled = bool(os.getenv("OTEL_EXPORTER_OTLP_ENDPOINT") or os.getenv("OTEL_EXPORTER_OTLP_METRICS_ENDPOINT"))
    logs_enabled = bool(os.getenv("OTEL_EXPORTER_OTLP_ENDPOINT") or os.getenv("OTEL_EXPORTER_OTLP_LOGS_ENDPOINT"))
    protocol = os.getenv("OTEL_EXPORTER_OTLP_PROTOCOL", "grpc").lower()
    if (trace_enabled or metrics_enabled or logs_enabled) and protocol not in {"grpc", "http/protobuf", "http"}:
        raise ValueError("OTEL_EXPORTER_OTLP_PROTOCOL must be grpc or http/protobuf")
    if trace_enabled or metrics_enabled:
        if protocol in {"http/protobuf", "http"}:
            if trace_enabled:
                from opentelemetry.exporter.otlp.proto.http.trace_exporter import OTLPSpanExporter as SpanExporter
            if metrics_enabled:
                from opentelemetry.exporter.otlp.proto.http.metric_exporter import OTLPMetricExporter as MetricExporter
        elif protocol == "grpc":
            if trace_enabled:
                from opentelemetry.exporter.otlp.proto.grpc.trace_exporter import OTLPSpanExporter as SpanExporter
            if metrics_enabled:
                from opentelemetry.exporter.otlp.proto.grpc.metric_exporter import OTLPMetricExporter as MetricExporter
        if trace_enabled:
            _tracer_provider.add_span_processor(BatchSpanProcessor(SpanExporter()))
        if metrics_enabled:
            from opentelemetry.sdk.metrics.export import PeriodicExportingMetricReader
            _meter_provider = MeterProvider(resource=resource, metric_readers=[
                PeriodicExportingMetricReader(MetricExporter()),
            ])
    if logs_enabled:
        from opentelemetry.sdk._logs import LoggerProvider
        from opentelemetry.sdk._logs.export import BatchLogRecordProcessor
        if protocol in {"http/protobuf", "http"}:
            from opentelemetry.exporter.otlp.proto.http._log_exporter import OTLPLogExporter
        else:
            from opentelemetry.exporter.otlp.proto.grpc._log_exporter import OTLPLogExporter
        _logger_provider = LoggerProvider(resource=resource)
        _logger_provider.add_log_record_processor(BatchLogRecordProcessor(OTLPLogExporter()))
    from opentelemetry import trace, metrics
    trace.set_tracer_provider(_tracer_provider)
    metrics.set_meter_provider(_meter_provider)


def _redact_http_url_attributes(span: Any, scope: dict[str, Any]) -> None:
    """Remove raw paths/query values (including media tickets) from HTTP spans."""
    if span is None or not span.is_recording():
        return
    attributes = getattr(span, "attributes", {}) or {}
    for key in tuple(attributes):
        if key in {"url.path", "url.full", "url.query", "http.target", "http.url", "http.request.header.authorization"}:
            span.set_attribute(key, "[REDACTED]")
    route = scope.get("route")
    path = getattr(route, "path", None)
    if isinstance(path, str):
        span.set_attribute("http.route", path)


def configure(app: Any) -> None:
    """Configure SDK, optional OTLP exporters, and FastAPI server spans."""
    global _configured, _sqlite_instrumented, _tracer, _meter
    if _configured:
        return
    _configured = True
    if os.getenv("OTEL_SDK_DISABLED", "false").lower() == "true" or os.getenv("VOICE_OTEL_ENABLED", "true").lower() == "false":
        return

    # SDK setup is kept optional at import time for installations that disable
    # telemetry and for environments that only want the standard no-op API.
    try:
        from opentelemetry import metrics, trace
        from opentelemetry.propagate import set_global_textmap
        from opentelemetry.trace.propagation.tracecontext import TraceContextTextMapPropagator
        _install_providers()
        # ChiefVoice uses W3C trace context only. Do not accept or forward baggage.
        set_global_textmap(TraceContextTextMapPropagator())
        _tracer = trace.get_tracer("chiefvoice.voice_platform", "0.1.0")
        _meter = metrics.get_meter("chiefvoice.voice_platform", "0.1.0")
        if not _sqlite_instrumented:
            from opentelemetry.instrumentation.sqlite3 import SQLite3Instrumentor
            SQLite3Instrumentor().instrument()
            _sqlite_instrumented = True
    except ImportError:
        # Exporting/instrumentation packages are optional only for local minimal
        # installs. Dependencies in pyproject make them available by default.
        return


def extract_http_context(headers: Mapping[str, str]) -> Any | None:
    """Extract traceparent/tracestate only; ignore baggage and other headers."""
    try:
        from opentelemetry import propagate
    except ImportError:
        return None
    carrier = {}
    for name in ("traceparent", "tracestate"):
        value = headers.get(name)
        if isinstance(value, str) and len(value) <= (128 if name == "traceparent" else 512):
            carrier[name] = value
    return propagate.extract(carrier)


class SafeHTTPTracingMiddleware:
    """Pure ASGI HTTP tracing that measures full streamed responses safely."""

    def __init__(self, app: Any):
        self.app = app

    async def __call__(self, scope: dict[str, Any], receive: Any, send: Any) -> None:
        global _active_http_requests, _peak_http_requests
        if scope.get("type") != "http":
            await self.app(scope, receive, send)
            return
        headers: dict[str, str] = {}
        for name, value in scope.get("headers", ()):
            key = name.decode("latin1").lower()
            if key in {"traceparent", "tracestate"}:
                headers[key] = value.decode("latin1")
        context = extract_http_context(headers)
        method = str(scope.get("method", "UNKNOWN"))
        request_id = uuid4().hex
        from .bridge import reset_request_id, set_request_id
        request_token = set_request_id(request_id)
        started = time.perf_counter()
        status_code = None
        route_template = "unmatched"
        _active_http_requests += 1
        _peak_http_requests = max(_peak_http_requests, _active_http_requests)
        is_health = scope.get("path") in {"/health", "/healthz", "/live", "/ready", "/api/health"}
        if not is_health:
            from .bridge import log_event
            log_event(
                "http_request_started", request_id=request_id, method=method,
                route=route_template, in_flight_requests=_active_http_requests,
                peak_in_flight_requests=_peak_http_requests,
            )

        async def send_wrapped(message: dict[str, Any]) -> None:
            nonlocal status_code, route_template
            if message.get("type") == "http.response.start":
                status_code = int(message.get("status", 500))
                route = scope.get("route")
                candidate = getattr(route, "path", None)
                route_template = candidate if isinstance(candidate, str) else "unmatched"
                if current is not None and current.is_recording():
                    current.set_attribute("http.route", route_template)
                if current is not None and current.is_recording():
                    current.set_attribute("http.response.status_code", status_code)
                    if status_code >= 500:
                        try:
                            from opentelemetry.trace import Status, StatusCode
                            current.set_status(Status(StatusCode.ERROR))
                        except ImportError:
                            pass
            await send(message)

        with span("http.server.request", {"http.request.method": method}, context=context) as current:
            outcome = "ok"
            try:
                await self.app(scope, receive, send_wrapped)
                if status_code is not None and status_code >= 500:
                    outcome = "error"
            except BaseException:
                outcome = "error"
                raise
            finally:
                reset_request_id(request_token)
                duration_ms = max(0, round((time.perf_counter() - started) * 1000))
                _active_http_requests = max(0, _active_http_requests - 1)
                metric_attributes = {"http.request.method": method,
                                     "http.response.status_class": f"{(status_code or 500) // 100}xx",
                                     "voice.outcome": outcome}
                count("http.server.requests", attributes=metric_attributes)
                observe("http.server.request.duration", duration_ms,
                        attributes=metric_attributes)
                if not is_health:
                    from .bridge import log_event
                    log_event(
                        "http_request_completed", request_id=request_id, method=method,
                        route=route_template, status_code=status_code or 500,
                        duration_ms=duration_ms, in_flight_requests=_active_http_requests,
                        peak_in_flight_requests=_peak_http_requests,
                    )


def configure_safe_logger(logger: Any) -> None:
    """Export only the already-redacted structured platform event logger."""
    if _logger_provider is None:
        return
    from opentelemetry.sdk._logs import LoggingHandler
    if not any(getattr(handler, "_chiefvoice_otel", False) for handler in logger.handlers):
        handler = LoggingHandler(level=0, logger_provider=_logger_provider)
        handler._chiefvoice_otel = True
        logger.addHandler(handler)


@contextmanager
def span(name: str, attributes: Mapping[str, object] | None = None,
         links: list[Any] | None = None, context: Any | None = None) -> Iterator[Any]:
    """Start a span with a strict, content-free attribute allowlist."""
    tracer = _tracer
    if tracer is None:
        try:
            from opentelemetry import trace
            tracer = trace.get_tracer("chiefvoice.voice_platform")
        except ImportError:
            yield None
            return
    with tracer.start_as_current_span(name, context=context, attributes=_safe_attributes(attributes), links=links) as current:
        try:
            yield current
        except BaseException as exc:
            if current is not None and current.is_recording():
                current.set_attribute("error.type", type(exc).__name__)
                try:
                    from opentelemetry.trace import Status, StatusCode
                    current.set_status(Status(StatusCode.ERROR))
                except ImportError:
                    pass
            raise


def current_trace_fields() -> dict[str, str | None]:
    """Return actual OTel IDs, never substitute an application/session ID."""
    try:
        from opentelemetry import trace
        context = trace.get_current_span().get_span_context()
    except ImportError:
        return {"otel_trace_id": None, "otel_span_id": None, "otel_trace_flags": None}
    if not context.is_valid:
        return {"otel_trace_id": None, "otel_span_id": None, "otel_trace_flags": None}
    return {
        "otel_trace_id": f"{context.trace_id:032x}",
        "otel_span_id": f"{context.span_id:016x}",
        "otel_trace_flags": f"{int(context.trace_flags):02x}",
    }


def current_trace_context() -> tuple[str | None, str | None]:
    """Return only a validated W3C trace context for a durable async handoff."""
    try:
        from opentelemetry import propagate, trace
        if not trace.get_current_span().get_span_context().is_valid:
            return None, None
        carrier: dict[str, str] = {}
        propagate.inject(carrier)
        traceparent = carrier.get("traceparent", "")
        tracestate = carrier.get("tracestate", "")
        if not re.fullmatch(r"[0-9a-fA-F]{2}-[0-9a-fA-F]{32}-[0-9a-fA-F]{16}-[0-9a-fA-F]{2}", traceparent):
            return None, None
        if len(tracestate) > 512:
            return None, None
        return traceparent, tracestate
    except (ImportError, ValueError, TypeError):
        return None, None


def extract_link(traceparent: str, tracestate: str = "") -> Any | None:
    """Validate W3C context and return a span link without adopting it as parent."""
    if (len(traceparent) > 128 or len(tracestate) > 512
            or not re.fullmatch(r"[0-9a-fA-F-]{55,128}", traceparent)):
        return None
    try:
        from opentelemetry import propagate
        from opentelemetry.trace import Link
        context = propagate.extract({"traceparent": traceparent, "tracestate": tracestate})
        from opentelemetry import trace
        span_context = trace.get_current_span(context).get_span_context()
        if not span_context.is_valid:
            return None
        return Link(span_context)
    except (ImportError, ValueError, TypeError):
        return None


def _instrument(name: str, unit: str, kind: str) -> Any | None:
    try:
        from opentelemetry import metrics
        meter = _meter or metrics.get_meter("chiefvoice.voice_platform")
    except ImportError:
        return None
    key = (name, unit)
    registry = _counters if kind == "counter" else _histograms
    if key not in registry:
        registry[key] = (meter.create_counter(name, unit=unit) if kind == "counter"
                         else meter.create_histogram(name, unit=unit))
    return registry[key]


def count(name: str, value: int = 1, *, unit: str = "{item}", attributes: Mapping[str, object] | None = None) -> None:
    instrument = _instrument(name, unit, "counter")
    if instrument is not None:
        instrument.add(value, _safe_metric_attributes(attributes))


def observe(name: str, value: float, *, unit: str = "ms", attributes: Mapping[str, object] | None = None) -> None:
    instrument = _instrument(name, unit, "histogram")
    if instrument is not None:
        instrument.record(value, _safe_metric_attributes(attributes))


def _safe_metric_attributes(attributes: Mapping[str, object] | None) -> dict[str, object]:
    # IDs are useful on traces but must not become metric dimensions.
    return {
        key: value for key, value in _safe_attributes(attributes).items()
        if not key.lower().endswith((".id", "_id", ".name")) and key.lower() not in {"customer", "workspace"}
    }


def shutdown() -> None:
    global _configured, _tracer_provider, _meter_provider, _logger_provider, _tracer, _meter
    for provider in (_tracer_provider, _meter_provider, _logger_provider):
        if provider is not None:
            try:
                provider.shutdown()
            except Exception:
                pass
    _configured = False
    _tracer_provider = _meter_provider = _logger_provider = _tracer = _meter = None
    _counters.clear()
    _histograms.clear()
