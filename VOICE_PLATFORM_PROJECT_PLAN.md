# Provider-Neutral Voice Platform

**Updated product decisions and implementation reference:** [Architecture](ARCHITECTURE.md). The customer and number model, current immediate/queued outbound dispatch, direct web/mobile sessions, transcript independence and per-customer evaluation configuration supersede earlier pilot assumptions. Scheduled outbound calls are deferred and kept behind an adapter for future product use.

**Product and engineering project brief**
**Status:** Draft for team review
**Purpose:** Define a reliable, observable, provider-neutral voice platform that supports browser voice sessions and phone calls without coupling product behavior to a single carrier, media provider, or speech agent.

## 1. Executive summary

Build a shared voice session platform with two independent ingress classes:

1. **Direct WebSocket channel:** A customer browser, web application, or mobile app connects directly to the realtime session over our WebSocket media endpoint. No telephony provider or phone number is involved.
2. **Telephony channel:** A phone call enters through a carrier adapter. Vobiz is the only implemented telephony provider for the initial release. Piopiy is a future adapter. Prefer the carrier's managed bidirectional WebSocket audio stream when supported and suitable. Otherwise connect its SIP trunk to a managed SIP/media platform such as LiveKit. Do not operate our own SIP infrastructure in the initial release.

Both ingress classes connect to a provider-neutral session/orchestration layer and a Hugging Face `speech-to-speech` core engine. Hugging Face exposes OpenAI Realtime-compatible WebSocket and WebRTC transports. Agent profiles independently store STT, TTS and LLM provider choices and can be configured for multiple languages. Sarvam and Google Cloud (GCP) are the first catalog options; their live stage adapters are a separate integration task. Telephony providers and core engines remain replaceable behind adapters; the direct WebSocket path does not require a telephony adapter.

Reliability is a product requirement. The system must trace each call end to end, distinguish network/media failures from model and orchestration failures, prevent duplicated playback, handle interruptions predictably, measure duration and cost, and support configurable recording sources. We will not promise zero jitter. We will define measurable quality SLOs after a baseline pilot and validate them under realistic load and network conditions.

## 2. Problem and customer outcomes

The earlier voice system had insufficient logging and showed these user-visible failures:

- The agent stopped speaking before finishing.
- The agent did not hear some caller audio.
- The caller did not hear some agent audio.
- Agent and caller spoke over each other.
- Words or phrases repeated several times, possibly from duplicate model output or replayed audio.
- Call duration and recording provenance were not sufficiently controlled for budgeting and operations.

Customers need direct browser voice integration and phone calling, confidence that failures can be diagnosed, provider choice, accurate call duration and cost attribution, and configurable recordings.

## 3. Goals and non-goals

### Goals

- Support WebRTC/WebSocket web sessions and carrier-based telephony sessions through independent channel adapters.
- Support multiple telephony providers and media routes without changing agent or customer business logic.
- Start with Hugging Face speech-to-speech while allowing future agent runtimes.
- Provide end-to-end event correlation and actionable media, agent, and provider diagnostics.
- Measure durations consistently and make them available for reporting and cost calculation.
- Allow each call to select recording off, provider-side recording, or platform-side recording.
- Define and validate reliability targets using customer-visible outcomes, not jitter alone.
- Support tenant-aware configuration, access control, quotas, and cost attribution.

### Non-goals for the first release

- Building or operating a custom SIP registrar, proxy, SBC, or carrier network.
- Guaranteeing zero jitter or perfect audio on public telephone networks.
- Replacing the Hugging Face model pipeline or implementing proprietary speech models.
- Building a full contact-center suite, workforce management, or advanced campaign dialer.
- Recording every call by default.

## 4. Architecture principles

