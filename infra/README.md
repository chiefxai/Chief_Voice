# ChiefVoice environments and deployment

For the operator checklist covering credential sources, exact per-environment files, DNS, and Vercel variables, see [Deployment guide: dev and prod](DEPLOYMENT_GUIDE.md).

ChiefVoice uses two independently deployed environments:

| Environment | Frontend | REST API (browser) | Media WebSockets |
| --- | --- | --- | --- |
| Dev | `https://dev.voice.elvoryx.in` | Same-origin `/api` via Vercel | Direct Mumbai Cloud Run URL |
| Prod | `https://voice.elvoryx.in` | Same-origin `/api` via Vercel | Direct Mumbai Cloud Run URL |

Each GCP environment gets its own project, network, REST API and media Cloud Run services, API Gateway, Cloud Tasks queue, Postgres/Redis VM, recording bucket, secrets, and Terraform state. Cloud Run and data resources run in Mumbai (`asia-south1`); API Gateway uses Tokyo (`asia-northeast1`) because API Gateway is not offered in Mumbai. The database VM defaults to `asia-south1-a`, 2 vCPU, 4 GB RAM, and a 50 GB disk. The browser calls the generated API Gateway hostname through a same-origin Vercel `/api` proxy so auth cookies remain first-party. Media WebSockets connect directly to the media service's `run.app` URL. The dev environment has its own cookie domain (`.dev.voice.elvoryx.in`) and Redis namespace.

The REST API uses the generated API Gateway hostname, and the media service uses its direct Cloud Run hostname. No external HTTPS load balancer or custom backend DNS records are created. Vercel proxies browser `/api/*` requests to API Gateway.

## Runtime topology

- **API Gateway** exposes the REST API at its generated `gateway.dev` hostname. Browser requests use Vercel's same-origin `/api` proxy, and telephony callbacks use the generated gateway URL. Cloud Tasks invokes the API's direct Cloud Run URL with a Cloud Run audience so its OIDC token is validated by the service.
- **REST API Cloud Run service** serves API Gateway requests and provider callbacks. It also exposes the authenticated internal Cloud Tasks handler.
- **Programmatic Cloud Run function** serves programmatic outbound requests and their carrier callbacks. Programmatic outbound API requests and dispatch remain on this service.
- **Media Cloud Run service** handles inbound Vobiz answer, hangup, and recording callbacks through API Gateway, then accepts Vobiz and direct-call WebSockets plus the customer live-event WebSocket at its direct generated Cloud Run URL. Production keeps one media instance warm so routing the answer callback here does not move the cold-start delay to media.
- **Managed speech services** keep one STT and one TTS instance warm in production. Cloud Run startup probes wait for their models to load before considering the services ready. Dev defaults to scale-to-zero.
- **Live voice** uses the CPU based `chiefvoice-managed` runtime in the media service. It composes the selected agent STT, LLM, and TTS providers and defaults to one concurrent live call. `runtime_url` and `runtime_audience` are only needed when choosing an external WebSocket runtime such as Hugging Face.
- **Cloud Tasks** invokes the REST API task handler with a Cloud Run OIDC identity to evaluate completed post-call sessions. The durable job table is the source of truth; the API dispatcher recovers task enqueue failures.
- **Postgres and Redis** share the private VM. Both Cloud Run services use the same database and Redis secrets. Redis backs call capacity and cross-service live-event fanout.

The REST API and media services use the backend image with `VOICE_SERVICE_ROLE=api` and `media`. The programmatic function packages the same backend Python module and uses the Functions Framework HTTP entry point with `VOICE_SERVICE_ROLE=programmatic`. The role gate restricts each runtime to its intended routes; media serves the inbound Vobiz callbacks and approved WebSocket paths. A PostgreSQL advisory lock serializes store initialization while services run schema migrations.

The production Vercel project `chiefvoice-prod` is linked to `chiefxai/Chief_Voice`, rooted at `frontend`, and serves `voice.elvoryx.in`. A separate dev Vercel project can use `dev.voice.elvoryx.in` after a dev GCP project is available.

## One-time setup

