# Voice platform architecture

## Decisions confirmed by product

- Each customer may have one phone number with multiple concurrent channels in the initial release. The number, customer, carrier account and route are separate entities, so supporting additional numbers later does not require a new media protocol.
- Telephony account connections and phone numbers are managed under Deploy → Phone numbers. Direct WebSocket client connections have their own Connections → WebSocket page. These ingress types remain separate while sharing session and agent services.
- Knowledge collections and source records are scoped to the workspace. Agents can store references to collections; source indexing and runtime retrieval are separate work and are not enabled by the current voice runtime.
- There are two ingress classes: telephony calls use a carrier adapter, while browser and mobile clients connect directly to the platform over WebSocket without a telephony provider. Both enter the shared session, media bridge, and Hugging Face core engine.
- Hugging Face is the speech-to-speech core engine, not a selectable AI-stage provider. Each agent stores independent STT, TTS and LLM provider selections. Sarvam and Google Cloud (GCP) are the first catalog entries. Their live adapters are not connected yet.
- Each agent can support multiple configured languages. The runtime instructions tell the core engine to match the caller's language within that configured set.
- Both managed carrier accounts and customer-owned carrier accounts are supported by the configuration model. Account-level concurrency can be finite, unknown or unlimited. Customer and number limits are applied independently.
- Outbound batches currently support immediate dispatch or queueing. Immediate requests reserve the whole batch or reject it. Queued batches persist while waiting for available slots. Scheduled dispatch is behind the provider-neutral dispatch-mode registry and disabled by default until product needs it.
- Browser and mobile apps can connect by WebSocket without a telephone number or carrier. Meeting integrations can implement the same channel contract when added.
- Every admitted conversation collects final transcripts independently of audio recording mode. Customers define their own post-call prompt, evaluation criteria and JSON output schema.
- Post-call processing runs after media cleanup, with Cloud Tasks scheduling durable evaluation work. Call lifecycle, recording and analysis statuses remain distinct.

## Service boundaries

```mermaid
flowchart LR
    Client[Client application] --> Gateway[API Gateway]
    Gateway --> API[REST API Cloud Run]
    API --> Postgres[(PostgreSQL VM)]
    API --> Redis[(Redis VM)]
    API --> Capacity[Customer, number, account, runtime limits]
    API --> Queue[Outbound job queue]
    Queue --> Carrier[Telephony provider adapter]
    Carrier <--> Phone[Phone caller]
    Carrier <-->|Media WebSocket| Media[Media worker Cloud Run]
    Web[Web or mobile client] <-->|Media and events WebSocket| Media
    Media <--> Runtime[Hugging Face core engine]
    Media --> Postgres
    Media --> Redis
    Agent[Agent profile] --> Stages[STT · TTS · LLM selections<br/>Sarvam or GCP]
    Media --> Transcript[Final transcript store]
    Media --> Recordings[Recording storage]
    Transcript --> PostQueue[Post-call job table]
    PostQueue --> Tasks[Cloud Tasks]
    Tasks --> API
    API --> PostAgent[Post-call task handler and evaluator]
    PostAgent --> Results[Call results in PostgreSQL]
    Results --> WebhookQueue[Durable webhook outbox]
    WebhookQueue --> CustomerServer[Configured customer server]
    PostAgent <--> MCP[Configured MCP tools]
    Results --> API
```

The deployment uses two Cloud Run services built from the same image. The API service serves REST and provider callbacks through API Gateway. The media service serves media and customer event WebSockets directly because API Gateway is only in the HTTP path. `VOICE_SERVICE_ROLE` gates each service to its route set. Cloud Tasks invokes a signed internal API handler for post-call evaluations. PostgreSQL and Redis share the private VM; Redis carries capacity reservations and live events between Cloud Run instances, and provider routes are refreshed from PostgreSQL on request. Google Cloud Storage holds recording assets through its S3-compatible XML API. Local development can use SQLite.

## Customer and carrier configuration

Set `VOICE_CUSTOMERS_CONFIG` to a JSON configuration file using [customers.example.json](backend/examples/customers.example.json) as the schema. The number values in that example are fictional placeholders. Secrets are loaded from the environment variable names in the configuration. A null carrier owner represents a platform-managed account. A customer-owned account may be bound only to its owner. A shared carrier account has one common capacity counter across its customers.

Vobiz is the only telephony provider implemented now. Account-specific answer and hangup callback paths are `/vobiz/accounts/<account-id>/answer` and `/vobiz/accounts/<account-id>/hangup`, both POST. Assign each real test number to its matching Vobiz XML application. Outbound origination adds per-job callback paths automatically. Piopiy is a future telephony adapter; it can implement the same media and origination contracts and register its authenticated callback routes. Direct browser/mobile WebSocket sessions are a separate ingress class and do not use a carrier adapter. Meeting integrations are future channel adapters.

A configuration without the customer file preserves the original `default` pilot customer and legacy callbacks. Optional `VOICE_CUSTOMER_MAX_CALLS` sets customer capacity, `VOICE_NUMBER_MAX_CALLS` sets number capacity, `VOICE_PHONE_NUMBER` configures the source number, and `VOBIZ_AUTH_ID` enables origination when the token is also available. The same pilot can run without a carrier token to support direct sessions.

