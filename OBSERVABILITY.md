# Observability

ChiefVoice uses OpenTelemetry traces and metrics across the browser and backend. The backend also emits safe structured JSON logs to stdout and can export those log records over OTLP. Service and operation names are stable; phone numbers, audio, transcripts, prompts, credentials, request bodies, and arbitrary URLs are kept out of telemetry.

## Configuration

### Backend

The backend service name defaults to `chiefvoice-api`. SDK providers are installed even without a collector so trace IDs are available locally; no signals are exported until an OTLP endpoint is configured.

```dotenv
OTEL_SERVICE_NAME=chiefvoice-api
OTEL_RESOURCE_ATTRIBUTES=deployment.environment=development,service.version=dev
OTEL_EXPORTER_OTLP_ENDPOINT=http://localhost:4318
OTEL_EXPORTER_OTLP_PROTOCOL=http/protobuf
OTEL_TRACES_SAMPLER=parentbased_traceidratio
OTEL_TRACES_SAMPLER_ARG=1.0
```

The protocol defaults to `grpc` and also accepts `http/protobuf`. Standard per-signal endpoints and timeout variables are supported. Set `VOICE_OTEL_ENABLED=false` or `OTEL_SDK_DISABLED=true` to disable backend instrumentation. Sampling uses the standard `OTEL_TRACES_SAMPLER` and `OTEL_TRACES_SAMPLER_ARG` settings.

Structured bridge events always go to stdout. When `OTEL_EXPORTER_OTLP_ENDPOINT` or `OTEL_EXPORTER_OTLP_LOGS_ENDPOINT` is set, the backend exports that already-redacted event logger through OTLP Logs as well. Other application loggers are not attached to the OTLP log handler.

### Browser

Browser export is off unless explicitly enabled and given an endpoint:

```dotenv
VITE_OTEL_ENABLED=true
VITE_OTEL_EXPORTER_OTLP_ENDPOINT=http://localhost:4318
VITE_OTEL_SERVICE_NAME=chiefvoice-web
VITE_OTEL_TRACE_SAMPLE_RATIO=1
```

The endpoint is a base URL; the frontend appends `/v1/traces` and `/v1/metrics`. Browser export uses OTLP/HTTP and has no auth-header support. Use a same-origin telemetry proxy or a collector endpoint intended for browser traffic, with suitable CORS, access controls, and rate limits. Do not put collector credentials in Vite variables.

## Trace context and lifecycle

The browser Axios client starts an HTTP span, records request count and duration, and injects W3C `traceparent`/`tracestate`. The backend accepts only those two headers and starts a server span. Baggage is not propagated. Backend HTTP spans use route templates rather than raw paths, and do not capture request or response bodies.

Browser media and live-events WebSockets cannot set tracing headers. They send a small initial `trace_context` control frame instead. The backend validates it and adds a span link; it does not trust browser context as the server span’s parent. Legacy WebSocket clients remain supported.

Call, session, and job IDs are separate correlation fields, never substitutes for OTel trace IDs. Outbound batches and post-call jobs persist validated W3C trace context and worker spans link back to the originating request or session. Vobiz callbacks remain separate traces because the carrier does not propagate trace context; they are correlated with safe opaque call IDs.

## Instrumented components

- **Browser/API:** safe Axios spans and request metrics for allowlisted route templates, auth and navigation actions, voice-session and live-events WebSocket lifecycle spans, and connection metrics.
- **Inbound and outbound calls:** answer, hangup, and recording callbacks; outbound admission, dispatch, carrier origination, queue depth/wait, and callback reconciliation.
- **Concurrency:** reservation, activation, bind, status, release, reject, and duration/count metrics. Metric dimensions use bounded operation, channel, provider, role, status class, and outcome values.
- **Media bridge:** media-session and bridge spans, caller-to-agent and agent-to-caller first-audio timing, peak input/output buffer depth, pacing gaps, playback checkpoint/clear acknowledgements and timeouts, interruptions, protocol outcomes, and duplicate runtime-audio indicators.
- **Runtime:** runtime connection/configuration spans and safe STT/TTS/session event counts. Runtime payloads and transcripts are not recorded.
- **Recording and storage:** provider recording callbacks, platform finalization, Cloud Storage XML API upload, recording download, outcome, and duration.
- **Post-call:** evaluation job spans and metrics, LangChain invocation, individual LLM/MCP operation timing and outcomes, MCP tool discovery, webhook delivery, and retries. Tool and model names, prompts, transcript text, and request/response payloads are omitted.
- **Data and auth:** HTTP route spans for all API operations, SQLite query spans without bound parameters, and workspace/operator authorization spans and outcome metrics.

`bridge.log_event()` now writes the real active OTel `trace_id`, `span_id`, and trace flags. Application `session_id` and `job_id` remain separate fields. Structured event fields are allowlisted before stdout or OTLP export.

## Key metrics

