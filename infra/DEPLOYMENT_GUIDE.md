# Deployment guide: dev and prod

This guide separates the values you provide from the credentials Terraform creates. Start with dev and use it to validate the whole path before preparing prod.

## What you need to collect

| Value | Where to get it | Where it goes |
| --- | --- | --- |
| Dev and prod GCP project IDs | Google Cloud Console → project selector → create or select a project. Enable billing on each. | `project_id` in `infra/environments/dev.tfvars` and `prod.tfvars` |
| Terraform state bucket names | Create one globally unique bucket per environment in Google Cloud Console → Cloud Storage → Buckets. Use `asia-south1`, uniform bucket-level access, public access prevention, and object versioning. | Shell variables `TF_STATE_BUCKET_DEV` and `TF_STATE_BUCKET_PROD` when running `infra/deploy.sh` |
| Recording bucket names | Choose two other globally unique names. Terraform creates these private buckets in the matching GCP project. Do not reuse the Terraform state buckets. | `recording_gcs_bucket` in each environment's `.tfvars` file |
| Speech runtime WebSocket URL | From the separately hosted Hugging Face Speech-to-Speech runtime or another compatible runtime. It must be reachable by the media Cloud Run service and use the runtime protocol this backend expects. | `runtime_url` in each `.tfvars` file |
| Super-admin email | The email address you will use to register/sign in to ChiefVoice. | `super_admin_emails` in each `.tfvars` file |
| Vercel project access | Vercel dashboard access to the existing `chief-voice` production project and permission to create a dev project. | Set the three `VITE_*` variables in each Vercel project as described below |
| Vobiz account credentials | Vobiz dashboard → account Auth ID and Auth Token for the account that owns the numbers. | Enter them in ChiefVoice → Phone numbers → Add connection after the app is running. They are stored encrypted by the app; do not put them in Git, Vercel, or the tfvars files. |

The API, media, Cloud Tasks, database, Redis, recording HMAC, operator, media-signing, and provider-encryption credentials are created by Terraform and stored in Secret Manager. Terraform state also contains sensitive generated values, so keep the state buckets private and versioned. Do not download a service-account JSON key for local Terraform; use Google Application Default Credentials (ADC).

## GitHub Actions dev deployment with Workload Identity Federation

The repository includes a manual dev deployment workflow at `.github/workflows/deploy-dev.yml`. It runs only from `main`, requires the `confirm_deploy` checkbox, and gets short-lived Google credentials through Workload Identity Federation. It does not use a service-account JSON key. Before running it, create the GCP identity/provider and add the listed values as **GitHub repository environment variables** in the `dev` environment. Configure a required reviewer on that GitHub environment if you want a second approval before Terraform applies changes.

Create the provider with the GitHub repository and environment restricted to `chiefxai/Chief_Voice`, `dev`, and `main`. Use these attribute mappings and condition:

```text
google.subject=assertion.sub,attribute.repository=assertion.repository,attribute.ref=assertion.ref,attribute.environment=assertion.environment
assertion.repository_owner=='chiefxai' && assertion.repository=='chiefxai/Chief_Voice' && assertion.environment=='dev' && assertion.ref=='refs/heads/main'
```

Use issuer `https://token.actions.githubusercontent.com/`. These commands create the provider and a dedicated deploy identity. They change IAM in the dev project; review the grants before running them. They do not create a service-account key.

```bash
gcloud config set project chiefvoice-service
gcloud iam workload-identity-pools create github-actions \
  --location=global \
  --display-name="GitHub Actions"

gcloud iam workload-identity-pools providers create-oidc chiefvoice-dev \
  --location=global \
  --workload-identity-pool=github-actions \
  --issuer-uri="https://token.actions.githubusercontent.com/" \
  --attribute-mapping="google.subject=assertion.sub,attribute.repository=assertion.repository,attribute.ref=assertion.ref,attribute.environment=assertion.environment" \
  --attribute-condition="assertion.repository_owner=='chiefxai' && assertion.repository=='chiefxai/Chief_Voice' && assertion.environment=='dev' && assertion.ref=='refs/heads/main'"

gcloud iam service-accounts create chiefvoice-github-deploy \
  --display-name="ChiefVoice dev GitHub deployer"

DEPLOYER="chiefvoice-github-deploy@chiefvoice-service.iam.gserviceaccount.com"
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
  roles/cloudbuild.builds.editor; do
  gcloud projects add-iam-policy-binding chiefvoice-service \
    --member="serviceAccount:$DEPLOYER" \
    --role="$ROLE"
done

gcloud storage buckets add-iam-policy-binding \
  gs://chiefvoice-tfstate-577933119654-8db79b617764 \
  --member="serviceAccount:$DEPLOYER" \
  --role="roles/storage.objectAdmin"
```

