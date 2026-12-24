# ChiefVoice environments and deployment

For the operator checklist covering credential sources, exact per-environment files, DNS, and Vercel variables, see [Deployment guide: dev and prod](DEPLOYMENT_GUIDE.md).

ChiefVoice uses two independently deployed environments:

| Environment | Frontend | REST API | WebSocket endpoint |
| --- | --- | --- | --- |
| Dev | `https://dev.voice.elvoryx.in` | `https://api.dev.voice.elvoryx.in` | `https://media.dev.voice.elvoryx.in` |
| Prod | `https://voice.elvoryx.in` | `https://api.voice.elvoryx.in` | `https://media.voice.elvoryx.in` |

Each GCP environment gets its own project, network, REST API and media Cloud Run services, Cloud Tasks queue, Postgres/Redis VM, recording bucket, secrets, and Terraform state. Regional resources run in Mumbai (`asia-south1`); the database VM defaults to `asia-south1-a`, 2 vCPU, 4 GB RAM, and a 50 GB disk. A global external HTTPS Application Load Balancer routes the custom `api.*` and `media.*` hostnames to the matching Mumbai Cloud Run services. The dev environment has its own cookie domain (`.dev.voice.elvoryx.in`) and Redis namespace.

Google Cloud API Gateway does not currently support deployment in Mumbai. The REST API therefore uses a direct Cloud Run serverless NEG behind the HTTPS load balancer to keep the backend in one region and retain `api.voice.elvoryx.in`.

## Runtime topology

- **REST API Cloud Run service** serves browser HTTP requests and telephony callbacks. The HTTPS load balancer routes the `api.*` host to this service. The service also exposes the authenticated internal Cloud Tasks handler.
- **Media Cloud Run service** accepts Vobiz and direct-call WebSockets, plus the customer live-event WebSocket. The `media.*` host maps directly to this service.
- **Speech runtime** is not provisioned. `VOICE_RUNTIME_MAX_CALLS` defaults to `0`, so live speech sessions stay disabled until a hosted speech WebSocket runtime is configured. The backend retains its provider adapter and optional OIDC audience support for a future runtime.
- **Cloud Tasks** invokes the REST API task handler with a Cloud Run OIDC identity to evaluate completed post-call sessions. The durable job table is the source of truth; the API dispatcher recovers task enqueue failures.
- **Postgres and Redis** share the private VM. Both Cloud Run services use the same database and Redis secrets. Redis backs call capacity and cross-service live-event fanout.

The REST API and media services use the same image with `VOICE_SERVICE_ROLE=api` or `media`. The role gate restricts API instances to HTTP and media instances to health checks and the approved WebSocket paths. A PostgreSQL advisory lock serializes store initialization while either service runs schema migrations.

The existing Vercel project `chief-voice` owns the production hostname `voice.elvoryx.in`, but it is linked to `chiefxai/chief-voice`, not this repository (`chiefxai/Chief_Voice`). A separate Vercel project named `chiefvoice-prod` is already linked to this repository, rooted at `frontend`, and has a successful deployment on its generated `vercel.app` hostname. Keep `voice.elvoryx.in` on the existing project until the new GCP API and media services are healthy. A separate dev Vercel project can use `dev.voice.elvoryx.in` after a dev GCP project is available.

## One-time setup

1. Production uses the existing GCP project `chiefvoice-service`; a separate GCP project is still needed for dev. Enable billing and authenticate `gcloud` as an identity that can deploy the stack.
2. Create a new protected, versioned GCS Terraform state bucket for prod named `chiefvoice-service-prod-tfstate-577933119654`. Keep dev state in a different bucket. Grant state access only to the deployment identity for that environment. Terraform state contains generated database, Redis, operator, media-signing, and provider-encryption credentials.
3. Create DNS records for `voice.elvoryx.in` and `dev.voice.elvoryx.in` to the respective Vercel projects. Terraform outputs `api_load_balancer_ip`; add A records for the corresponding `api.*` and `media.*` domains after the GCP apply.
4. Copy `infra/environments/dev.tfvars.example` to `infra/environments/dev.tfvars` and `prod.tfvars.example` to `prod.tfvars`. Fill in the project IDs, globally unique recording bucket names, and admin emails. Actual tfvars files are ignored by Git.

