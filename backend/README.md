# Voice platform pilot

The platform has two separate ingress classes. Telephony uses a carrier adapter: Vobiz is implemented now, while Piopiy is a future provider. Browser, web, and mobile apps connect directly through our WebSocket media endpoint without a telephony provider. Both paths share the session bridge. The default CPU based `chiefvoice-managed` runtime composes each agent's configured STT, LLM, and TTS providers; an external Hugging Face realtime runtime remains available as an alternate. The first telephony pilot handles inbound Vobiz calls and defaults to one concurrent call.

[Product and engineering plan](../VOICE_PLATFORM_PROJECT_PLAN.md) · [Customer architecture and API](../ARCHITECTURE.md)

```mermaid
flowchart LR
    P[Phone caller] <--> V[Vobiz Voice API]
    V <-->|WebSocket media| M[Vobiz adapter]
    M <--> B[Media bridge]
    B <--> R[Hugging Face adapter]
    R <-->|Realtime WebSocket| H[Speech-to-Speech runtime]
    V -->|Answer and hangup callbacks| C[SQLite call records]
    M --> C
```

## Start the pilot

For a Mac test session with a temporary public tunnel, follow the [live Vobiz setup](../LIVE_VOBIZ_PILOT.md). The commands below also work with your own HTTPS reverse proxy.

1. Start a separate Hugging Face Speech-to-Speech installation using `speech-to-speech serve`. Keep its Realtime endpoint on loopback when both processes run on the same machine. Warm the speech models before assigning a test number.
2. Install the bridge using Python 3.11 or newer and `uv sync --project backend` from the repository root. Export the settings below from your shell or secret store. Generate each platform secret independently, for example with `openssl rand -hex 32`.
3. Start the bridge:

   ```bash
   uv run --project backend uvicorn voice_platform.app:app --host 127.0.0.1 --port 8080 \
     --workers 1 --ws websockets --ws-max-size 65536 --ws-max-queue 16 \
     --ws-ping-interval 15 --ws-ping-timeout 10 --log-level warning --no-access-log
   ```

4. Put the bridge behind an HTTPS reverse proxy that supports WebSocket upgrades. Keep the runtime and operator endpoint on a private network. Public ingress needs only the two callback paths and the media WebSocket path. Preserve callback paths exactly and disable request URL logging for the media path, which carries a short lived credential.
5. For a Vobiz test number, configure POST answer and hangup webhooks at `https://<public-host>/vobiz/answer` and `https://<public-host>/vobiz/hangup`. Calls should use Vobiz’s signed URL encoded callbacks. The bridge validates both documented signature headers, so confirm that the account sends both before routing calls. The media credential can only attach one stream to the corresponding platform call within two minutes of its first answer callback.
6. Call the test number and speak first. `GET /health` indicates that the bridge process is up. The JSON logs contain the platform session ID. From an operator network, fetch `GET /calls/<session-id>` with `Authorization: Bearer <operator-token>` to view call state and durations.