This deploy identity has broad infrastructure permissions inside the **dev project** because Terraform creates and updates IAM, compute, networking, Cloud Run, Cloud Tasks, Secret Manager, API Gateway, storage, and Cloud Build resources. Do not reuse it for prod. Use a separate provider, service account, and state bucket for prod when you prepare that environment.

Add these non-secret values to **Settings → Environments → dev → Environment variables**:

| Variable | Value/source |
| --- | --- |
| `GCP_PROJECT_ID` | `chiefvoice-service` |
| `GCP_WORKLOAD_IDENTITY_PROVIDER` | Full provider resource name: `projects/577933119654/locations/global/workloadIdentityPools/POOL_ID/providers/PROVIDER_ID` |
| `GCP_DEPLOY_SERVICE_ACCOUNT` | Deployer service-account email created for this workflow |
| `TF_STATE_BUCKET` | `chiefvoice-tfstate-577933119654-8db79b617764` (existing private dev candidate; confirm it is the intended dev state bucket before first apply) |
| `RECORDING_GCS_BUCKET` | A new globally unique bucket name. Do not reuse the existing `chiefvoice-service` bucket because it already contains data. |
| `RUNTIME_URL` | The working `wss://` endpoint for the separately hosted speech runtime. |
| `SUPER_ADMIN_EMAILS` | Comma-separated sign-in email addresses to receive platform-admin access. |

The workflow generates an ignored `infra/environments/dev.tfvars` on the runner from these values, initializes the existing state bucket with prefix `chiefvoice/dev`, builds the backend image, and applies the API and media services. No runtime URL or super-admin email is discoverable from GCP; supply the actual values before starting the workflow.

The dev Cloud Storage project and region were inspected as `chiefvoice-service` and `asia-south1`, with project number `577933119654`. Do not put Vobiz credentials, database/Redis passwords, recording HMAC keys, or service-account keys in GitHub variables; customer provider credentials belong in the app and generated infrastructure credentials belong in Secret Manager/state.

## 1. Prepare Google Cloud

Create two projects, for example `chiefvoice-dev` and `chiefvoice-prod`. Project IDs must be unique in Google Cloud. Enable billing on both. The deploying Google identity needs permission to enable APIs and create Artifact Registry, VPC networking, service accounts/IAM bindings, Cloud Run, Cloud Tasks, API Gateway, a Compute Engine VM, Secret Manager, load-balancer resources, and Cloud Storage. A project Owner can perform the initial setup; an organization administrator may need to allow the required services and IAM grants.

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

Edit each file. Replace the project ID, recording bucket name, and runtime URL. Put the account email that should have platform-admin access in `super_admin_emails`. Keep the provided frontend/API/media domains and cookie domains unless you are intentionally changing the DNS plan. Use different project IDs, recording bucket names, and state buckets for dev and prod.

The real `.tfvars` files are ignored by Git. Do not add `terraform.tfvars`, `.env` files, credential JSON files, Vobiz tokens, or database passwords to the repository.

## 3. Deploy dev first

Make sure the dev project is selected and run:

```sh
gcloud config set project YOUR_DEV_PROJECT_ID
export TF_STATE_BUCKET_DEV=YOUR_DEV_TERRAFORM_STATE_BUCKET
./infra/deploy.sh dev
```

The script initializes remote Terraform state, enables the required Google APIs, creates the image repository, builds the backend image, and applies the API Cloud Run service, media Cloud Run service, Cloud Tasks queue, private Postgres/Redis VM, Secret Manager entries, private recording bucket, API Gateway/load balancer, and media hostname mapping. Review the Terraform plan shown by each apply before approving it.

After deployment, read the environment outputs:

```sh
terraform -chdir=infra output
```

Create the DNS records in the DNS provider for `elvoryx.in`:

