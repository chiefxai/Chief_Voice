# ChiefVoice Console

A voice operations console for the provider-neutral voice platform. The React frontend connects to the FastAPI backend for call history, capacity, outbound requests, recording settings, post-call analysis, and direct browser voice sessions.

## Project layout

| Folder | Contents |
|---|---|
| [frontend/](frontend/) | React, TypeScript, Material UI, React Query, Axios, and Vite |
| [backend/](backend/) | FastAPI service, voice bridge, provider adapters, Python dependencies, and pilot scripts |
| [data/](data/) | Local runtime data and pilot files, created separately and excluded from Git |

The [design notes](DESIGN_NOTES.md), [architecture](ARCHITECTURE.md), [project plan](VOICE_PLATFORM_PROJECT_PLAN.md), and [live Vobiz guide](LIVE_VOBIZ_PILOT.md) describe the platform and carrier setup.

The [observability guide](OBSERVABILITY.md) describes OpenTelemetry setup, trace propagation, component coverage, metrics, and data-safety rules.

## Run locally

Install Python 3.11 or newer, [uv](https://docs.astral.sh/uv/), and Node.js 20.19 or newer.

From the repository root run

~~~bash
uv sync --project backend --locked
npm --prefix frontend ci
./start.sh
~~~

Open http://127.0.0.1:5173. The API listens on http://127.0.0.1:8080. The Vite development server forwards API and media requests to the backend. The backend creates local pilot data on first launch and reuses existing files under `data/pilot/`.

To start the services separately

~~~bash
uv run --project backend python backend/scripts/run_dev.py
npm --prefix frontend run dev
~~~

The local console defaults to customer `default`. Set `VITE_CUSTOMER_ID` when starting Vite to use another configured customer. Set `VOICE_BACKEND_URL` to change the development proxy target. Browser API requests use an HttpOnly sign-in cookie; the Vite proxy no longer injects the operator token.

## Accounts and workspace roles

Live mode supports email/password accounts, private sessions, workspace creation, and team membership. The first account owner can add existing accounts from the profile menu’s **Manage team** action. New members sign up first, then an owner or admin can add their email. Session cookies are HttpOnly, SameSite Lax, and Secure by default; local development sets Secure off for the HTTP dev origin. Set `VOICE_AUTH_COOKIE_SECURE=true` behind HTTPS.

| Role | Workspace access |
|---|---|
| Owner | Read and write all workspace features; manage admins, members, viewers, and membership. |
| Admin | Read and write; add/remove members and viewers; manage member/viewer roles. Only owners can grant or manage admin roles. |
| Member | Read and write workspace features. |
| Viewer | Read only. The API rejects create, update, and delete requests. |

The backend uses the `AuthProvider` contract in `backend/voice_platform/auth.py`. `VOICE_AUTH_PROVIDER=local` selects the built-in email/password provider, which uses the configured database. The local runner assigns the configured `default` pilot workspace to the first account as owner. The Terraform deployment still uses this local provider; a Keycloak or Cognito adapter and production onboarding policy are not implemented. Legacy operator and customer bearer credentials remain for internal/service access; the browser does not receive the operator token.

## Super-admin pricing

Platform administrators are selected with the backend `VOICE_SUPER_ADMIN_EMAILS` comma-separated allowlist. This role is separate from workspace owner/admin roles. The platform pricing page defines both provider cost and customer price for each supported provider and usage unit; workspace Usage rates remain specific to phone numbers. The local development runner provisions the `demo@chiefvoice.local` development account.

Platform administrators can add or rotate STT, TTS, and LLM provider credentials from each provider card. Values are encrypted at rest with `VOICE_PROVIDER_CREDENTIAL_KEY`; the API only returns whether credentials are configured and never returns saved values. Sarvam accepts an API key and Google Cloud accepts service-account JSON. The platform-managed Sherpa and ChiefVoice services use private Cloud Run IAM and need no admin-stored secret. Sherpa Tamil/English STT and ChiefVoice Indic TTS can be selected on live agents; the remaining provider integrations require their runtime adapters.

## Use the console

Use the ChiefVoice title menu to switch or create workspaces. Workspace creation is scoped to the signed-in account; a new workspace starts with its creator as owner.

- **Overview** shows recent sessions, current capacity, reported durations, and recording defaults.
- **Usage** separates reported call duration from provider billable duration and estimates telephony cost from configurable per-number rates. AI-stage costs will appear once runtime metering is available.
- **Knowledge base** manages workspace collections and their file or URL source records. Agents can select collections for live or post-call use. Post-call evaluation includes readable text files and securely fetched public HTTPS pages; live retrieval and binary document extraction are not connected yet.
- **MCP servers** stores reusable workspace MCP connections. Select them in an agent’s Post-call settings to provide LangChain with those tools.
- **Incoming calls** appear in a live banner through the console event WebSocket. Open the session to see its current status. Vobiz answers through the configured callback and streams audio to the bridge automatically.
- **Call history** opens session details, transcripts, analysis results, and available recordings.
- **Outbound calls** submits immediate or queued batches for configured phone numbers. Scheduling is intentionally unavailable in the current product flow; the backend keeps a dispatch-mode extension point for future use. The backend needs a Vobiz account and source number to originate calls.
- **Voice studio** opens a direct microphone session. Allow microphone access in the browser. It requires a running Hugging Face runtime and a reachable media endpoint.
- **Recording** sets the default for future phone calls. Direct sessions choose their own recording mode.
- **Post-call analysis** configures a LangChain evaluator with a prompt, criteria, JSON output schema, optional MCP tools, and an optional completion webhook. The backend needs a model endpoint to process jobs; successful results are sent with an idempotency key.

Overview and platform analytics use [MUI X Charts](https://mui.com/x/react-charts/) for pie, line, bar, and scatter visualizations. Its SVG charts share the console's MUI styling and provide interactive tooltips. Revoking a workspace API key permanently deletes its record; legacy revoked rows are cleared when the access store starts.

Platform super admins can open **Platform administration → Feature flags** to enable or hide individual workspace features. Settings are saved in the backend database and shared across workspaces. The flag list includes Overview, Call history, Inbound, Outbound, Usage, Agents, Workflows, Knowledge base, MCP servers, Phone numbers, WebSocket connections, Copilot, and Platform pricing.

## Voice runtime and telephony

Start the Hugging Face runtime as described in [the live pilot guide](LIVE_VOBIZ_PILOT.md). The browser studio uses the backend's direct WebSocket path. Vobiz is the current telephony provider. Phone calls also require a public callback origin and a configured Vobiz number. The console can run locally without a carrier.

The console uses a separate WebSocket for call lifecycle updates. It reconnects automatically and refreshes call history after reconnecting. The local Vite proxy forwards both HTTP and WebSocket requests to the backend.

The development proxy is intended for a local workspace. Dev and prod use isolated GCP projects, Terraform state, backend resources, and frontend API/WebSocket endpoints. Follow the [multi-environment deployment guide](infra/README.md) before deploying either environment. See [backend configuration](backend/README.md) and [architecture](ARCHITECTURE.md).

## Build the frontend

~~~bash
npm --prefix frontend run build
~~~

The output is in `frontend/dist/`. On Vercel, set `VITE_API_BASE_URL=/api`, `API_GATEWAY_URL` to the generated environment Gateway URL, and `VITE_WEBSOCKET_BASE_URL` to the generated media Cloud Run URL. The `/api` route stays same-origin so the browser can keep first-party auth cookies.

## Design guidance

The console polish follows [Unslop](https://github.com/heydamir/unslop) by Damir Sokolovsky, licensed under [CC BY 4.0](https://creativecommons.org/licenses/by/4.0/). The guidance has been adapted to the ChiefVoice interface.

## Phone numbers

Open **Deploy → Phone numbers** to connect telephony accounts and view, add, and edit their numbers. Choose a platform or customer account, then set call direction and number and route concurrency limits. Use a nonnegative count or Unlimited. A zero limit pauses new admissions on that scope. Provider account and workspace limits are shown as deployment settings, and effective capacity is bounded by all applicable limits.

The console stores number settings alongside call records in the configured database (SQLite locally, PostgreSQL in the Terraform deployment). The deployment runs a REST API Cloud Run service and a separate media WebSocket service. Redis carries live events across instances, while both services refresh carrier routes from the shared database. Cloud Tasks runs post-call evaluation jobs through the authenticated API task handler. Adding a number in ChiefVoice does not purchase it or configure its routing in the provider dashboard. Configure the provider's inbound callbacks as described in the [live pilot guide](LIVE_VOBIZ_PILOT.md).

Open **Connections → WebSocket** to configure reusable direct connections for browser and mobile clients. Those sessions remain independent of phone numbers and telephony providers.

Each WebSocket connection can restrict session creation and media upgrades to allowed origins and client IPs/CIDR ranges. Empty lists allow all values; when either list is configured, every configured rule set must match. Domain wildcards such as `*.example.com` match subdomains only. If the backend sits behind a trusted reverse proxy, set `VOICE_TRUSTED_PROXY_CIDRS` to its comma-separated IP/CIDR ranges so the backend can safely resolve the original client IP from the right side of `X-Forwarded-For`.

## Prompt templates and call variables

Agent live instructions and the post-call system prompt support named placeholders in `{{variable_name}}` form. Variable names start with a letter or underscore and may contain letters, digits, and underscores. When starting a browser test, phone test, or outbound call, the console extracts the placeholders from the live prompt and enabled post-call prompt and asks for the values. With no placeholders, it shows no variable inputs. Outbound batches use the same supplied values for each destination.

Values are inserted as plain text; templates do not evaluate expressions. The API rejects missing or unknown values, accepts at most 50 distinct variables, and limits each value to 4,000 characters. Each value is inserted only in prompts that reference its name. A value referenced only by the post-call prompt is omitted from the live agent instructions. Queued outbound requests retain their values until dispatch; call responses do not return them.

## Provider registries

The core-engine registry tracks the Hugging Face conversation runtime. Agent profiles separately select STT, TTS and LLM providers and model IDs, with Sherpa Tamil/English and ChiefVoice Indic STT/TTS services available for live calls. Bilingual Tamil/English agents can list both supported languages; the connected TTS stage selects by response script, while STT uses the model selected on the agent. Sarvam and Google Cloud (GCP) remain in the provider catalog; their live stage adapters still need to be connected. Post-call profiles select a provider and model; provider-specific OpenAI-compatible endpoints can be set with `VOICE_POSTCALL_SARVAM_URL` or `VOICE_POSTCALL_GCP_URL`, with the existing `VOICE_POSTCALL_URL` endpoint retained as a fallback. The telephony provider registry tracks carrier capabilities and adapters, with Vobiz implemented. See [provider integration guidance](backend/README.md#adding-a-telephony-provider).

## Knowledge bases

Open **Workspace → Knowledge base** to create workspace collections, save public HTTPS pages, and upload files up to 10 MB. Agent profiles can select separate collections for live and post-call work. Source records are private to the workspace and stored in the backend database. URL content is fetched once when it is added, with public-address validation, no redirects, and a 2 MB limit. At call start, readable text files and fetched pages selected for post-call evaluation are snapshotted into the session’s post-call configuration and supplied to LangChain as untrusted reference material. Binary document extraction and live retrieval still need a runtime integration.

## MCP servers

Open **Workspace → MCP servers** to save reusable Streamable HTTP or SSE server connections. Select those connections under an agent’s **Post-call** settings; the post-call LangChain worker resolves the current server configuration when a session starts. Store bearer secrets in the backend environment and save only the environment variable name in ChiefVoice. A server cannot be deleted while an agent uses it.

## Usage cost estimates

Open **Usage → Rates** to set inbound and outbound telephony rates per phone number and choose the workspace currency. Usage estimates multiply the configured rate by provider-reported billable duration. These estimates use the current configured rates and can differ from the provider invoice. STT, TTS, and LLM costs remain unmetered until the runtime reports usage data.