| Setting | Value |
|---|---|
| `VOICE_PUBLIC_ORIGIN` | Public HTTPS origin, including a nondefault port if used. |
| `VOBIZ_AUTH_TOKEN` | Secret used to validate Vobiz callbacks. |
| `VOICE_MEDIA_SECRET` | Independent random secret of at least 32 bytes. |
| `VOICE_OPERATOR_TOKEN` | Independent random secret of at least 32 bytes. |
| `VOICE_RUNTIME_URL` | Defaults to `ws://127.0.0.1:8765/v1/realtime`. |
| `VOICE_RUNTIME_AUDIENCE` | Optional Cloud Run HTTPS origin. When set, the bridge obtains a short-lived Google OIDC ID token for this audience before connecting to the private runtime. |
| `VOICE_DB_PATH` | Defaults to `data/calls.sqlite3`. Use a persistent, private volume for the pilot. |
| `VOICE_INSTRUCTIONS` | Optional instructions for the agent. |
| `VOICE_MAX_CALLS` | Platform-wide cap. Defaults to `1`. |
| `VOICE_RUNTIME_MAX_CALLS` | Conversation runtime cap. Defaults to `1` for a locally configured pilot; the GCP Terraform deployment explicitly sets it to `0` until a reachable realtime conversation WebSocket endpoint is configured. |
| `VOICE_SPEECH_STT_URL` / `VOICE_SPEECH_TTS_URL` | Optional bare HTTPS origins for the IAM-protected Sherpa STT and ChiefVoice TTS services. Terraform sets these for Cloud Run. |
| `VOICE_CARRIER_ACCOUNT_REF` | Internal alias for the connected carrier account. Defaults to `default`. |
| `VOICE_CARRIER_MAX_CALLS` | Call slots allocated to the bridge on this carrier account. Accepts a nonnegative integer, `unlimited`, or `unknown` (default). |
| `VOICE_ROUTE_MAX_CALLS` | Optional cap for this media route. Accepts a nonnegative integer, `unknown`, or `unlimited` (default). |
| `VOICE_MAX_CALL_SECONDS` | Caps the time spent relaying media after agent setup. Defaults to 1,800 seconds. |
| `VOICE_SCHEDULED_OUTBOUND_ENABLED` | Defaults to `false`. Enables the reserved scheduled-dispatch mode when a future product release is ready for it. |
| `VOICE_RECORDING_MODE` | `platform` (default), `off`, or `vobiz`. Applied to new calls after restart. |
| `VOICE_RECORDING_DIR` | Private persistent volume for platform WAV files. Defaults to `data/recordings`. Keep the path stable across restarts. |
| `VOICE_RECORDING_NOTICE` | Short announcement played before recording starts. Defaults to `This call will be recorded.` |
| `VOICE_RECORDING_GCS_BUCKET` | Optional private Cloud Storage bucket for platform WAV files. Without it, recordings stay on the local private volume. |
| `VOICE_RECORDING_GCS_PREFIX` | Cloud Storage object prefix. Defaults to `voice-recordings`. |
| `VOICE_CAPACITY_REDIS_URL` | Optional Redis URL for atomic customer, number, carrier-account, route, runtime and platform reservations shared across processes. |
| `VOICE_CAPACITY_NAMESPACE` | Redis key namespace. Use a distinct value per environment/application when sharing Redis. Defaults to `voice-platform`. |

Cloud Storage uploads use the Cloud Run service account through Application Default Credentials. Keep the bucket private and configure retention in Cloud Storage. Recording downloads stream through the operator-authenticated API endpoint, so callers do not receive a storage credential or public bucket URL. Encryption is managed by Google Cloud Storage.

| `VOICE_POSTCALL_URL` | OpenAI-compatible chat completions endpoint used by the post-call LangChain agent. Leave unset to keep evaluation jobs queued. |
| `VOICE_POSTCALL_MODEL` | Model name accepted by the configured endpoint. Required with `VOICE_POSTCALL_URL`. |
| `VOICE_POSTCALL_MODELS` | Optional comma-separated list of model IDs accepted by the endpoint. Shown as suggestions in each agent's Post-call settings; an agent may enter another supported ID. |
| `VOICE_POSTCALL_SARVAM_URL` / `VOICE_POSTCALL_SARVAM_TOKEN` | Optional OpenAI-compatible Sarvam endpoint and bearer token for agents that select Sarvam. |
| `VOICE_POSTCALL_SARVAM_MODEL` / `VOICE_POSTCALL_SARVAM_MODELS` | Optional Sarvam default model and comma-separated model suggestions. |
| `VOICE_POSTCALL_GCP_URL` / `VOICE_POSTCALL_GCP_TOKEN` | Optional OpenAI-compatible Google Cloud endpoint and bearer token for agents that select Google Cloud. |
| `VOICE_POSTCALL_GCP_MODEL` / `VOICE_POSTCALL_GCP_MODELS` | Optional Google Cloud default model and comma-separated model suggestions. |
| `VOICE_POSTCALL_PROVIDER` | Default provider for post-call configurations without a provider selection. Per-agent provider selection takes precedence. |
| `VOICE_POSTCALL_TOKEN` | Optional bearer token for the post-call model endpoint. |
| `VOICE_POSTCALL_ENGINE` | `langchain` by default (supports MCP tool calling) or `openai_compat` (no MCP). |
| `VOICE_AUTH_PROVIDER` | Authentication adapter name. Defaults to `local` (built-in email/password and server-side sessions, stored in the configured database). |
| `VOICE_AUTH_COOKIE_SECURE` | Defaults to `true`. Set to `false` only for local HTTP development; set `true` behind HTTPS. |
| `VOICE_AUTH_BOOTSTRAP_WORKSPACE_IDS` | Optional comma-separated legacy workspace IDs assigned to the first account as owner. The local dev runner sets this to `default` to preserve access to pilot data. |
| `VOICE_SUPER_ADMIN_EMAILS` | Comma-separated account emails allowed to manage platform-wide provider costs and customer prices. Defaults to no super-admins; the local dev runner uses `demo@chiefvoice.local`. |
| `VOICE_PROVIDER_CREDENTIAL_KEY` | Stable encryption key used for encrypted provider credentials saved by the platform administrator and workspace telephony connections. Keep it in Secret Manager and retain it across deployments so saved credentials remain decryptable. |

