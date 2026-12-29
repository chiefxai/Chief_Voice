#!/usr/bin/env bash
set -euo pipefail

ROOT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
TF_DIR="$ROOT_DIR/infra"
ENVIRONMENT="${1:-}"
TTS_SOURCE_DIR="${TTS_SOURCE_DIR:-$ROOT_DIR/tts-source}"

if [[ "$ENVIRONMENT" != "dev" && "$ENVIRONMENT" != "prod" ]]; then
  echo "Usage: ./infra/deploy.sh dev|prod" >&2
  exit 2
fi

if [[ ! -f "$TTS_SOURCE_DIR/Dockerfile" || ! -f "$TTS_SOURCE_DIR/server.py" ]]; then
  echo "Set TTS_SOURCE_DIR to a checkout of chiefxai/chief-voice-tts-modal-backend." >&2
  exit 1
fi

TFVARS="$TF_DIR/environments/$ENVIRONMENT.tfvars"
if [[ ! -f "$TFVARS" ]]; then
  echo "Create $TFVARS from $TF_DIR/environments/$ENVIRONMENT.tfvars.example first." >&2
  exit 1
fi

STATE_BUCKET_VAR="TF_STATE_BUCKET_${ENVIRONMENT^^}"
STATE_BUCKET="${!STATE_BUCKET_VAR:-}"
if [[ -z "$STATE_BUCKET" ]]; then
  echo "Set $STATE_BUCKET_VAR to the pre-created, environment-specific GCS Terraform state bucket." >&2
  exit 1
fi

for tool in terraform gcloud; do
  if ! command -v "$tool" >/dev/null 2>&1; then
    echo "Required command not found: $tool" >&2
    exit 1
  fi
done

