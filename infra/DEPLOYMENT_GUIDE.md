# Deployment guide: dev and prod

This guide separates the values you provide from the credentials Terraform creates. Start with dev and use it to validate the whole path before preparing prod.

## What you need to collect

| Value | Where to get it | Where it goes |
| --- | --- | --- |
| Dev and prod GCP project IDs | Google Cloud Console → project selector → create or select a project. Enable billing on each. | `project_id` in `infra/environments/dev.tfvars` and `prod.tfvars` |
| Terraform state bucket names | Create one globally unique bucket per environment in Google Cloud Console → Cloud Storage → Buckets. Use `asia-south1`, uniform bucket-level access, public access prevention, and object versioning. | Shell variables `TF_STATE_BUCKET_DEV` and `TF_STATE_BUCKET_PROD` when running `infra/deploy.sh` |
| Recording bucket names | Choose two other globally unique names. Terraform creates these private buckets in the matching GCP project. Do not reuse the Terraform state buckets. | `recording_gcs_bucket` in each environment's `.tfvars` file |
| Super-admin email | The email address you will use to register/sign in to ChiefVoice. | `super_admin_emails` in each `.tfvars` file |
| Vercel project access | Vercel dashboard access to the `chiefvoice-prod` project and the dev project. | Set `API_GATEWAY_URL`, `VITE_API_BASE_URL`, and `VITE_WEBSOCKET_BASE_URL` in each project as described below |
| Vobiz account credentials | Vobiz dashboard → account Auth ID and Auth Token for the account that owns the numbers. | Enter them in ChiefVoice → Phone numbers → Add connection after the app is running. They are stored encrypted by the app; do not put them in Git, Vercel, or the tfvars files. |

The API, media, Cloud Tasks, database, Redis, operator, media-signing, and provider-encryption credentials are created by Terraform and stored in Secret Manager. Cloud Run accesses the private recording bucket with its attached service account through Application Default Credentials. Terraform state also contains sensitive generated values, so keep the state buckets private and versioned. Do not download a service-account JSON key for local Terraform; use Google Application Default Credentials (ADC).

## GitHub Actions deployment with Workload Identity Federation

Production deploys automatically when a push to `main` changes `backend/**`, `speech/**`, `infra/**`, or `.github/workflows/deploy-prod.yml`. It can also be dispatched manually with the `confirm_deploy` checkbox. The dev workflow is manual and requires the same checkbox. Both check out the private TTS source, build the API, media, STT, and TTS images, and apply Terraform with short-lived Google credentials. Configure a required reviewer on the GitHub environment if you want an approval gate. Neither workflow uses a service-account JSON key.

The confirmed production target is GCP project `chiefvoice-service` (`577933119654`) in `asia-south1`. Its production workflow is `.github/workflows/deploy-prod.yml`; set up its WIF provider with the repository and `prod` environment restricted to `chiefxai/Chief_Voice`, `prod`, and `main`:

```text
google.subject=assertion.sub,attribute.repository=assertion.repository,attribute.ref=assertion.ref,attribute.environment=assertion.environment
assertion.repository_owner=='chiefxai' && assertion.repository=='chiefxai/Chief_Voice' && assertion.environment=='prod' && assertion.ref=='refs/heads/main'
```

Use issuer `https://token.actions.githubusercontent.com/`. Create the production provider and deployment service account in `chiefvoice-service`; the exact provider resource name will be `projects/577933119654/locations/global/workloadIdentityPools/github-actions/providers/chiefvoice-prod`, and the service account will be `chiefvoice-prod-deploy@chiefvoice-service.iam.gserviceaccount.com`. Bind the provider to this account with `roles/iam.workloadIdentityUser`, scoped to the `attribute.repository/chiefxai/Chief_Voice` principal set. The deploy identity needs permissions to manage the resources declared in `infra/main.tf`, enable APIs, submit Cloud Build builds, and manage project IAM bindings. Grant `roles/storage.objectAdmin` on the Terraform state bucket. These are infrastructure access grants in the production project; review them before applying.