1. **Separate channel from agent.** Web and telephony are ingress/media channels; agent runtimes are independently replaceable.
2. **Prefer provider-managed media features when they reduce operational burden.** A provider WebSocket stream can avoid self-hosted SIP, but it still requires our application to bridge and operate media. It is not presumed more reliable until measured.
3. **Use managed SIP/media as a fallback.** If a carrier lacks a suitable WebSocket media stream, connect its SIP trunk through a managed platform such as LiveKit.
4. **One canonical session and event model.** Normalize lifecycle, media, interruption, recording, and quality events at the adapter boundary.
5. **Correctness before cleverness.** Preserve audio ordering; make retries idempotent; bound queues; explicitly handle lost, late, duplicated, and cancelled data.
6. **Observable by construction.** Every session gets a correlation ID and monotonic media sequence numbers, with metrics and traces across channel, bridge, runtime, and storage.
7. **Tenant isolation and least privilege.** Credentials, recordings, logs, and usage must be scoped to the right organization and project.
8. **No sensitive audio in ordinary logs.** Audio/transcripts are separate protected data products with explicit policy and retention.

## 5. Proposed logical architecture

```mermaid
flowchart LR
    Browser[Customer web app] --> WebAdapter[Web channel adapter\nWebRTC / WebSocket]
    Carrier[Phone carrier\nVobiz / future provider] --> TelAdapter[Telephony adapter]
    TelAdapter -->|Provider WebSocket media| Bridge[Media bridge]
    TelAdapter -->|SIP trunk when needed| ManagedSIP[Managed SIP/media\nLiveKit candidate]
    ManagedSIP --> Bridge
    WebAdapter --> Session[Session orchestration]
    Bridge --> Session
    Session --> Runtime[Agent runtime adapter]
    Runtime --> HF[Hugging Face speech-to-speech]
    Session --> Events[Event bus / durable event store]
    Events --> Observability[Metrics, traces, dashboards, alerts]
    Session --> Recording[Recording service]
    Recording --> ObjectStore[Encrypted recording storage]
    Session --> Usage[Usage and cost ledger]
```

The diagram is logical; the pilot can deploy several boxes in one service if interfaces remain separate. Avoid adding a broker or microservice solely for appearance. Use a durable queue only where delivery guarantees or load isolation require it.

### Key components

- **Session API/orchestrator:** Creates sessions, binds tenant/configuration, coordinates channel adapter and agent runtime, owns lifecycle state and policy.
- **Web channel adapter:** Authenticated browser session setup, WebRTC/WebSocket negotiation, reconnect/resume policy, browser device and transport events.
- **Telephony adapter:** Provider webhook verification, inbound/outbound call control, provider event normalization, provider media or SIP connection, recording API integration.
- **Media bridge:** Converts provider media packets/events to/from the agent protocol. Handles codecs, sample rates, framing, buffer limits, backpressure, cancellation, and playback acknowledgements.
- **Agent runtime adapter:** Maps normalized audio/session events to Hugging Face Realtime protocol and maps output/transcription/tool events back. Future runtimes implement the same interface.
- **Recording service:** Applies selected source policy; associates provider or platform recordings to the canonical call; securely stores platform recordings and metadata.
- **Usage ledger:** Records answer/connect/end timestamps, billable duration rules, provider usage references, platform compute, recording/storage usage, and cost estimate/finalization.
- **Event/observability plane:** Structured events, metrics, traces, dashboards, alerts, incident exports, and bounded diagnostic capture.
- **Configuration/control plane:** Tenant settings, channel/provider credentials, routing, recording policy, retention, quality thresholds, and feature flags.

## 6. Integration facts and assumptions to validate

- Hugging Face `speech-to-speech` documents OpenAI Realtime-compatible WebSocket and WebRTC transports. Its LiveKit example connects LiveKit Agents to the Hugging Face server over Realtime WebSocket. It does not document a native SIP endpoint.
- Vobiz documents a bidirectional WebSocket Voice API stream with caller-to-app audio and app-to-caller playback commands, checkpoints/played acknowledgements, and clear-audio interruption control. This is distinct from Hugging Face's Realtime event protocol and needs a translating bridge.
- Vobiz also documents SIP trunking with LiveKit. For a carrier without a suitable managed WebSocket stream, managed SIP/media is a candidate fallback.
- Provider claims about latency, formats, feature availability, and recording APIs must be validated against current provider documentation, account capabilities, and actual test calls before launch.
- We must verify exact audio format support, sample-rate behavior, codec negotiation, stream security, geographic availability, regional routing, call transfer behavior, recording retrieval latency, provider event guarantees, and pricing for selected accounts.