- `api.dev.voice.elvoryx.in`: A record to `api_gateway_load_balancer_ip`.
- `media.dev.voice.elvoryx.in`: add the record(s) returned by `media_domain_mapping_records`.
- `dev.voice.elvoryx.in`: add the domain to the dev Vercel project and use the DNS target Vercel displays.

Wait for DNS and TLS to become ready before testing the frontend. The media hostname maps directly to Cloud Run because API Gateway does not proxy WebSocket upgrades.

## 4. Configure Vercel dev

In Vercel, import `chiefxai/Chief_Voice` as a new project for dev. Set **Root Directory** to `frontend`; use the repository's Vite build configuration and output `dist`. Add `dev.voice.elvoryx.in` as the project domain. Under **Project Settings → Environment Variables**, add these values for the deployment environment used by this project:

```text
VITE_DEPLOY_ENV=dev
VITE_API_BASE_URL=https://api.dev.voice.elvoryx.in
VITE_WEBSOCKET_BASE_URL=https://media.dev.voice.elvoryx.in
```

Save and redeploy. Vite embeds these public endpoint values in the browser bundle, so never put a private key, provider token, database URL, or operator token in a `VITE_*` variable. If a value changes, redeploy the project for the new value to reach the frontend.

## 5. Verify dev before prod

Open `https://dev.voice.elvoryx.in`, register/sign in using the email listed in `super_admin_emails`, and confirm the app can reach the API. Then connect the Vobiz account from the Phone numbers page using its Auth ID and Auth Token. Check that the purchased numbers appear and verify inbound/outbound routing only on a test number. Confirm browser WebSocket sessions and recording access before using real callers.

The speech runtime is a separate dependency: Terraform does not deploy it. The `runtime_url` must point to a working, reachable runtime. The pilot runtime instructions in `LIVE_VOBIZ_PILOT.md` are for a local pilot and are not a production hosting plan. The current deployment does not configure a runtime bearer token, so use a compatible endpoint that does not require an unconfigured auth header.

## 6. Prepare prod

After dev works, create a prod Vercel project from the same repository with **Root Directory** `frontend`, and assign `voice.elvoryx.in`. Set these production project variables:

```text
VITE_DEPLOY_ENV=prod
VITE_API_BASE_URL=https://api.voice.elvoryx.in
VITE_WEBSOCKET_BASE_URL=https://media.voice.elvoryx.in
```

Deploy the backend to the separate prod GCP project and state bucket:

```sh
gcloud config set project YOUR_PROD_PROJECT_ID
export TF_STATE_BUCKET_PROD=YOUR_PROD_TERRAFORM_STATE_BUCKET
./infra/deploy.sh prod
terraform -chdir=infra output
```

Add the prod API A record and media mapping records from the outputs, then deploy the Vercel project. Keep the prod project private while validating the route and call flow.

## Credential placement and current limitations

- **Google credentials:** stay in local `gcloud`/ADC credential storage. Do not commit or upload them. Cloud Run uses attached service identities and Secret Manager.
- **Vobiz Auth ID and Auth Token:** enter them in the app's provider connection form. Do not put per-customer credentials in deployment files.
- **Database/Redis and app signing keys:** Terraform generates these and injects them from Secret Manager. Do not manually copy them into Vercel.
- **Super-admin email:** set it in the environment `.tfvars`; create/sign in with that same email in the app.
- **AI runtime:** the compatible WebSocket endpoint is supplied as `runtime_url`; hosting and any authentication for that runtime are external to this Terraform stack.
- **Post-call model provider credentials:** the current Terraform stack does not provision/configure model-provider tokens. Add those only through a future server-side Secret Manager integration; never expose them through frontend variables.
- **Production identity:** this deployment currently uses the built-in local email/password auth provider. It does not yet integrate Keycloak or Cognito, verified invitations, or account recovery. Do not onboard customer accounts to prod until that identity and onboarding policy is completed.

## Stop and inspect

The apply creates billable Cloud Run, load-balancer, VM, disk, Cloud Tasks, and storage resources in each project. Deploy dev first and inspect the plan. The VM is the requested 2 vCPU / 4 GB / 50 GB shape and hosts both Postgres and Redis; it is not a highly available database tier. Set up and verify encrypted off-VM backups before storing customer call data.