## Accounts and workspace RBAC

The browser signs in through `/auth/register`, `/auth/login`, `/auth/me`, and `/auth/logout`. The local provider stores scrypt password hashes and only SHA-256 hashes of opaque seven-day session tokens in the configured database. The raw session token is returned only as a `Secure` (configurable for local development), `HttpOnly`, `SameSite=Lax` cookie. The Terraform deployment still uses this built-in provider; do not treat it as production identity management. An external identity adapter and verified/invited registration, recovery, and rate-limit policy remain to be implemented before customer rollout.

Every customer workspace endpoint checks the session’s membership. Owners and admins can manage workspace members; only owners can grant or edit admin roles. Members can read and write workspace data. Viewers can read, while every non-GET customer workspace request is denied by the API. Existing operator and customer bearer tokens remain for service operations and pilot callbacks. Do not expose the operator token to browser clients.

On a fresh auth database, `VOICE_AUTH_BOOTSTRAP_WORKSPACE_IDS` can assign configured legacy workspaces to the first account as owner. Use only IDs intended for that initial account. Once any account exists, later registrations do not receive those legacy workspaces.

`AuthProvider` is the integration boundary for an identity service. The local provider is implemented now; Keycloak and AWS Cognito need dedicated adapters that map their authenticated subject to ChiefVoice user IDs while keeping workspace membership and role checks in this service.

Super-admin access is a separate platform role sourced from `VOICE_SUPER_ADMIN_EMAILS`; workspace owner/admin roles do not grant it. The platform pricing page stores provider cost and customer price for telephony minutes, STT audio minutes, TTS character units, and LLM input/output token units. Workspace-level phone-number rates remain independent. Protect the environment setting as an administrative control and use the real account emails for each environment.

Platform super admins can manage the global feature-flag catalog in **Platform administration → Feature flags**. The authenticated `GET /feature-flags` endpoint supplies availability to the console; `PUT /platform-admin/feature-flags` accepts flag IDs and boolean states and is restricted to super admins. Values are persisted in the application database, and new flags default to enabled.

Platform super admins can add or rotate stage-provider credentials from **Platform administration → LLM, STT, or TTS**. The credential API is write-only: `PUT /platform-admin/catalog/{stage}/{provider_id}/credentials` encrypts submitted values with `VOICE_PROVIDER_CREDENTIAL_KEY`, and `GET /platform-admin/catalog` returns only configured status and field names. `DELETE` removes a provider's saved values. Sarvam currently accepts an API key; Google Cloud accepts service-account JSON. The platform-managed Sherpa and ChiefVoice speech services use internal Cloud Run authentication and do not need admin-entered credentials. Sherpa Tamil/English STT and ChiefVoice Indic TTS are connected to live media sessions; other catalog providers still need their runtime adapters.

## Manage call capacity