Set a customer’s optional `recording_mode` to `off`, `provider`, or `platform` in configuration or through `/recording-config` to override the deployment default for that customer's phone calls. An outbound batch can override that default with its own `recording_mode`. Direct web/mobile requests select `off` or `platform` for each session. All choices are saved with the call when it is admitted.

All routes also apply `VOICE_MAX_CALLS` and `VOICE_RUNTIME_MAX_CALLS`. Web and mobile allocate customer and runtime slots but never allocate phone number or carrier account slots. A customer calling on multiple channels therefore shares that customer's allocation.

## Client API

The console subscribes to `/customers/{customer_id}/events` on the media service over WebSocket for live lifecycle updates. Events include `call.incoming`, `call.answered`, `call.media_connected`, `call.media_closed`, `call.rejected`, and `call.ended`. The client refreshes call details and capacity after each event and after reconnecting. A `resync` event requests a refresh if a subscriber falls behind. Redis pub/sub fans events out across API and media processes; events have no replay history.

For Vobiz, an incoming call first reaches the answer callback. The returned Voice XML starts the bidirectional media WebSocket to `/vobiz/media/{session_id}/{ticket}`. Hugging Face receives and returns audio through the bridge. The console event socket carries lifecycle notifications and does not carry call audio. The pilot answers automatically and does not expose a manual accept button.

Customer requests use a tenant-scoped Bearer token. The operator token is additionally supported for administrative integrations. Browser and backend HTTP requests go through API Gateway; browser/media WebSockets connect to the media service and use the short-lived media ticket returned for the specific session.

| Method | Route under `/customers/{customer_id}` | Purpose |
|---|---|---|
| GET | `/capacity` | Customer usage and current available slots by route |
| POST | `/direct-sessions` | Reserve a web/mobile session and receive a WebSocket URL |
| GET / PUT | `/recording-config` | Read or change the customer's telephony recording default |
| POST | `/outbound` | Submit a batch with an idempotency key |
| GET | `/outbound/{batch_id}` | Per-destination dispatch/call state and linked session ID |
| GET | `/calls` | Customer call history (limit/offset pagination) |
| GET | `/calls/{session_id}` | Lifecycle, outcome, recording and separate duration data |
| GET | `/calls/{session_id}/recording` | Authorized recording retrieval |
| GET | `/calls/{session_id}/transcript` | Final transcript and capture status |
| PUT / GET | `/postcall-config` | Versioned customer evaluation configuration |
| GET | `/calls/{session_id}/postcall` | Queued/running/completed/failed analysis result |
| GET / POST | `/knowledge-bases` | List or create workspace knowledge collections |
| GET / PUT / DELETE | `/knowledge-bases/{base_id}` | Read, update, or delete a collection |
| POST / DELETE | `/knowledge-bases/{base_id}/sources/...` | Save or remove URL and file source records |
| GET / POST | `/mcp-servers` | List or create reusable workspace MCP connections |
| PUT / DELETE | `/mcp-servers/{server_id}` | Update or delete an MCP connection |
| GET / PUT | `/usage-pricing` | Read or configure per-number telephony estimate rates and currency |
| GET / POST / PUT / DELETE | `/agents` and `/agents/{agent_id}` | Manage agent settings, including knowledge and MCP server references |

### Web/mobile audio

Create a direct session with `{"channel":"web","recording":"off"}`. Mobile uses `"mobile"`. The recording option supports `off` or `platform`; the client is responsible for communicating that choice and any applicable recording notice before connecting. Use the returned one-time WebSocket URL within 45 seconds. Do not place a reusable customer token into a browser or mobile bundle.

Send and receive binary mono PCM16 signed little-endian audio at 24 kHz. Typical frames are 20 ms (960 bytes). Implement playback acknowledgements using the [direct media protocol](backend/voice_platform/direct.py). A playback checkpoint is acknowledged when audio playback reaches that point. On a clear instruction, discard buffered output and acknowledge the clear immediately. The server expires unused direct sessions after the 45-second ticket window and records the abandoned outcome. A direct call interrupted by worker restart is closed and finalized on startup because reconnect/resume is not part of the pilot protocol. Browser/mobile capture, resampling and playback code belongs in the client SDK.

### Outbound dispatch

For each batch, send a unique `Idempotency-Key` header. An immediate request body is:

```json
{"number_id":"number-a","destinations":["+12025550111"],"mode":"immediate","recording_mode":"provider"}
```

Set `mode` to `queue` to wait for capacity; `immediate` reserves the full batch or rejects it. `recording_mode` is optional and can be `off`, `provider`, or `platform`; if omitted, the current customer default is used when the call is answered. Scheduled dispatch is not exposed in the console and API submissions are rejected by default. The existing timestamp and due-dispatch contract remains behind `VOICE_SCHEDULED_OUTBOUND_ENABLED=true` for a future product decision. A scheduled batch must fit all configured capacity ceilings at dispatch time and is rejected if the requested start is missed beyond a three-second grace period. This is a target for submitting calls to the provider; actual ringing and answering depend on the phone network. A request with a carrier API timeout becomes uncertain and retains its capacity reservation pending carrier reconciliation. Automatic retries are avoided for uncertain origination to prevent duplicate calls.