Use a different GCP project and state bucket per environment. This also prevents a dev apply from sharing state or production credentials. `infra/deploy.sh` only accepts `dev` or `prod` and uses a distinct state prefix (`chiefvoice/dev` or `chiefvoice/prod`) in the selected bucket.

## Deploy the backend

From the repository root, set the state bucket variables and deploy one environment at a time:

```sh
export TF_STATE_BUCKET_DEV=your-dev-state-bucket
export TF_STATE_BUCKET_PROD=your-prod-state-bucket
./infra/deploy.sh dev
```

Inspect and approve both Terraform plans. After dev is ready, deploy prod with `./infra/deploy.sh prod`. The script initializes the matching remote state, creates required Google APIs and Artifact Registry, builds the backend image, and applies the API/media Cloud Run services, VM, private networking, Secret Manager, recording storage, and HTTPS load balancer. Regional application resources use Mumbai (`asia-south1`); the HTTPS load balancer is global to support the confirmed custom API hostname `api.voice.elvoryx.in`.

No hosted speech runtime is included. Live voice sessions remain disabled by the default runtime capacity of zero until an external speech WebSocket endpoint is available and configured.

Cloud Run can scale the API and media roles independently. PostgreSQL and Redis share a single VM as requested. They are not a highly available database tier; configure encrypted off-VM backups and validate restore before storing customer data.

## Deploy the frontend

Set these Vercel build environment variables for each environment. Values must match the environment endpoints exactly; the Vercel build fails if they are missing or cross-wired.

| Variable | Dev value | Prod value |
| --- | --- | --- |
| `VITE_DEPLOY_ENV` | `dev` | `prod` |
| `VITE_API_BASE_URL` | `https://api.dev.voice.elvoryx.in` | `https://api.voice.elvoryx.in` |
| `VITE_WEBSOCKET_BASE_URL` | `https://media.dev.voice.elvoryx.in` | `https://media.voice.elvoryx.in` |

Deploy dev from its Vercel project and verify login, API access, WebSocket calls, recordings, and provider callbacks before promoting a release to prod. The frontend calls the configured API origin directly, so API CORS must allow the exact frontend origin set in the matching tfvars file. Do not use the old production-only `/api` rewrite for dev traffic.

## Authentication rollout boundary

The only implemented backend auth provider is local email/password auth. It is suitable for a private development environment but is not a customer-ready production identity integration. Keycloak/Cognito adapters, verified/invited registration, account recovery, and login/registration rate limiting are not implemented. Keep the prod frontend private and do not onboard customers until the production identity provider and onboarding policy are in place. The Terraform currently sets `VOICE_AUTH_PROVIDER=local` for both environments.

## Storage and operations

- Recordings use private Google Cloud Storage with uniform bucket-level access, public access prevention, and versioning. Set a lifecycle/retention policy that matches the recording policy before customer calls.
- Cloud Run accesses the private recording bucket with its attached service account through Application Default Credentials. No storage service-account or HMAC key is created. State snapshots and backups must be protected like credentials.
- Workspace-owned Vobiz credentials are encrypted with a stable provider-credential key in Secret Manager. Keep that key and Terraform state protected; changing the key without re-encrypting stored credentials makes them unreadable.
- The media Cloud Run service is publicly invokable for browser WebSocket sessions. The REST service is also public-invoker so the HTTPS load balancer can reach it. App sessions still enforce user and workspace permissions; application authentication remains required for customer routes.
- PostgreSQL and Redis are on the same private VM. Terraform does not configure automated database backups, point-in-time recovery, or HA.