Effective headroom is the smallest remaining capacity across the carrier account, media route, runtime, and platform. For example, a Vobiz account with eight slots and a runtime with four free slots can take up to four new calls if the route and platform have room. Set the carrier cap based on the account’s dashboard and account for calls placed by other systems using the same account. The bridge counts its own calls. An `unknown` or `unlimited` carrier plan still goes through the runtime and platform caps. A cap of `0` blocks new admission for that scope. Configure these values in the environment and restart the pilot to apply them. [Vobiz concurrency FAQ](https://www.vobiz.ai/faqs/)

The answer callback reserves a slot for up to 15 seconds while it waits for the media socket, or 45 seconds when recording is enabled to allow for the announcement. The socket claims the reservation once. Carrier capacity for attached sessions is released once media cleanup and the hangup callback have both occurred. A missing hangup is conservatively held until reconciled. When no slot is available, Vobiz gets a hangup instruction without opening a media socket. The call record retains the blocking scope, and a retry of a rejected answer gets the same result.

Use the operator bearer token on `GET /capacity` to see active and pending calls, configured limits, and current headroom. Set `VOICE_CAPACITY_REDIS_URL` to make reservations atomic across processes. The Terraform deployment uses PostgreSQL for durable records and Redis for shared capacity and live-event fanout. Its separate API and media Cloud Run services refresh provider routes from the shared database. For future adapters, use the same account key across routes sharing a carrier quota. Track calls per second separately when adding outbound dialing.

## Choose and retrieve recordings

Customers can read or change their telephony default with `GET` or `PUT /customers/<customer-id>/recording-config`, sending `{"mode":"off"}`, `{"mode":"provider"}`, or `{"mode":"platform"}`. An outbound batch can override that default with an optional `recording_mode` field. Direct web/mobile sessions select `off` or `platform` when created. The chosen mode is snapshotted on each call, so changing a customer default does not alter a call already in progress.

- **Off** saves call metadata and durations. The bridge requests no carrier recording and captures no local audio. If the carrier account has automatic recording configured separately, manage it in the carrier console.
- **Vobiz** records on the carrier and posts a signed completion callback to `/vobiz/recording-ready`. Add that POST path to public ingress when using this mode. Audio stays at Vobiz. A metadata status of `pending` means the signed completion event has yet to arrive. [Vobiz streaming with recording](https://www.vobiz.ai/docs/xml/record/stream-with-record)
- **Platform** saves a stereo WAV with caller audio on the left and audio sent to the caller on the right. The WAV reflects what the bridge receives and sends during the session. Timing and actual playback at the handset can differ. A bounded capture queue keeps disk writes out of the packet forwarding loop. If Cloud Storage is configured, the closed WAV is uploaded privately using the service's attached Google Cloud identity and streamed back through the authenticated recording endpoint; otherwise it stays on the local volume. If capture or upload fails, the recording is marked failed and the live bridge continues.

The selected mode is saved with each admitted call. The operator endpoint `GET /calls/<session-id>` returns the recording status and its own duration, plus the existing call duration, billable duration, and observed media span. Once ready, `GET /calls/<session-id>/recording` requires the operator bearer token. It returns the platform WAV or redirects to the Vobiz media URL. Carrier URL lifetime and onward access follow the carrier account's rules. Use a private encrypted volume or private Cloud Storage bucket and set a retention lifecycle before production use. Cloud Storage manages encryption; no AWS SSE/KMS headers are sent.

## Media and usage behavior

- The bridge uses mono signed PCM at 24 kHz internally. It converts the format advertised by Vobiz at stream start. The bridge paces outgoing audio in 20 ms frames with a shorter final frame when needed.
- The initial caller and assistant queue limits are 400 ms and 3 seconds respectively. They are protective caps for pilot measurement. An overflow or stale queue ends the stream and records the reason. Check queue delays and pacing gaps before raising either cap.
- Server speech detection cancels generation. The bridge discards interrupted audio, clears the Vobiz playback queue, and waits for the clear acknowledgement before sending new audio. A final checkpoint tracks when Vobiz reaches the end of an utterance in its output queue. It cannot confirm what the handset reproduced.
- The bridge logs stage changes, media gaps, playback confirmations, and terminal reasons with the same session ID. Audio capture is optional and stored outside the logs. Final transcripts are persisted separately regardless of recording mode. Provider call duration, provider billable duration, and observed media span are separate values. A missing hangup or duration stays visible as missing data.
- Local development uses SQLite; the Terraform deployment uses PostgreSQL and Redis. The deployment separates the REST API and media WebSocket roles, with Cloud Tasks dispatching durable post-call evaluations to the API task handler. One stream per call is supported. If media drops, the bridge closes the stream rather than replaying audio. Direct web/mobile sessions, shared Redis capacity reservations, immediate/queued outbound dispatch, customer-scoped transcripts and post-call configuration have been added. Scheduled outbound dispatch is disabled by default and can be enabled later with `VOICE_SCHEDULED_OUTBOUND_ENABLED=true`. Client SDKs, live integration checks, transfer controls, billing reconciliation, managed SIP comparison and customer rollout remain delivery phases.

## Post-call agent, MCP, and completion webhooks

Create or edit an agent in the Agents page, enable post-call analysis, then select a provider and model and set its evaluation prompt, criteria, and output JSON Schema. Per-provider OpenAI-compatible endpoints use `VOICE_POSTCALL_SARVAM_URL` or `VOICE_POSTCALL_GCP_URL` and their matching token variables; the existing `VOICE_POSTCALL_URL` and `VOICE_POSTCALL_TOKEN` remain the fallback. Add reusable Streamable HTTP or SSE MCP connections in Workspace → MCP servers, then select them on an agent. Per-agent custom MCP servers are also supported. Put any bearer token in the backend environment and store only its variable name in the profile. Keep MCP permissions limited to the evaluation use case; transcript text and MCP responses are treated as untrusted input.

An optional completion webhook is called after the structured evaluation has been validated and committed. The worker sends a `postcall.completed` JSON event with the job/session IDs, config version, completion time, and evaluation result. It omits the transcript and recording. `X-ChiefVoice-Event-Id` and `Idempotency-Key` use the stable `postcall.completed:<job_id>` value. Delivery is durably queued, retries up to eight times with backoff, and can be inspected from `GET /customers/<customer-id>/calls/<session-id>/postcall`. The consumer should deduplicate by idempotency key. Webhook endpoints must use HTTPS (localhost HTTP is available for development); redirects are not followed. Configure a webhook bearer token by naming a backend environment variable in the agent. Webhooks are not sent for sessions where analysis is disabled or transcript capture failed.

Evaluation lifecycle and webhook delivery logs include job/session IDs and attempt counts. They do not include transcripts, structured results, secrets, or endpoint response bodies.

## Live pilot checks

- Confirm real callback signatures, both audio directions, and usable format conversion. Interrupt a long reply and confirm the old words stop and only the new answer plays.
- Exercise the failure cases from the previous system. Include repeated phrases, missing caller or agent audio, abrupt cutoffs, talking over the caller, and loss of the stream. Use the logs to separate a carrier playback issue from a generation or bridge issue.
- Compare call and billable durations to the Vobiz call detail record, including a call ended during playback. Confirm a missing or retried callback does not produce a fabricated duration or duplicate call record.
- Make one call in each recording mode. Check the announcement, the absence of an asset in off mode, the Vobiz callback and media link, and both WAV channels in platform mode. Compare the four duration fields independently.
- Start with internal test traffic. Use the project plan’s call quality rubric and repeated calls under representative load to validate the 99% target before making a customer commitment.

[Vobiz callback signing](https://www.vobiz.ai/docs/concepts/validating-callbacks) · [Vobiz stream events](https://www.vobiz.ai/docs/xml/stream/stream-events) · [Vobiz audio formats](https://www.vobiz.ai/docs/xml/stream/audio-formats) · [Hugging Face Realtime protocol](https://github.com/huggingface/speech-to-speech/blob/main/src/speech_to_speech/api/openai_realtime/README.md)

## Adding a telephony provider

ChiefVoice uses two registries.

- `voice_platform/providers.py` registers the Hugging Face core speech-to-speech engine. It is not an STT, TTS or LLM provider selection.
- `voice_platform/stage_providers.py` is the capability catalog for independent STT, TTS, and LLM choices. Every speech model used by the managed runtime needs an explicit language entry in `STAGE_MODEL_LANGUAGES`; `register_stage_model_languages()` is the validation path for adding entries. The same entries drive the agent form, API validation, runtime output checks, voice preview, and admin catalog. A model without declared languages is blocked from managed agents instead of being treated as compatible with every language. The installed `chiefvoice-indic-onnx-v1` model is Tamil-script only, even if the service package contains more language assets.
- `voice_platform/speech_adapters.py` defines the provider adapter registry. An STT adapter accepts PCM and returns a normalized transcript; a TTS adapter accepts text, model, voice, and locale and returns mono PCM16 at 24 kHz. To add a provider, register its adapter with `STAGE_ADAPTERS`, register every model's supported locales with `register_stage_model_languages()`, register a native-script retry and goodbye phrase with `register_tts_recovery_phrases()` for each new language, and register TTS voice metadata with `register_tts_voice_catalog()` when applicable. Add provider credentials to the existing credential catalog if needed. Provider request and response details stay inside the adapter; managed runtime code consumes only normalized speech contracts. Missing adapters and model/language mismatches are rejected before a live session starts. TTS receives a model-supported locale chosen from the response language. If an LLM response contains a script the selected model cannot synthesize, the runtime requests one constrained rewrite; if that still fails or the provider returns HTTP 422, the shared recovery policy retries with the registered native-language phrase and records a structured event.
- TTS voice IDs, display names, supported languages, recommended language matches, purpose, gender, and style are returned by the same backend catalog to the creation form and platform TTS page. Voice preview validates against that catalog, and provider adapters receive the selected provider voice ID and language. Sarvam documents model-specific speaker IDs and supported languages but does not expose a standard public-speaker list endpoint; its curated speaker list remains in this registry.
- `voice_platform/telephony_providers.py` holds telephony-specific transports, recording capabilities, and provider-neutral inbound, outbound, and account-details contracts. Each telephony registration also adds its identity to the platform catalog. Vobiz is the only implemented carrier today.

Inbound call handling uses `InboundAdapter`: verify and normalize provider callbacks into `ProviderCallEvent`, render answer/reject instructions with `ProviderResponse`, and negotiate media into `ProviderMediaConnection` using the shared `MediaAdapter`. The call store, capacity admission, post-call processing, and live events consume only normalized event data. Vobiz implements that contract in `VobizInbound`; its existing callback URLs remain compatible, while newly issued call instructions use `/telephony/media/{provider_id}/{session_id}/{ticket}`. A legacy Vobiz media path is retained for calls already handed out before that route was introduced.

The Vobiz read adapter fetches owned number details (including setup and monthly fees) and paginated CDRs (including reported duration, billable seconds, actual call cost, and currency). Workspace routes are `GET /customers/{customer_id}/provider-profiles/{profile_id}/numbers` and `GET /customers/{customer_id}/provider-profiles/{profile_id}/usage?start_date=YYYY-MM-DD&end_date=YYYY-MM-DD` with a maximum 90-day range. Shared platform accounts are filtered to numbers configured for the requesting workspace.

The Phone numbers connection flow accepts a workspace's Vobiz Auth ID and Auth Token at `POST /customers/{customer_id}/provider-profiles/connect-vobiz`. The API verifies the credentials by fetching the number inventory, then stores the profile and AES-GCM-encrypted credentials in the configured database. Configure a stable `VOICE_PROVIDER_CREDENTIAL_KEY` (provided by Secret Manager in the Terraform deployment) before connecting an account. The initial inventory response is shown in the connection details dialog; the number can then be configured for inbound or outbound routing.

`VOICE_RUNTIME_PROVIDER` selects the core engine and defaults to `huggingface`. The runtime URL and capacity settings apply to that engine. Agent STT, TTS and LLM stage selections are stored per profile. The Phone numbers page reads telephony accounts and number settings; the Providers page reads provider connection profiles.

To add a provider:

1. Implement `InboundAdapter`: authenticate callbacks, normalize ring/answer/hangup/recording events into `ProviderCallEvent`, render provider call-control responses, and return a `ProviderMediaConnection` from media negotiation. The adapter owns provider payload and protocol details; platform lifecycle code uses normalized contracts.
2. Implement outbound origination and the optional `ProviderDetailsAdapter` number and usage reads where supported. Register factories and capability flags in `TelephonyProvider`.
3. Add provider callback routes that resolve the provider account and delegate callback verification and parsing to its inbound adapter. Point rendered media instructions at `/telephony/media/{provider_id}/{session_id}/{ticket}`.
4. Configure the provider account in the deployment directory and add integration tests for callback verification, normalized call lifecycle, media, recording, and concurrency.

The registries describe implemented capabilities. Adding a catalog entry alone does not enable a new carrier's inbound protocol.