## Post-call processing

Configure each customer's schema, prompt and evaluation criteria through `PUT /customers/{customer_id}/postcall-config`. Example:

```json
{
  "enabled": true,
  "prompt": "Summarize the conversation and assess resolution using only transcript evidence.",
  "output_schema": {
    "type": "object",
    "properties": {"summary": {"type": "string"}, "resolved": {"type": "boolean"}},
    "required": ["summary", "resolved"],
    "additionalProperties": false
  },
  "criteria": ["Did the agent address the caller's request?", "Was a resolution confirmed?"],
  "post_call_webhook_url": "https://customer.example/hooks/chiefvoice",
  "post_call_webhook_token_env": "CHIEFVOICE_WEBHOOK_TOKEN",
  "post_call_mcp_servers": [
    {"name": "crm", "transport": "http", "url": "https://mcp.customer.example/mcp", "token_env": "CRM_MCP_TOKEN"}
  ]
}
```

Each admitted session snapshots the customer's configuration version. The final caller transcript is recognized speech, and the assistant transcript is generated speech; actual playback may differ during interruptions. Store final transcripts separately from recording and ordinary diagnostic logs. A capture storage error is visible and prevents evaluating an incomplete persisted transcript.

The pilot worker runs when `VOICE_POSTCALL_URL` (an OpenAI-compatible chat completions URL) and `VOICE_POSTCALL_MODEL` are configured. It defaults to LangChain (`VOICE_POSTCALL_ENGINE=langchain`) and uses `langchain-openai` for the configured model. The post-call agent can call the saved remote MCP tools using Streamable HTTP or SSE. Configure only the MCP tools and credentials the evaluator needs; transcript and tool outputs are treated as untrusted data. Store real bearer tokens in the backend environment, and save only their environment variable names in the agent profile. `VOICE_POSTCALL_TOKEN` supplies the model endpoint token. Set `VOICE_POSTCALL_ENGINE=openai_compat` for the simpler compatibility evaluator, which does not support MCP. Without the model URL and model name, evaluation jobs stay queued.

After a successful evaluation passes the saved JSON Schema, ChiefVoice writes a webhook delivery to the durable job record. The worker sends `POST` with `event: postcall.completed`, the call and job identifiers, config version, completion time, and the structured `result`. It sends `X-ChiefVoice-Event-Id` and `Idempotency-Key` with the stable value `postcall.completed:<job_id>`. The payload excludes the transcript and recording. Webhooks are sent only for sessions with post-call analysis enabled and a successful evaluation. Delivery retries up to eight times with backoff; redirects are not followed. HTTPS is required except for localhost development. `GET /customers/{customer_id}/calls/{session_id}/postcall` reports webhook status, attempts, safe error code, and delivered timestamp. Consumers should deduplicate using the idempotency key because a timeout after their server accepted the event can cause a retry.

Webhook body:

```json
{
  "schema_version": 1,
  "event": "postcall.completed",
  "event_id": "postcall.completed:<job_id>",
  "job_id": "<job_id>",
  "customer_id": "<customer_id>",
  "session_id": "<session_id>",
  "config_version": 3,
  "completed_at": "2026-12-22T12:00:00.000+00:00",
  "result": {"summary": "The request was resolved.", "resolved": true}
}
```

Evaluation and webhook lifecycle logs include job/session IDs, attempt counts, and safe error codes. They omit transcript text, evaluation output, credentials, and webhook response bodies. Output must conform to the customer's JSON Schema, and invalid or failed evaluations retry with bounded attempts. Cloud Tasks schedules each evaluation, while durable database leases make task delivery safe to retry.

## Storage and worker boundaries

The Redis capacity hash is updated in Lua so customer, number, provider-account, route, runtime and platform limits are checked and reserved in one atomic operation. It keeps a single reservation record per call or pending outbound job, expires unanswered pending reservations, and retains active calls until explicit cleanup. If Redis is not configured, local development uses an in-process counter.

When Cloud Storage is configured, platform WAVs are uploaded after the recorder closes the file through the XML API using a dedicated service-account HMAC key and the S3-compatible boto3 client. Cloud Storage handles encryption at rest; authorized retrieval returns a short-lived signed download link. Public access prevention and uniform bucket-level access are enabled, and the operator must configure lifecycle retention. Provider-side recording continues to stay at the carrier. Existing S3 objects must be copied to Cloud Storage under the same object keys before deploying the GCS-backed adapter for calls that reference those recordings.

## Delivery boundaries

Live Vobiz origination, signed callbacks on the new account-specific paths, direct browser/mobile client playback, GCS HMAC permissions, and the configured evaluator still need end-to-end validation. Supply actual customer/carrier configuration and test credentials for live provider checks. Shared event delivery and runtime configuration refresh remain necessary before multiple Cloud Run instances. Reconcile missing carrier terminal callbacks before releasing uncertain slots. A provider's calls-per-second limit is separate from channel count.