PROJECT_ID="$(sed -n 's/^[[:space:]]*project_id[[:space:]]*=[[:space:]]*"\([^"]*\)".*/\1/p' "$TFVARS" | head -n 1)"
if [[ -z "$PROJECT_ID" || "$PROJECT_ID" == replace-with-* ]]; then
  echo "Set a real project_id in $TFVARS." >&2
  exit 1
fi
CONFIGURED_ENV="$(sed -n 's/^[[:space:]]*environment[[:space:]]*=[[:space:]]*"\([^"]*\)".*/\1/p' "$TFVARS" | head -n 1)"
if [[ "$CONFIGURED_ENV" != "$ENVIRONMENT" ]]; then
  echo "Set environment = \"$ENVIRONMENT\" in $TFVARS." >&2
  exit 1
fi
OTHER_ENV="prod"
[[ "$ENVIRONMENT" == "prod" ]] && OTHER_ENV="dev"
OTHER_TFVARS="$TF_DIR/environments/$OTHER_ENV.tfvars"
if [[ -f "$OTHER_TFVARS" ]]; then
  OTHER_PROJECT_ID="$(sed -n 's/^[[:space:]]*project_id[[:space:]]*=[[:space:]]*"\([^"]*\)".*/\1/p' "$OTHER_TFVARS" | head -n 1)"
  if [[ -n "$OTHER_PROJECT_ID" && "$OTHER_PROJECT_ID" == "$PROJECT_ID" ]]; then
    echo "Use different GCP projects for dev and prod. Both currently target $PROJECT_ID." >&2
    exit 1
  fi
fi
OTHER_BUCKET_VAR="TF_STATE_BUCKET_${OTHER_ENV^^}"
OTHER_BUCKET="${!OTHER_BUCKET_VAR:-}"
if [[ -n "$OTHER_BUCKET" && "$OTHER_BUCKET" == "$STATE_BUCKET" ]]; then
  echo "Use different Terraform state buckets for dev and prod." >&2
  exit 1
fi
REGION="$(sed -n 's/^[[:space:]]*region[[:space:]]*=[[:space:]]*"\([^"]*\)".*/\1/p' "$TFVARS" | head -n 1)"
REGION="${REGION:-asia-south1}"
TERRAFORM_DEPLOYER_EMAIL="$(sed -n 's/^[[:space:]]*terraform_deployer_email[[:space:]]*=[[:space:]]*"\([^"]*\)".*/\1/p' "$TFVARS" | head -n 1)"
PROJECT_NUMBER="$(gcloud projects describe "$PROJECT_ID" --format='value(projectNumber)')"
if [[ -z "$PROJECT_NUMBER" ]]; then
  echo "Could not determine the project number for $PROJECT_ID." >&2
  exit 1
fi
BUILD_SOURCE_BUCKET="${PROJECT_ID}-build-source-${PROJECT_NUMBER}"
REPOSITORY="$(sed -n 's/^[[:space:]]*artifact_repository[[:space:]]*=[[:space:]]*"\([^"]*\)".*/\1/p' "$TFVARS" | head -n 1)"
REPOSITORY="${REPOSITORY:-chiefvoice-$ENVIRONMENT}"

terraform_apply() {
  if [[ "${TF_AUTO_APPROVE:-false}" == "true" ]]; then
    terraform -chdir="$TF_DIR" apply -auto-approve "$@"
  else
    terraform -chdir="$TF_DIR" apply "$@"
  fi
}

# API Gateway accepts configuration changes asynchronously. A successful API
# config creation can leave the gateway in UPDATING for several minutes; an
# immediate Terraform update then fails with HTTP 409. Retry only that
# transient conflict, and fail immediately for every other Terraform error.
terraform_apply_gateway_retry() {
  local attempt=1 max_attempts=20 delay_seconds=30 log_file status
  log_file="$(mktemp)"
  while (( attempt <= max_attempts )); do
    if [[ "${TF_AUTO_APPROVE:-false}" == "true" ]]; then
      if terraform -chdir="$TF_DIR" apply -auto-approve "$@" 2>&1 | tee "$log_file"; then
        rm -f "$log_file"
        return 0
      else
        status=$?
      fi
    else
      if terraform -chdir="$TF_DIR" apply "$@" 2>&1 | tee "$log_file"; then
        rm -f "$log_file"
        return 0
      else
        status=$?
      fi
    fi

    if ! grep -Eq 'Cannot update Gateway .*state UPDATING|Error 409:.*state UPDATING' "$log_file"; then
      rm -f "$log_file"
      return "$status"
    fi
    if (( attempt == max_attempts )); then
      echo "API Gateway remained UPDATING after $max_attempts retries; Terraform apply did not complete." >&2
      rm -f "$log_file"
      return "$status"
    fi
    echo "API Gateway is still UPDATING; retrying Terraform apply in ${delay_seconds}s ($attempt/$max_attempts)."
    sleep "$delay_seconds"
    ((attempt += 1))
  done
}

# Separate environment-specific state buckets and prefixes keep applies from
# discovering or mutating the other environment's resources.
terraform -chdir="$TF_DIR" init -reconfigure \
  -backend-config="bucket=$STATE_BUCKET" \
  -backend-config="prefix=chiefvoice/$ENVIRONMENT"

persist_available_origins() {
  local api_gateway_url api_service_url media_url programmatic_url
  api_gateway_url="$(terraform -chdir="$TF_DIR" output -raw api_gateway_url 2>/dev/null || true)"
  api_service_url="$(terraform -chdir="$TF_DIR" output -raw api_service_url 2>/dev/null || true)"
  media_url="$(terraform -chdir="$TF_DIR" output -raw media_service_url 2>/dev/null || true)"
  programmatic_url="$(terraform -chdir="$TF_DIR" output -raw programmatic_service_url 2>/dev/null || true)"
  [[ "$api_gateway_url" == https://*.gateway.dev ]] || api_gateway_url=""
  [[ "$api_service_url" == https://*.run.app ]] || api_service_url=""
  [[ "$media_url" == https://*.run.app ]] || media_url=""
  [[ "$programmatic_url" == https://*.run.app ]] || programmatic_url=""
  API_GATEWAY_URL="$api_gateway_url" \
    API_SERVICE_URL="$api_service_url" \
    MEDIA_ORIGIN="$media_url" \
    PROGRAMMATIC_SERVICE_URL="$programmatic_url" \
    python3 - "$TFVARS" <<'PY'
import json
import os
import re
import sys
from pathlib import Path

path = Path(sys.argv[1])
values = {
    "public_api_origin": os.environ.get("API_GATEWAY_URL", "").rstrip("/"),
    "cloud_tasks_api_url": os.environ.get("API_SERVICE_URL", "").rstrip("/"),
    "media_origin": os.environ.get("MEDIA_ORIGIN", "").rstrip("/"),
    "programmatic_service_url": os.environ.get("PROGRAMMATIC_SERVICE_URL", "").rstrip("/"),
}
values = {key: value for key, value in values.items() if value}
if not values:
    raise SystemExit(0)
existing = path.read_text(encoding="utf-8") if path.exists() else ""
for key in values:
    existing = re.sub(rf"(?m)^\s*{re.escape(key)}\s*=.*(?:\n|$)", "", existing)
existing = existing.rstrip() + "\n\n" + "\n".join(
    f"{key} = {json.dumps(value)}" for key, value in values.items()
) + "\n"
path.write_text(existing, encoding="utf-8")
PY
}

# On an established stack, reuse provider-generated service URLs from state
# before updating Cloud Run. A new stack gets these URLs after the first
# targeted service apply below.
persist_available_origins

# Bootstrap APIs and the environment-specific image repository before building.
BOOTSTRAP_TARGETS=(
  -target=google_project_service.required \
  -target=google_artifact_registry_repository.backend \
  -target=google_storage_bucket.cloud_build_source \
  -target=google_storage_bucket_iam_member.cloud_build_source_reader \
  -target=google_project_iam_member.cloud_build_log_writer \
  -target=google_project_iam_member.cloud_build_image_writer \
  -target=google_project_iam_member.cloud_build_builder
)
if [[ -n "$TERRAFORM_DEPLOYER_EMAIL" ]]; then
  BOOTSTRAP_TARGETS+=(
    -target=google_project_iam_member.terraform_deployer_secret_admin
    -target=google_project_iam_member.terraform_deployer_artifactregistry_admin
    -target=google_project_iam_member.terraform_deployer_cloud_run_admin
  )
fi
terraform_apply -var-file="$TFVARS" "${BOOTSTRAP_TARGETS[@]}"

IMAGE="$REGION-docker.pkg.dev/$PROJECT_ID/$REPOSITORY/voice-platform:$ENVIRONMENT-$(date -u +%Y%m%d%H%M%S)"
gcloud builds submit "$ROOT_DIR/backend" \
  --project "$PROJECT_ID" \
  --region "$REGION" \
  --gcs-source-staging-dir="gs://$BUILD_SOURCE_BUCKET/source" \
  --tag "$IMAGE"

TTS_IMAGE="$REGION-docker.pkg.dev/$PROJECT_ID/$REPOSITORY/chiefvoice-indic-tts:$ENVIRONMENT-$(date -u +%Y%m%d%H%M%S)"
gcloud builds submit "$TTS_SOURCE_DIR" \
  --project "$PROJECT_ID" \
  --region "$REGION" \
  --gcs-source-staging-dir="gs://$BUILD_SOURCE_BUCKET/tts-source" \
  --tag "$TTS_IMAGE"

STT_IMAGE="$REGION-docker.pkg.dev/$PROJECT_ID/$REPOSITORY/sherpa-indic-stt:$ENVIRONMENT-$(date -u +%Y%m%d%H%M%S)"
gcloud builds submit "$ROOT_DIR/speech/sherpa" \
  --project "$PROJECT_ID" \
  --region "$REGION" \
  --gcs-source-staging-dir="gs://$BUILD_SOURCE_BUCKET/sherpa-source" \
  --tag "$STT_IMAGE"

# A failed Cloud Run create leaves an existing service marked tainted in the
# GCS-backed Terraform state. Read only the taint metadata, then clear those
# recovery markers so Terraform updates the services in place. This preserves
# deletion protection and avoids exposing state values in the workflow log.
TAINTED_SERVICES="$(terraform -chdir="$TF_DIR" state pull | python3 -c '
import json
import sys

state = json.load(sys.stdin)
for resource in state.get("resources", []):
    if resource.get("mode") != "managed" or resource.get("type") != "google_cloud_run_v2_service" or resource.get("name") not in {"services", "speech"}:
        continue
    for instance in resource.get("instances", []):
        if instance.get("status") != "tainted":
            continue
        key = instance.get("index_key")
        if isinstance(key, str) and resource.get("name") == "services" and key in {"api", "media", "programmatic"}:
            print(f"google_cloud_run_v2_service.services[{json.dumps(key)}]")
        elif isinstance(key, str) and resource.get("name") == "speech" and key in {"tts", "stt"}:
            print(f"google_cloud_run_v2_service.speech[{json.dumps(key)}]")
')"
if [[ -n "$TAINTED_SERVICES" ]]; then
  while IFS= read -r service_address; do
    [[ -n "$service_address" ]] || continue
    echo "Clearing failed-create recovery marker for $service_address."
    terraform -chdir="$TF_DIR" untaint "$service_address"
  done <<< "$TAINTED_SERVICES"
fi

# Apply the services first so their provider-generated URLs are persisted in
# state before the API Gateway is configured.
terraform_apply -var-file="$TFVARS" -var="backend_image=$IMAGE" \
  -var="speech_tts_image=$TTS_IMAGE" -var="speech_stt_image=$STT_IMAGE" \
  -target=google_cloud_run_v2_service.speech \
  '-target=google_cloud_run_v2_service.services["api"]' \
  '-target=google_cloud_run_v2_service.services["media"]'

# Create the replacement function and point API Gateway at it before removing
# the protected legacy programmatic Cloud Run service.
terraform_apply -var-file="$TFVARS" -var="backend_image=$IMAGE" \
  -var="speech_tts_image=$TTS_IMAGE" -var="speech_stt_image=$STT_IMAGE" \
  -target=google_cloudfunctions2_function.programmatic \
  -target=google_cloud_run_v2_service_iam_member.programmatic_function_public_invoker \
  -target=google_cloud_run_v2_service_iam_member.programmatic_function_task_invoker

persist_available_origins
terraform_apply -var-file="$TFVARS" -var="backend_image=$IMAGE" \
  -var="speech_tts_image=$TTS_IMAGE" -var="speech_stt_image=$STT_IMAGE" \
  -target=google_cloudfunctions2_function.programmatic

LEGACY_PROGRAMMATIC_ADDRESS='google_cloud_run_v2_service.services["programmatic"]'
LEGACY_PROGRAMMATIC_NAME="$(sed -n 's/^[[:space:]]*programmatic_service_name[[:space:]]*=[[:space:]]*\"\([^\"]*\)\".*/\1/p' "$TFVARS" | head -n 1)"
LEGACY_PROGRAMMATIC_NAME="${LEGACY_PROGRAMMATIC_NAME:-chiefvoice-$ENVIRONMENT-programmatic}"
if terraform -chdir="$TF_DIR" state list | grep -Fx "$LEGACY_PROGRAMMATIC_ADDRESS" >/dev/null; then
  LEGACY_PROGRAMMATIC_NAME="$(terraform -chdir="$TF_DIR" state show -no-color "$LEGACY_PROGRAMMATIC_ADDRESS" \
    | sed -n 's/^[[:space:]]*name[[:space:]]*=[[:space:]]*\"\([^\"]*\)\".*/\1/p' | head -n 1)"
  terraform -chdir="$TF_DIR" state rm "$LEGACY_PROGRAMMATIC_ADDRESS"
  if terraform -chdir="$TF_DIR" state list | grep -Fx "$LEGACY_PROGRAMMATIC_ADDRESS" >/dev/null; then
    echo "Legacy programmatic service is still present in Terraform state after removal." >&2
    exit 1
  fi
fi

terraform_apply_gateway_retry -var-file="$TFVARS" -var="backend_image=$IMAGE" \
  -var="speech_tts_image=$TTS_IMAGE" -var="speech_stt_image=$STT_IMAGE" \
  -target=google_api_gateway_api_config.backend \
  -target=google_api_gateway_gateway.backend

if [[ -n "$LEGACY_PROGRAMMATIC_NAME" ]] && gcloud run services describe "$LEGACY_PROGRAMMATIC_NAME" \
  --project "$PROJECT_ID" --region "$REGION" --format='value(name)' >/dev/null 2>&1; then
  gcloud run services delete "$LEGACY_PROGRAMMATIC_NAME" --project "$PROJECT_ID" --region "$REGION" --quiet
fi

terraform_apply_gateway_retry -var-file="$TFVARS" -var="backend_image=$IMAGE" \
  -var="speech_tts_image=$TTS_IMAGE" -var="speech_stt_image=$STT_IMAGE"

API_GATEWAY_URL="$(terraform -chdir="$TF_DIR" output -raw api_gateway_url)"
MEDIA_URL="$(terraform -chdir="$TF_DIR" output -raw media_service_url)"
if [[ "$API_GATEWAY_URL" != https://*.gateway.dev || "$MEDIA_URL" != https://*.run.app ]]; then
  echo "Terraform returned an unexpected API Gateway or media URL." >&2
  exit 1
fi

persist_available_origins

# Reconcile the generated origins into both Cloud Run roles after API Gateway
# exists.
terraform_apply_gateway_retry -var-file="$TFVARS" -var="backend_image=$IMAGE" \
  -var="speech_tts_image=$TTS_IMAGE" -var="speech_stt_image=$STT_IMAGE"

echo "API Gateway and media service deployed to $ENVIRONMENT."
echo "Set these values in the matching Vercel project and redeploy:"
echo "API_GATEWAY_URL=$API_GATEWAY_URL"
echo "VITE_API_BASE_URL=/api"
echo "VITE_WEBSOCKET_BASE_URL=$MEDIA_URL"