```bash
gcloud config set project chiefvoice-service
gcloud iam workload-identity-pools create github-actions \
  --location=global \
  --display-name="GitHub Actions"

gcloud iam workload-identity-pools providers create-oidc chiefvoice-prod \
  --location=global \
  --workload-identity-pool=github-actions \
  --issuer-uri="https://token.actions.githubusercontent.com/" \
  --attribute-mapping="google.subject=assertion.sub,attribute.repository=assertion.repository,attribute.ref=assertion.ref,attribute.environment=assertion.environment" \
  --attribute-condition="assertion.repository_owner=='chiefxai' && assertion.repository=='chiefxai/Chief_Voice' && assertion.environment=='prod' && assertion.ref=='refs/heads/main'"

gcloud iam service-accounts create chiefvoice-prod-deploy \
  --display-name="ChiefVoice production GitHub deployer"

DEPLOYER="chiefvoice-prod-deploy@chiefvoice-service.iam.gserviceaccount.com"
PROJECT_NUMBER="577933119654"

gcloud iam service-accounts add-iam-policy-binding "$DEPLOYER" \
  --role="roles/iam.workloadIdentityUser" \
  --member="principalSet://iam.googleapis.com/projects/$PROJECT_NUMBER/locations/global/workloadIdentityPools/github-actions/attribute.repository/chiefxai/Chief_Voice"

for ROLE in \
  roles/editor \
  roles/iam.serviceAccountAdmin \
  roles/iam.serviceAccountUser \
  roles/resourcemanager.projectIamAdmin \
  roles/serviceusage.serviceUsageAdmin \
  roles/storage.admin \
  roles/cloudbuild.builds.editor \
  roles/secretmanager.admin \
  roles/artifactregistry.admin; do
  gcloud projects add-iam-policy-binding chiefvoice-service \
    --member="serviceAccount:$DEPLOYER" \
    --role="$ROLE"
done

STATE_BUCKET="chiefvoice-service-prod-tfstate-577933119654"
gcloud storage buckets create "gs://$STATE_BUCKET" \
  --project=chiefvoice-service \
  --location=asia-south1 \
  --uniform-bucket-level-access \
  --public-access-prevention
gcloud storage buckets update "gs://$STATE_BUCKET" --versioning

gcloud storage buckets add-iam-policy-binding \
  "gs://$STATE_BUCKET" \
  --member="serviceAccount:$DEPLOYER" \
  --role="roles/storage.objectAdmin"
```

The deploy account has broad infrastructure permissions in the production project. Keep the `prod` GitHub environment restricted and do not reuse this account for dev.

The commands above create a new private, versioned production state bucket named `chiefvoice-service-prod-tfstate-577933119654`; this keeps the new prod state separate from the existing state bucket. The workflow uses the `chiefvoice/prod` prefix. The existing `chiefvoice-service` bucket already contains data and must not be used as the recording bucket; the production tfvars example proposes the separate name `chiefvoice-service-prod-recordings-577933119654`.

Add these values to **Settings → Environments → prod → Environment variables**:

| Variable | Production value/source |
| --- | --- |
| `GCP_PROJECT_ID` | `chiefvoice-service` |
| `GCP_WORKLOAD_IDENTITY_PROVIDER` | `projects/577933119654/locations/global/workloadIdentityPools/github-actions/providers/chiefvoice-prod` |
| `GCP_DEPLOY_SERVICE_ACCOUNT` | `chiefvoice-prod-deploy@chiefvoice-service.iam.gserviceaccount.com` |
| `TF_STATE_BUCKET` | `chiefvoice-service-prod-tfstate-577933119654` |
| `RECORDING_GCS_BUCKET` | `chiefvoice-service-prod-recordings-577933119654` (verify this globally unique name is available during the first apply) |
| `SUPER_ADMIN_EMAILS` | Comma-separated platform-admin emails. Add the production sign-in email only to the private GitHub `prod` environment variables. |

Add a GitHub **repository Actions secret** named `TTS_REPO_READ_TOKEN`. Create a fine-grained token with read-only Contents access to `chiefxai/chief-voice-tts-modal-backend`. Both deployment workflows use it only to check out the private TTS source before building its Cloud Run image. Do not put this token in Terraform variables, Vercel, or application runtime settings.

The dev workflow uses the separate GitHub environment `dev` and must point to a separate dev GCP project and state bucket. Do not set its project to `chiefvoice-service`; that project is the production target. Do not put Vobiz credentials, database/Redis passwords, or service-account keys in GitHub variables. Customer provider credentials belong in the app, and generated infrastructure credentials belong in Secret Manager/state.

## 1. Prepare Google Cloud

Production is targeted at the existing `chiefvoice-service` project in `asia-south1`. A separate dev project is still required before setting up the `dev` GitHub environment; do not reuse the production project for dev. Project IDs must be unique in Google Cloud and billing must be enabled. The Google identity performing first-time setup needs permission to enable APIs and create Artifact Registry, VPC networking, service accounts/IAM bindings, Cloud Run, API Gateway, Cloud Tasks, a Compute Engine VM, Secret Manager, and Cloud Storage. A project Owner can perform the initial setup; an organization administrator may need to allow the required services and IAM grants.