## 7. Canonical domain model

### VoiceSession

Minimum fields:

- `session_id`: platform-generated stable ID.
- `tenant_id`, `project_id`, `customer_reference` (opaque or pseudonymous where possible).
- `channel`: `web` or `telephony`.
- `provider_name`, `provider_account_ref`, `provider_call_id`, `media_route`.
- `runtime_name`, `runtime_session_id`, model/config version.
- `state`: `created`, `ringing`, `connecting`, `active`, `transferring`, `reconnecting`, `completed`, `failed`, `cancelled`.
- UTC timestamps: created, ringing, answered, media-connected, agent-ready, ended; also monotonic durations within a process for latency measurement.
- End reason and normalized failure class.
- Recording policy and recording asset references.
- Duration fields, quality summary, usage/cost status.

### Durations

Store raw timestamps and derived values; never store only a rounded duration.

- `ring_duration_ms`: created/ringing to answer or failure.
- `setup_duration_ms`: answer to bidirectional media ready.
- `connected_duration_ms`: answer to end, with documented inclusion rules for hold and transfer.
- `agent_active_duration_ms`: time agent was active, where measurable.
- `media_active_duration_ms`: periods with media flowing.
- `billable_duration_seconds`: provider-specific billing rule applied and versioned.
- `platform_processing_duration_ms`: session processing span, separate from carrier time.
- For transfer, model the call as a parent session with linked call legs; preserve each leg's raw duration and aggregate per the product's explicit billing rule.

### Normalized event envelope

Required common fields: `event_id`, `event_name`, `occurred_at`, `monotonic_ns` (where available), `session_id`, `tenant_id`, `channel`, `provider_name`, `provider_call_id`, `media_route`, `trace_id`, `span_id`, `sequence_no`, `direction`, `source_component`, `schema_version`, and `redaction_class`.

Events should be append-only. Do not infer playback completion from a send call; record separately when bytes are queued, acknowledged, played, cleared, or timed out.

## 8. Adapter contracts

### Channel/telephony adapter responsibilities

- Validate provider webhook signatures and replay protection.
- Normalize provider call IDs and lifecycle notifications.
- Answer, reject, originate, transfer, hold/resume, and hang up when supported.
- Establish provider WebSocket stream or managed SIP/media route.
- Fetch provider call records and recordings through provider APIs where supported.
- Report feature capabilities and limitations explicitly; do not pretend all providers support the same behavior.
- Emit normalized lifecycle, recording, and quality events.

### Media bridge contract

Input and output should be expressed in explicit frames, not implicit byte blobs:

- `AudioFrame`: session ID, direction, sequence, capture/playout timestamp, codec, sample rate, channel count, duration, payload, source clock, optional discontinuity marker.
- `AudioControl`: start, stop, clear queued output, mark checkpoint, interruption, flush acknowledgement.
- `MediaHealth`: jitter estimate, packet loss, late/discarded frames, queue depth, underrun/overrun counts, reconnect count, codec and resampler info.