Backend metrics include HTTP request count/latency, call count, reported call duration and provider billable duration as separate histograms, capacity operation count/latency plus active/pending/available calls and per-scope used/limit/available calls, outbound queue depth/wait and origination latency, media session duration, bridge buffer peaks, first-audio latency, playback acknowledgement latency/timeouts, interruptions, duplicate runtime events, runtime stage event counts, recording finalization duration/outcome, post-call evaluation/webhook/integration count and latency. Browser metrics include API request count/latency, UI action counts, and WebSocket outcome/lifetime.

Avoid high-cardinality metric labels: do not use phone numbers, session/call IDs, job IDs, workspace/customer IDs, URLs, or arbitrary error strings as dimensions. Opaque IDs may be trace/log attributes where access controls and retention permit.

## Privacy rules

Never record audio bytes or encoded media frames, transcripts, prompts, model inputs/outputs, uploaded knowledge-base content, MCP or webhook bodies, SQL parameters, passwords, API keys, auth tokens, cookies, authorization headers, full phone numbers, provider callback payloads, signed object URLs, or query-string URLs. Errors record a safe error class and status, not raw exception text. Do not enable automatic HTTP body capture.

## Local verification

Run `npm --prefix frontend run build` and `uv lock --check`. To inspect exported signals, point backend OTLP/HTTP at a local collector on `http://localhost:4318` and set `OTEL_EXPORTER_OTLP_PROTOCOL=http/protobuf`; enable the browser exporter explicitly. Verify one API request, one direct WebSocket session, a call admission/queue operation, bridge/runtime spans, and a recording path. Confirm the WebSocket context appears as a link, durations remain separate, and no conversation content or credentials appear in logs/spans.

## Current limits

The workspace does not include a collector, dashboard, or retention policy; deployments must provide those. Delayed carrier callbacks have ID-based correlation because the provider does not propagate W3C context. Stage-level STT/TTS/LLM spans are available only where a runtime exposes those operations separately; the current realtime runtime reports aggregate stage events. Browser collectors must support CORS and should not expose credentials to the client.

## Cloud Run instance and request timeline

Backend structured events now carry a process-scoped `instance_id`, process start timestamp and uptime, plus Cloud Run service, revision, and configuration when those environment variables are present. `instance_startup_started`, `instance_ready`, and graceful shutdown events mark application initialization. `http_request_started` and `http_request_completed` include a safe request ID, route template, status, duration, and per-process in-flight/peak request counts. Private STT requests carry that request ID as `X-Voice-Request-ID`; the Sherpa service logs it with transcription duration and audio duration, without logging the audio or transcript. Existing runtime stage events continue to identify STT, LLM, and TTS timing.

Use Cloud Run revision logs filtered by `instance_id` to see the process's app timeline. Join these records to Cloud Run system logs by service, revision, and the time window to establish platform-observed starts and terminations. `instance_shutdown_completed` only exists when the process gets a graceful shutdown; it cannot prove the end time of a forced termination or abrupt scale-down. The process ID is deliberately generated by the app and is not claimed to be Google's platform instance label. For billable instance lifetime and exact charges, use Cloud Billing export; application timestamps are operational evidence, not a billing meter.

## Cost and latency optimization plan

1. **Resolve minimum-instance drift before changing capacity.** The current Terraform defaults set the API, media, and speech services to zero minimum instances. The programmatic function remains at one minimum instance to protect the carrier callback deadline, and recent Cloud Run logs included a start marked `MANUAL_OR_CUSTOMER_MIN_INSTANCE`. Confirm the deployed function and service settings plus the exact Terraform workspace/variables first; then decide whether that warm function is still needed and measure its idle cost before changing it.
2. **Keep request-based billing and measure active versus idle time.** Verify each service's deployed billing mode and use billing export to attribute spend. Correlate request start/end and process uptime against Cloud Run system start/stop records. This distinguishes request work from configured warm capacity; a handful of calls can still incur idle minimum-instance charges.
3. **Tune one service at a time using representative calls.** Measure CPU/memory utilization, startup duration, request concurrency, stage latency, and errors for media, STT, and TTS. STT currently uses 2 vCPU / 3584 MiB with concurrency 3; TTS uses 2 vCPU / 2 GiB with concurrency 2. Reduce CPU or memory only after load and cold-start checks, and increase concurrency only if per-instance latency and queueing remain within target.
4. **Set warm capacity only where the call path needs it.** Keep a warm API/media or speech instance only if measured callback or first-audio latency justifies its idle cost. Preserve a low-latency option for the synchronous carrier callback; test any minimum-instance reduction against callback deadlines and real call startup.
5. **Track outcomes with explicit service-level targets.** Compare p50/p95/p99 callback, media-connect, first-frame, STT, LLM, TTS, and first-audio latency alongside per-service cost per call. The 900 ms goal cannot be promised for a full caller turn because external model and carrier latency are outside the container; the timeline identifies which stage is over budget.

No Terraform capacity or billing settings were changed as part of this observability work.