1. Production uses the existing GCP project `chiefvoice-service`; a separate GCP project is still needed for dev. Enable billing and authenticate `gcloud` as an identity that can deploy the stack.
2. Create a new protected, versioned GCS Terraform state bucket for prod named `chiefvoice-service-prod-tfstate-577933119654`. Keep dev state in a different bucket. Grant state access only to the deployment identity for that environment. Terraform state contains generated database, Redis, operator, media-signing, and provider-encryption credentials.
3. Create DNS records only for `voice.elvoryx.in` and `dev.voice.elvoryx.in` on the respective Vercel projects. The API Gateway and media endpoints use generated Google hostnames, so no backend DNS records are required. Remove the old `api.*` and `media.*` DNS records after the Vercel cutover is verified.
4. Copy `infra/environments/dev.tfvars.example` to `infra/environments/dev.tfvars` and `prod.tfvars.example` to `prod.tfvars`. Fill in the project IDs, globally unique recording bucket names, and admin emails. Actual tfvars files are ignored by Git.

Use a different GCP project and state bucket per environment. This also prevents a dev apply from sharing state or production credentials. `infra/deploy.sh` only accepts `dev` or `prod` and uses a distinct state prefix (`chiefvoice/dev` or `chiefvoice/prod`) in the selected bucket.

## Deploy the backend

From the repository root, set the state bucket variables and deploy one environment at a time:

```sh
export TF_STATE_BUCKET_DEV=your-dev-state-bucket
export TF_STATE_BUCKET_PROD=your-prod-state-bucket
./infra/deploy.sh dev
```

Inspect and approve both Terraform plans. After dev is ready, deploy prod with `./infra/deploy.sh prod`. The script initializes the matching remote state, enables required APIs, builds the backend, Sherpa STT, and ChiefVoice TTS images, and applies the API/media and private speech Cloud Run services, API Gateway, VM, private networking, Secret Manager, and recording storage. It then records the generated Gateway and media URLs and reapplies Cloud Run with those origins. CI also needs the repository Actions secret `TTS_REPO_READ_TOKEN` with read-only access to the private TTS repository.

The stack includes CPU-only IAM-protected Sherpa STT and ChiefVoice TTS services, with no public invoker. Live voice sessions still require the Hugging Face conversation runtime WebSocket endpoint; the default runtime capacity is zero until that endpoint and capacity are configured.

Cloud Run can scale the API and media roles independently. PostgreSQL and Redis share a single VM as requested. They are not a highly available database tier; configure encrypted off-VM backups and validate restore before storing customer data.

## Deploy the frontend

Set these Vercel build environment variables for each environment. Values must match the environment endpoints exactly; the Vercel build fails if they are missing or cross-wired.

| Variable | Dev value | Prod value |
| --- | --- | --- |
| `VITE_DEPLOY_ENV` | `dev` | `prod` |
| `API_GATEWAY_URL` | Generated `api_gateway_url` output | Generated `api_gateway_url` output |
| `VITE_API_BASE_URL` | `/api` | `/api` |
| `VITE_WEBSOCKET_BASE_URL` | Generated `media_service_url` output | Generated `media_service_url` output |

Deploy dev from its Vercel project and verify login, API access, WebSocket calls, recordings, and provider callbacks before promoting a release to prod. The `/api` request is proxied by Vercel to the environment-specific Gateway hostname, preserving first-party cookies. WebSocket traffic uses the generated Cloud Run media URL. API CORS continues to allow the exact frontend origin set in the matching tfvars file.

## Authentication rollout boundary

The only implemented backend auth provider is local email/password auth. It is suitable for a private development environment but is not a customer-ready production identity integration. Keycloak/Cognito adapters, verified/invited registration, account recovery, and login/registration rate limiting are not implemented. Keep the prod frontend private and do not onboard customers until the production identity provider and onboarding policy are in place. The Terraform currently sets `VOICE_AUTH_PROVIDER=local` for both environments.

## Storage and operations

- Recordings use private Google Cloud Storage with uniform bucket-level access, public access prevention, and versioning. Set a lifecycle/retention policy that matches the recording policy before customer calls.
- Cloud Run accesses the private recording bucket with its attached service account through Application Default Credentials. No storage service-account or HMAC key is created. State snapshots and backups must be protected like credentials.
- Workspace-owned Vobiz credentials are encrypted with a stable provider-credential key in Secret Manager. Keep that key and Terraform state protected; changing the key without re-encrypting stored credentials makes them unreadable.
- The media Cloud Run service is publicly invokable for browser WebSocket sessions. The REST service is publicly invokable so API Gateway and telephony providers can reach it. App sessions still enforce user and workspace permissions; application authentication remains required for customer routes.
- PostgreSQL and Redis are on the same private VM. Terraform does not configure automated database backups, point-in-time recovery, or HA.