Keep the canonical internal audio format fixed for the pilot (recommended mono PCM at the Hugging Face pipeline's expected rate); convert only at transport boundaries and document every conversion. Provider input and output formats may differ. Verify the current Hugging Face input/output audio format rather than assuming it.

### Agent runtime adapter responsibilities

- Open/close runtime sessions; send ordered input audio and session configuration.
- Forward text/audio deltas with response/item identifiers and sequence information.
- Translate VAD speech start/stop, response start/done/cancel, transcription, and tool events.
- Support interruption and cancellation and identify the response generation being cancelled.
- Expose runtime readiness, backpressure, timeouts, and errors.
- Never own carrier call IDs or provider-specific recording settings.

### Capability negotiation

Call capacity is a shared admission policy across providers. Configure independent platform, runtime, carrier account, and optional route limits. Represent an unknown carrier limit separately from an explicitly unlimited plan. Count pending reservations and active calls against the same capacity, hold a slot before starting media or originating, and release it after cleanup. Multiple adapters or routes using the same carrier account share that account's counter. Make reservations and release atomic across workers before scaling the pilot beyond one process. Track outbound calls per second as a separate limit.

At session setup resolve a capability record: inbound/outbound, web/phone, interruption/clear-audio, transfer, provider-side recording, platform-side recording, quality telemetry, DTMF, transcription, regional media, codecs, and concurrency. Fail fast or use an explicit fallback if required capabilities are unavailable.

## 9. Media correctness, buffering, and interruption design

This area is critical given the reported missing, repeated, interrupted, and overlapping speech.

### Buffering and backpressure

- Use bounded queues for inbound and outbound audio; every queue has max frames and max milliseconds, with documented overflow behavior.
- Keep audio frame duration consistent with the selected transport; preserve sequence order and timestamps. Do not create unbounded queues to hide a slow model.
- Measure queue depth and oldest-frame age. If a queue exceeds the real-time budget, emit an explicit degradation event and apply a documented policy (drop stale input frames only where safe; never silently replay stale output).
- Use playback buffering to smooth short delivery gaps, but size it using measurements; more buffering reduces underruns at the cost of conversational delay.
- Handle pacing separately from model generation. Emit silence only where transport requires cadence, and tag it as generated silence rather than model output.
- On reconnect, create a new media epoch/sequence namespace; do not replay frames unless protocol semantics prove replay is safe.
- Verify sample rate, endianness, channel count, PCM header removal, codec framing, resampling quality, and duration-vs-payload consistency at every conversion boundary.

### Interruptions and turn-taking

- Assign every agent response a unique `response_id` and every audio chunk a monotonically increasing per-response sequence.
- On caller speech start, cancel the active agent response, signal the output transport to clear queued audio, and correlate clear request with clear acknowledgement.
- Avoid rendering or forwarding late audio deltas from a cancelled response; discard by `response_id` and log the discard.
- Track caller speech start/end, VAD confidence/settings, agent response start/end, queued output, played checkpoints, and overlap duration.
- Ensure only one active assistant response per session unless parallel speech is intentionally supported.
- For transports without playback confirmation, record that limitation and use conservative queue state/timeouts; do not report “heard by customer” based solely on sending audio.

### Duplicate/repeated speech detection

- Log text deltas and audio chunk identities separately. A repeated phrase in text output is different from one audio chunk played more than once.
- Make provider command handling idempotent where possible using event/command IDs and response sequence numbers.
- Detect duplicate provider events and repeated audio payload hashes within a response; emit diagnostics, but do not automatically suppress content until false positives are evaluated.
- A playback checkpoint is tied to one response and one output sequence boundary.
- Test whether retries, reconnects, queue replay, partial transcript commits, or response cancellation can duplicate content.

## 10. Logging, metrics, traces, and incident diagnosis

### Logging policy

- Structured JSON logs with event envelope and severity; no free-form-only critical paths.
- Correlation chain: tenant/project → platform session → provider call/leg → media stream → runtime session → response ID → audio sequence/checkpoint.
- Record state transitions and error class, retry count, timeout, provider request reference, and sanitized error message.
- Do not place API keys, auth tokens, full phone numbers, raw audio, or sensitive transcripts in standard logs.
- Use redaction and access controls for any optional transcript/audio diagnostics. Define customer consent, retention, and deletion before activation.
- Use sampling for high-volume healthy frame-level diagnostics, but always retain counters/aggregates and preserve full traces for failures and a configurable sample of healthy calls.
- Persist critical lifecycle/usage/recording status events durably; metrics/log shipping must not block the live audio loop.

### Required diagnostic events

- Session created, provider webhook received/verified/rejected, call ringing/answered/ended, media connected/disconnected/reconnected.
- Inbound frame received, decoded, resampled, queued, consumed, late/dropped; outbound frame generated, encoded, queued, sent, acknowledged/played/cleared/timed out.
- VAD speech start/stop, transcription partial/final, response create/start/delta/done/cancel, interruption requested/acknowledged, tool start/end/error.
- Buffer depth/age threshold crossed, underrun/overrun, packet loss/jitter report, codec negotiation, resampler config, websocket close, SIP/media error.
- Recording requested/started/stopped/ready/failed/retrieved/deleted; duration finalized; cost estimated/finalized.

### Core metrics

- Call setup, answer, media-ready, and agent-ready latency (p50/p95/p99).
- Session completion, provider connection, WebSocket stability, reconnect and failure rates.
- Jitter distribution, packet loss, late frames, audio gaps, queue depth and age, underruns, overruns, playback-confirmation timeouts.
- Input audio received vs processed; output generated vs transmitted vs acknowledged; bytes/frames and sequence discontinuities.
- Time to first agent audio, turn latency, response completion, interruption-to-audio-clear time, overlap duration.
- Duplicate text/audio indicators, cancelled-response late chunks, silence duration while session active.
- Recording availability latency/failure, duration mismatches, storage errors.
- Connected and billable duration, provider spend, model/compute spend, storage spend, per-tenant and per-route cost.

### Dashboards and alerting

1. **Live service health:** active sessions, setup failures, provider/runtime availability, reconnects, p95/p99 latency.
2. **Media health:** jitter/loss distributions, frame gaps, buffer age, underruns, clear/played checkpoint metrics by provider/route/region/codec.
3. **Agent health:** STT/LLM/TTS timings, first audio, response errors, cancellation and late delta behavior.
4. **Recording and billing:** missing or delayed recordings, duration mismatch, unfinalized usage, cost per minute/session.
5. **Tenant view:** only tenant-authorized sessions, durations, recording status, and quality summary.

Alert on SLO burn, not isolated noisy samples; include provider/route breakdown and a runbook link.

## 11. Recording, privacy, and data lifecycle

Recording modes configurable by tenant/project/number/session:

- `off`
- `provider` (provider records; platform stores a provider reference and optionally copies the asset)
- `platform` (media bridge records one or both directions)
- `both`

Requirements:

- Recording policy must be resolved before call connect and logged with policy version.
- Recording consent/announcement behavior is region and customer configurable; product/legal owners define permitted defaults before launch.
- Separate audio recording, transcript, and operational metadata permissions.
- Encrypt recordings in transit and at rest; tenant-scoped access; short-lived authorized playback/download URLs; audit every access.
- Configurable retention and deletion, including deletion propagation to provider when supported and documented exceptions otherwise.
- Recording states: not requested, requested, recording, processing, ready, failed, unavailable, deletion pending, deleted.
- Verify duration, channels, timestamps, format, and call/session mapping after retrieval.
- Do not use recordings for model training or unrelated analytics without a separate explicit policy/consent.
- Define whether recordings are mixed or separate inbound/outbound tracks; separate tracks are preferable for diagnosing overlap and media loss when available.

## 12. Reliability objectives and acceptance criteria

Do not equate “99% jitter free” with call reliability. Define service indicators in terms of observable outcomes and thresholds agreed after baseline measurement.

### Candidate initial objectives (confirm with product/SRE after pilot)

- At least 99% of eligible calls complete without a platform-caused media/session failure over a rolling measurement window, excluding documented carrier/customer/network exclusions.
- At least 99% of turns deliver the complete expected assistant output without platform-caused truncation, duplicate playback, or unacknowledged output when acknowledgements exist.
- At least 99% of caller turns with valid input media are processed by the runtime; explicitly report cases where VAD or model transcription intentionally rejects audio.
- 100% of completed/failed sessions have finalized lifecycle and duration records; recording success has its own SLO based on selected mode and provider capability.
- Define latency, jitter, packet-loss, audio-gap, and interrupt-to-clear thresholds from real route-specific baseline tests. Report p50/p95/p99, not only averages.
- Zero cross-tenant recording access and zero secret exposure in logs.

“One failed call in 100” is a call completion target only; it does not imply there will be no bad turns in the other 99 calls. Track call-level success and turn-level audio quality separately.

### Definition of a good call

Product/SRE must ratify a scoring rubric. At minimum a call passes only if: setup succeeds, both directions have media, no unexplained long silence, no duplicate playback, interruptions clear within target, no severe overlap, call ends cleanly, duration finalizes, and configured recording reaches the expected terminal state.

## 13. Security and operational requirements

- Validate signatures, timestamps, replay protection, and request size on provider webhooks.
- Store provider secrets in a managed secret store, rotate them, scope by tenant/account, and never return them to clients.
- Use TLS/WSS for signaling and media bridge connections; define encryption for provider SIP/SRTP paths where applicable.
- Authenticate web clients with short-lived session credentials and authorize tenant/project/session access server-side.
- Rate-limit session creation, concurrent calls, webhook routes, and recording retrieval.
- Isolate media workloads and cap memory/CPU per session; establish concurrency limits from load tests.
- Add health checks, graceful shutdown, drain active sessions, deployment rollback, and region-aware routing.
- Document degraded modes, provider outage behavior, customer messaging, failover policy, and manual incident controls.
- Avoid automatic provider failover mid-call unless the call can be transferred safely; prefer route selection/failover before answer and explicit handling after answer.

## 14. Product controls and APIs

Initial control plane/API needs:

- Create web session; create/answer outbound/inbound telephony session; retrieve state; end session.
- Configure route/provider priority per tenant/project/phone number.
- Configure recording mode, retention, announcements/consent policy, and allowed access roles.
- Configure agent runtime and voice settings independently of channel.
- Retrieve call detail, duration breakdown, quality summary, provider references, and recording status.
- Webhook/event subscription for call state, recording readiness, and session errors.
- Export usage records with clear billing definitions and idempotent finalization.

All APIs need versioning, idempotency keys on create/originate/transfer actions, pagination, audit records, and explicit capability errors.

## 15. Phased delivery plan

### Phase 0 — Discovery and decision record (Product + Architecture + SRE)

- Confirm first customer journeys: browser, inbound phone, outbound phone, transfer, recording needs.
- Obtain provider accounts and current API docs; verify country, number, KYC, recording, call concurrency, and data residency requirements.
- Confirm Hugging Face model hardware, target concurrency, expected call length, warm-up behavior, and model startup readiness.
- Use Vobiz-managed WebSocket media as the first route when the account supports it; keep SIP → managed media as the fallback for providers without suitable WebSocket streaming, then compare routes with the same quality rubric.
- Define cost model and quality scoring rubric; publish architecture decision records (ADRs).
- Exit: product scope, legal recording policy inputs, service boundaries, test plan, and route selected for pilot.

### Phase 1 — Foundation and contracts (Platform Engineering)

- Implement canonical session, call-leg, event, duration, and capability models.
- Implement structured event library, correlation/trace propagation, redaction, and metrics conventions.
- Define adapter interfaces and contract tests with fake providers/runtime.
- Establish configuration, secrets, tenant isolation, and feature-flag foundations.
- Exit: contract test suite passes with fake adapters; sample trace follows one session end-to-end.

### Phase 2 — Single-route technical pilot (Voice/Media Engineering)

- Implement Vobiz Voice API WebSocket telephony adapter and bridge to Hugging Face Realtime WebSocket (if account/API confirms this route).
- Implement format conversion, pacing, bounded buffers, barge-in clear, checkpoints, reconnect handling, session cleanup, and duplicate suppression by response/sequence identity.
- Add Hugging Face agent runtime adapter; document current protocol subset/limitations and concurrency behavior.
- Add call durations, provider call mapping, recording mode interface, provider recording retrieval, and platform recording prototype behind feature flags.
- Run controlled calls and collect traces, media metrics, and recordings only under approved test policy.
- Exit: no unexplained missing/repeated media in defined test corpus; all failure classes diagnosable from session trace; known limitations documented.

### Phase 3 — Quality comparison and hardening (SRE + QA + Voice Engineering)

- Compare WebSocket route to SIP → managed LiveKit route under the same test scripts, regions, codecs, model config, and load.
- Add synthetic callers and repeatable audio corpus: silence, noise, accents/languages in scope, barge-in at varied points, long responses, packet impairment, reconnects, provider event duplication/reordering, and tool delay.
- Load test concurrency and soak-test long sessions; measure CPU/GPU, memory, queue age, model readiness, and cost.
- Validate call/turn scoring, alerts, runbooks, provider outages, usage finalization, recording retrieval/deletion, and rollback.
- Exit: SLO thresholds ratified, quality/cost decision documented, no open critical/high-severity correctness or privacy defects.

### Phase 4 — Customer beta (Product + Support + SRE)

- Enable limited tenants with explicit route and recording configuration.
- Provide call detail, duration, recording status, and incident export; set support workflow and escalation ownership.
- Review SLOs, failure taxonomy, cost per minute, customer feedback, and provider tickets weekly.
- Exit: sustained objectives met across an agreed observation window and incident recovery demonstrated.

### Phase 5 — General availability and provider expansion

- Add a second carrier adapter (Piopiy is the next candidate) using WebSocket media if suitable; otherwise a managed SIP/media route.
- Add configuration-driven routing, controlled canary/rollback, regional expansion, and customer usage exports. Capacity reservations are already part of the pilot contract; shared PostgreSQL job state and distributed dispatch claims are still required before multi-worker rollout.
- Re-run adapter contract suite and full media certification for every route/provider/codec combination.
- Exit: repeatable provider onboarding checklist and ownership accepted by operations.

## 16. Workstreams and suggested team ownership

| Workstream | Accountable lead | Core deliverables |
|---|---|---|
| Product and customer requirements | Product Manager | Personas, journeys, SLA/SLO language, recording controls, cost presentation, beta scope |
| Architecture and domain model | Tech Lead/Architect | ADRs, session/call-leg model, adapter contracts, capability model, versioning |
| Telephony integrations | Voice/Backend Lead | Vobiz WebSocket adapter, future carrier adapters, webhooks, call control, provider recordings |
| Media bridge and agent integration | Realtime/ML Platform Lead | Hugging Face runtime adapter, codecs, buffers, backpressure, interruption/turn lifecycle |
| Web channel | Web Platform Lead | Browser session setup, WebRTC/WebSocket, auth, reconnect and device behavior |
| Observability and reliability | SRE Lead | Event schema, traces, dashboards, SLOs, alerts, load/soak tests, runbooks |
| Recording and data governance | Security/Privacy + Backend | Consent policy inputs, access, encryption, retention/deletion, audit, provider fetch |
| QA and release | QA Lead | Audio corpus, scenario matrix, impairment tests, regression gates, beta acceptance |
| Finance/usage | Product Analytics/Finance | Billable duration definitions, rate tables, cost ledger, reconciliation |

## 17. Test strategy and scenario matrix

### Functional

- Inbound and outbound call where supported; browser session; end/hangup; transfer; hold/resume if in scope.
- Provider webhook retries, duplicates, malformed events, delayed events, invalid signatures.
- Recording off/provider/platform; recording unavailable; delayed provider recording; deletion.
- Duration across ring-no-answer, answer then immediate hangup, hold, transfer, reconnect, and provider CDR mismatch.

### Audio and realtime

- Caller says short/long utterances, pauses, interrupts at start/middle/end of assistant utterance, speaks during silence and over agent.
- Repeated words in model text versus repeated audio chunks; partial transcript correction; cancelled response followed by late chunks.
- Network loss, burst jitter, frame reordering, slow consumer, browser backgrounding, WebSocket close, ICE/TURN fallback, media reconnect.
- Codec/rate mismatch, stereo input, silence padding, malformed/empty frame, resampler drift, very long response, TTS stall.
- Confirm both directions, correct frame order, bounded queue, no stale replay, checkpoint/clear behavior, and user-perceived audio outcome.

### Operational

- Provider outage and degraded quality; model cold start/unavailable; storage outage; event-store outage; deployment while calls active.
- Concurrency, soak, resource exhaustion, throttling, tenant limits, and noisy-neighbor isolation.
- Recovery from dropped worker and graceful drain; no orphaned provider stream or recording.

Each test captures call/session IDs, expected state, actual event sequence, quality metrics, recording state, duration, and cost. Maintain a redacted diagnostic bundle export for incident review.

## 18. Risks and mitigations

| Risk | Impact | Mitigation |
|---|---|---|
| WebSocket media route is mistaken for an end-to-end managed service | Bridge ownership and failures are overlooked | Treat bridge as production media infrastructure; load-test and staff on-call |
| WebSocket is assumed inherently more reliable than SIP | Wrong route choice and customer promises | Compare measured route quality and total cost; route-specific SLOs |
| Buffer grows to mask slow generation | High latency and stale speech | Bound queue and monitor age; explicit degradation policy |
| Retries or reconnect replay duplicate audio | Repeated words/phrases | Sequence IDs, idempotency, response-scoped discard, reconnect epochs |
| VAD/turn logic cancels speech incorrectly | Missed caller input or stopped agent | Trace VAD and cancellation; tune with representative test corpus |
| Provider and platform recording overlap unintentionally | Cost, privacy, retention risk | Explicit mode/policy; recording state machine; customer-visible setting |
| Provider CDR and platform durations differ | Billing disputes | Store raw source timestamps; reconcile; document billing authority/rules |
| HF example concurrency or tool behavior is limited | Capacity or UX issue | Validate version-specific limitations; load test and pin dependency versions |
| Provider webhook/event semantics differ | Incorrect lifecycle state | Capability contracts, adapter tests, deduplication and reconciliation polling |
| Legal/consent requirements vary | Noncompliance and customer risk | Product/legal gate before beta; configurable policy by region/customer |

## 19. Product decisions and remaining release gates

### Confirmed decisions

- Model one phone number with multiple channels per customer for the initial configuration, while keeping number/account/route boundaries extensible to additional numbers.
- Provide immediate dispatch and queueing in the current product. Immediate batches are admitted together only when the full batch fits; otherwise they are rejected with the blocking capacity scope. Queued work waits for free slots. Keep scheduled dispatch behind the outbound dispatch-mode registry and disabled until product requirements call for it.
- Let each customer provide its post-call prompt, evaluation criteria, and JSON output schema.
- Run post-call evaluation through LangChain with optional HTTP/SSE MCP tools, and send validated completions to a configured customer webhook using a durable retry queue and stable idempotency key.
- Keep final transcripts independent from audio recording. Customers can set a telephony default and override it per outbound batch: off, provider-side, or platform-side. Direct web/mobile calls choose off or platform-side per session. Call duration, billable duration, and recording duration remain separate.
- Support both platform-managed and customer-owned carrier accounts. Web/mobile sessions connect directly over the media channel and do not consume a phone number or carrier account slot.
- Prefer a carrier's managed WebSocket media when supported and validated; use a managed SIP/media path for carriers without a suitable stream. Do not promise one path is more reliable until measured.

### Remaining gates before customer beta

1. Confirm launch geography, languages, peak call duration, and initial per-customer and platform concurrency values.
2. Define the billing authority and reconciliation rule when provider call duration, provider billable duration, and platform timestamps disagree.
3. Confirm whether transfer-to-human and DTMF are required for the first customer release.
4. Confirm hosting region/data residency and Hugging Face runtime hardware/concurrency.
5. Ratify the customer-facing quality SLO after baseline calls, including denominator and whether 99% refers to calls, turns, or both.
6. Configure retention, access roles, and deletion behavior for provider recordings, platform Cloud Storage recordings, transcripts, and evaluation results.
7. Complete real Vobiz calls across all three recording modes, direct web/mobile playback, configured post-call evaluation, and representative concurrency testing.

## 20. Definition of ready for implementation

The confirmed decisions define the pilot implementation boundary. Leads can split the remaining release gates into owners and milestones now; geography, billing authority, privacy retention, and the quality SLO must be resolved before customer beta. Each ticket should name an owner, dependency, test evidence, dashboards/runbook impact, and feature-flag/rollback plan.

## 21. Reference material

- [Hugging Face speech-to-speech Realtime API](https://github.com/huggingface/speech-to-speech/blob/main/src/speech_to_speech/api/openai_realtime/README.md)
- [Hugging Face LiveKit example](https://github.com/huggingface/speech-to-speech/tree/main/demo/livekit)
- [Vobiz bidirectional WebSocket streaming guide](https://staging.vobiz.ai/integrations/websockets/)
- [Vobiz LiveKit SIP integration guide](https://www.vobiz.ai/integrations/livekit/)
- [LiveKit self-hosted SIP server documentation](https://docs.livekit.io/transport/self-hosting/sip-server/)

**Note:** Provider features and URLs can change. Re-verify current production documentation and account-specific capabilities during Phase 0. This brief is a planning baseline, not a performance guarantee or a substitute for legal review of recording requirements.