Google Cloud API Gateway is not available in Mumbai (`asia-south1`), so this setup deploys the REST Gateway in Tokyo (`asia-northeast1`) and keeps the API, media worker, database, Redis, and recording bucket in Mumbai. The gateway uses its generated `gateway.dev` hostname. Vercel proxies browser `/api/*` requests to the gateway at the same frontend origin, keeping login cookies first-party. The media worker uses its direct Cloud Run `run.app` URL for WebSockets. No custom backend domain or external HTTPS load balancer is provisioned. See [API Gateway supported regions](https://cloud.google.com/api-gateway/docs/deployment-model#regions) and [Vercel external rewrites](https://vercel.com/docs/routing/rewrites).

Install Terraform 1.7 or newer and the Google Cloud CLI. In a terminal, sign in as the Google identity that has the permissions above:

```sh
gcloud init
gcloud auth application-default login
gcloud config set project YOUR_DEV_PROJECT_ID
```

Create a Terraform state bucket in each project (or in a separate controlled project), with access granted only to the deployment identities. Use separate names, such as `chiefvoice-dev-tfstate-UNIQUE` and `chiefvoice-prod-tfstate-UNIQUE`. Do not make either bucket public. The deploy script uses separate state prefixes, but separate buckets give dev and prod an additional isolation boundary.

## 2. Fill in the environment files

From the repository root:

```sh
cp infra/environments/dev.tfvars.example infra/environments/dev.tfvars
cp infra/environments/prod.tfvars.example infra/environments/prod.tfvars
```

Edit each file. Replace the project ID and recording bucket name. Put the account email that should have platform-admin access in `super_admin_emails`. Keep the provided frontend and cookie domains unless you are intentionally changing the frontend DNS plan. The API Gateway and media Cloud Run endpoints use Google-generated hostnames. Use different project IDs, recording bucket names, and state buckets for dev and prod.

The real `.tfvars` files are ignored by Git. Do not add `terraform.tfvars`, `.env` files, credential JSON files, Vobiz tokens, or database passwords to the repository.

## 3. Deploy dev first

Make sure the dev project is selected and run:

```sh
gcloud config set project YOUR_DEV_PROJECT_ID
export TF_STATE_BUCKET_DEV=YOUR_DEV_TERRAFORM_STATE_BUCKET
./infra/deploy.sh dev
```

The script initializes remote Terraform state, enables the required Google APIs, creates the image repository, builds the backend, Sherpa STT, and ChiefVoice TTS images, and applies the API and media services plus IAM-protected speech services, API Gateway, Cloud Tasks queue, Postgres/Redis VM, Secret Manager entries, and recording bucket. In production, API, media, STT, and TTS each keep one minimum instance warm; dev defaults to zero minimum instances. The managed speech services are capped at ten production instances and have no public invoker; only the backend service account can call them with an OIDC identity token. Once the Gateway exists, the script reads its generated hostname and the media Cloud Run URL, updates the ignored tfvars, and applies those URLs to the Cloud Run services. Regional app and data resources run in Mumbai (`asia-south1`); API Gateway runs in Tokyo (`asia-northeast1`). No external load balancer is provisioned.

For local deploys, check out the private TTS repository and point the script at it:

```sh
git clone https://github.com/chiefxai/chief-voice-tts-modal-backend.git ../chief-voice-tts-modal-backend
TTS_SOURCE_DIR="$PWD/../chief-voice-tts-modal-backend" ./infra/deploy.sh dev
```

After deployment, read the environment outputs:

```sh
terraform -chdir=infra output
```

Add only `dev.voice.elvoryx.in` to the dev Vercel project and use the DNS target Vercel displays. No API or media DNS records are required; Terraform outputs the generated API Gateway and Cloud Run URLs.

## 4. Configure Vercel dev

In Vercel, import `chiefxai/Chief_Voice` as a new project for dev. Set **Root Directory** to `frontend`; use the repository's Vite build configuration and output `dist`. Add `dev.voice.elvoryx.in` as the project domain. Under **Project Settings → Environment Variables**, add these values for the deployment environment used by this project:

```text
VITE_DEPLOY_ENV=dev
API_GATEWAY_URL=<copy the complete api_gateway_url Terraform output>
VITE_API_BASE_URL=/api
VITE_WEBSOCKET_BASE_URL=https://<generated-media-service>.run.app
```

Save and redeploy. `API_GATEWAY_URL` is read by Vercel routing and is not embedded in the browser bundle. The two `VITE_*` values are public. Never put a private key, provider token, database URL, or operator token in a `VITE_*` variable. If an endpoint changes, redeploy the project for the new value to reach the frontend.

## 5. Verify dev before prod

Open `https://dev.voice.elvoryx.in`, register/sign in using the email listed in `super_admin_emails`, and confirm the app can reach the API. Then connect the Vobiz account from the Phone numbers page using its Auth ID and Auth Token. Check that the purchased numbers appear and verify inbound/outbound routing only on a test number. Confirm browser WebSocket sessions and recording access before using real callers.

The stack deploys Sherpa Tamil/English STT and ChiefVoice Indic TTS. Live agents can select these from their stage provider/model fields. The media service uses the CPU based `chiefvoice-managed` conversation runtime, which calls the configured LLM provider and the selected STT/TTS services without an external speech WebSocket. The default runtime capacity is twenty simultaneous calls. Hugging Face remains available as an alternate runtime if `runtime_provider`, `runtime_url`, and the optional `runtime_audience` are set in the environment tfvars. The pilot instructions in `LIVE_VOBIZ_PILOT.md` remain local-only.

## 6. Prepare prod

The production Vercel project `chiefvoice-prod` is linked to `chiefxai/Chief_Voice`, uses **Root Directory** `frontend`, and serves `voice.elvoryx.in`. The frontend proxies REST requests to the generated API Gateway hostname and connects to the media service using its generated Cloud Run hostname. Do not add custom backend domains or a load balancer. Live voice uses the configured CPU runtime in the media Cloud Run service. The production project variables are:

```text
VITE_DEPLOY_ENV=prod
API_GATEWAY_URL=<copy the complete api_gateway_url Terraform output>
VITE_API_BASE_URL=/api
VITE_WEBSOCKET_BASE_URL=https://<generated-media-service>.run.app
```

Deploy the backend to the production GCP project and state bucket:

```sh
gcloud config set project YOUR_PROD_PROJECT_ID
export TF_STATE_BUCKET_PROD=YOUR_PROD_TERRAFORM_STATE_BUCKET
./infra/deploy.sh prod
terraform -chdir=infra output
```

After `./infra/deploy.sh prod`, copy `api_gateway_url` and `media_service_url` from Terraform output into the Vercel environment variables above and redeploy. Validate `/health`, login, REST calls, WebSocket sessions, and provider callback URLs before onboarding users. The legacy backend DNS names `api.voice.elvoryx.in` and `media.voice.elvoryx.in` are not used; remove their DNS records if they still exist. Keep the prod project private while validating the route and call flow.

## Credential placement and current limitations

- **Google credentials:** stay in local `gcloud`/ADC credential storage. Do not commit or upload them. Cloud Run uses attached service identities and Secret Manager.
- **Vobiz Auth ID and Auth Token:** enter them in the app's provider connection form. Do not put per-customer credentials in deployment files.
- **Database/Redis and app signing keys:** Terraform generates these and injects them from Secret Manager. Do not manually copy them into Vercel.
- **Super-admin email:** set it in the environment `.tfvars`; create/sign in with that same email in the app.
- **Speech stages:** Sherpa STT and ChiefVoice TTS run as IAM protected CPU Cloud Run services and remain the new-agent defaults for Tamil. Optional Google Cloud STT and TTS use the API/media service account through Application Default Credentials, with the Google APIs enabled and the minimum Terraform IAM grants applied; no service-account key is needed on Cloud Run. For local testing, configure Application Default Credentials with `gcloud auth application-default login`. Google speech APIs are opt-in and may incur separate usage charges. The selected LLM provider credentials are read server-side from the encrypted platform credential store, except Vertex AI which uses the attached identity when no explicit key is configured. New agents default to Gemini 3.5 Flash Lite for Vertex. `runtime_max_calls` defaults to `20` and `max_calls` defaults to `30`; adjust them only after checking service capacity and provider quotas.
- **Post-call model provider credentials:** the current Terraform stack does not provision/configure model-provider tokens. Add those only through a future server-side Secret Manager integration; never expose them through frontend variables.
- **Production identity:** this deployment currently uses the built-in local email/password auth provider. It does not yet integrate Keycloak or Cognito, verified invitations, or account recovery. Do not onboard customer accounts to prod until that identity and onboarding policy is completed.

## Stop and inspect

The apply creates billable API Gateway, Cloud Run, VM, disk, Cloud Tasks, and storage resources in each project. No external HTTPS load balancer is provisioned. Deploy dev first and inspect the plan. The VM is the requested 2 vCPU / 4 GB / 50 GB shape and hosts both Postgres and Redis; it is not a highly available database tier. Set up and verify encrypted off-VM backups before storing customer call data.
