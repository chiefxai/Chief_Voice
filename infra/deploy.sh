#!/usr/bin/env bash
set -euo pipefail

ROOT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
TF_DIR="$ROOT_DIR/infra"
ENVIRONMENT="${1:-}"

if [[ "$ENVIRONMENT" != "dev" && "$ENVIRONMENT" != "prod" ]]; then
  echo "Usage: ./infra/deploy.sh dev|prod" >&2
  exit 2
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

# Separate environment-specific state buckets and prefixes keep applies from
# discovering or mutating the other environment's resources.
terraform -chdir="$TF_DIR" init -reconfigure \
  -backend-config="bucket=$STATE_BUCKET" \
  -backend-config="prefix=chiefvoice/$ENVIRONMENT"

# Bootstrap APIs and the environment-specific image repository before building.
BOOTSTRAP_TARGETS=(
  -target=google_project_service.required \
  -target=google_artifact_registry_repository.backend \
  -target=google_storage_bucket.cloud_build_source \
  -target=google_storage_bucket_iam_member.cloud_build_source_reader \
  -target=google_project_iam_member.cloud_build_log_writer \
  -target=google_project_iam_member.cloud_build_image_writer
)
if [[ -n "$TERRAFORM_DEPLOYER_EMAIL" ]]; then
  BOOTSTRAP_TARGETS+=(
    -target=google_project_iam_member.terraform_deployer_secret_admin
    -target=google_project_iam_member.terraform_deployer_artifactregistry_admin
  )
fi
terraform_apply -var-file="$TFVARS" "${BOOTSTRAP_TARGETS[@]}"

IMAGE="$REGION-docker.pkg.dev/$PROJECT_ID/$REPOSITORY/voice-platform:$ENVIRONMENT-$(date -u +%Y%m%d%H%M%S)"
gcloud builds submit "$ROOT_DIR/backend" \
  --project "$PROJECT_ID" \
  --region "$REGION" \
  --gcs-source-staging-dir="gs://$BUILD_SOURCE_BUCKET/source" \
  --tag "$IMAGE"

# A failed Cloud Run create leaves an existing service marked tainted in the
# GCS-backed Terraform state. Clear only that recovery marker before applying
# the new image; otherwise Terraform tries to destroy a deletion-protected
# service instead of updating it in place.
for service_key in api media; do
  service_address="google_cloud_run_v2_service.services[\"$service_key\"]"
  if terraform -chdir="$TF_DIR" state list | grep -Fqx "$service_address"; then
    set +e
    untaint_output="$(terraform -chdir="$TF_DIR" untaint "$service_address" 2>&1)"
    untaint_status=$?
    set -e
    if (( untaint_status == 0 )); then
      printf '%s\n' "$untaint_output"
    elif [[ "$untaint_output" == *"not tainted"* ]]; then
      echo "$service_address is not tainted; continuing."
    else
      printf '%s\n' "$untaint_output" >&2
      exit "$untaint_status"
    fi
  fi
done

terraform_apply -var-file="$TFVARS" -var="backend_image=$IMAGE"

echo "API and media services deployed to $ENVIRONMENT. Configure the DNS records from the Terraform outputs before assigning the frontend environment variables."
