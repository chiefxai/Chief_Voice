locals {
  name_prefix                 = "chiefvoice-${var.environment}"
  artifact_repository         = var.artifact_repository != "" ? var.artifact_repository : local.name_prefix
  service_name                = var.service_name != "" ? var.service_name : "${local.name_prefix}-api"
  programmatic_function_name  = var.programmatic_service_name != "" ? var.programmatic_service_name : "${local.name_prefix}-programmatic-function"
  media_service_name          = var.media_service_name != "" ? var.media_service_name : "${local.name_prefix}-media"
  backend_image               = var.backend_image != "" ? var.backend_image : "${var.region}-docker.pkg.dev/${var.project_id}/${local.artifact_repository}/voice-platform:latest"
  speech_tts_image            = var.speech_tts_image != "" ? var.speech_tts_image : "${var.region}-docker.pkg.dev/${var.project_id}/${local.artifact_repository}/chiefvoice-indic-tts:latest"
  speech_stt_image            = var.speech_stt_image != "" ? var.speech_stt_image : "${var.region}-docker.pkg.dev/${var.project_id}/${local.artifact_repository}/sherpa-indic-stt:latest"
  speech_services             = {
    tts = "${local.name_prefix}-indic-tts"
    stt = "${local.name_prefix}-sherpa-stt"
  }
  cloud_build_service_account = "${data.google_project.current.number}-compute@developer.gserviceaccount.com"
  cloud_build_source_bucket   = "${var.project_id}-build-source-${data.google_project.current.number}"
  cloud_tasks_api_origin      = var.cloud_tasks_api_url != "" ? trimsuffix(var.cloud_tasks_api_url, "/") : "https://api-service-not-ready.invalid"
  public_api_origin           = var.public_api_origin != "" ? trimsuffix(var.public_api_origin, "/") : "https://api-gateway-not-ready.invalid"
  media_origin                = var.media_origin != "" ? trimsuffix(var.media_origin, "/") : "https://media-service-not-ready.invalid"
  # Terraform can use only non-sensitive values to decide resource shape. This
  # exposes whether the optional token exists, never the token value itself.
  vobiz_auth_token_configured = nonsensitive(var.vobiz_auth_token != "")
  database_url                = "postgresql://voice_app:${random_password.database.result}@${google_compute_address.database.address}:5432/voice_platform"
  redis_url                   = "redis://:${random_password.redis.result}@${google_compute_address.database.address}:6379/0"
  recording_bucket            = var.create_recording_gcs_bucket ? google_storage_bucket.recordings[0].name : var.recording_gcs_bucket
  required_apis               = toset([
    "artifactregistry.googleapis.com",
    "apigateway.googleapis.com",
    "cloudbuild.googleapis.com",
    "cloudfunctions.googleapis.com",
    "cloudtasks.googleapis.com",
    "compute.googleapis.com",
    "aiplatform.googleapis.com",
    "speech.googleapis.com",
    "texttospeech.googleapis.com",
    "run.googleapis.com",
    "secretmanager.googleapis.com",
    "servicemanagement.googleapis.com",
    "servicecontrol.googleapis.com",
    "storage.googleapis.com",
    "vpcaccess.googleapis.com",
  ])
  services                    = {
    api   = local.service_name
    media = local.media_service_name
  }
  cloud_run_concurrency_by_service = {
    api = var.cloud_run_api_concurrency != null ? var.cloud_run_api_concurrency : (
      var.environment == "prod" ? 50 : var.cloud_run_concurrency
    )
    media = var.cloud_run_media_concurrency != null ? var.cloud_run_media_concurrency : (
      var.environment == "prod" ? 40 : var.cloud_run_concurrency
    )
  }
  cloud_run_cpu_by_service = {
    api   = var.environment == "prod" ? "1" : "2"
    media = "2"
  }
  cloud_run_min_instances_by_service = {
    api   = var.cloud_run_api_min_instances != null ? var.cloud_run_api_min_instances : 0
    media = var.cloud_run_media_min_instances != null ? var.cloud_run_media_min_instances : 0
  }
  programmatic_function_environment = merge({
    VOICE_PUBLIC_ORIGIN                   = local.public_api_origin
    VOICE_MEDIA_ORIGIN                    = local.media_origin
    VOICE_SERVICE_ROLE                    = "programmatic"
    VOICE_CLOUD_TASKS_ENABLED             = "true"
    VOICE_CLOUD_TASKS_PROJECT              = var.project_id
    VOICE_CLOUD_TASKS_LOCATION             = var.region
    VOICE_CLOUD_TASKS_QUEUE                = google_cloud_tasks_queue.postcall.name
    VOICE_CLOUD_TASKS_TARGET_URL           = local.cloud_tasks_api_origin
    VOICE_CLOUD_TASKS_AUDIENCE             = local.cloud_tasks_api_origin
    VOICE_CLOUD_TASKS_INVOKER_EMAIL        = google_service_account.task_invoker.email
    VOICE_OUTBOUND_TASKS_ENABLED           = "true"
    VOICE_OUTBOUND_TASKS_PROJECT           = var.project_id
    VOICE_OUTBOUND_TASKS_LOCATION          = var.region
    VOICE_OUTBOUND_TASKS_QUEUE             = google_cloud_tasks_queue.programmatic_outbound.name
    VOICE_OUTBOUND_TASKS_TARGET_URL        = var.programmatic_service_url != "" ? trimsuffix(var.programmatic_service_url, "/") : "https://programmatic-service-not-ready.invalid"
    VOICE_OUTBOUND_TASKS_AUDIENCE          = var.programmatic_service_url != "" ? trimsuffix(var.programmatic_service_url, "/") : "https://programmatic-service-not-ready.invalid"
    VOICE_OUTBOUND_TASKS_INVOKER_EMAIL     = google_service_account.task_invoker.email
    VOICE_OUTBOUND_CALLBACK_ORIGIN         = "${local.public_api_origin}/programmatic-callbacks"
    VOICE_CORS_ORIGINS                     = var.frontend_origin
    VOICE_AUTH_COOKIE_DOMAIN               = var.auth_cookie_domain
    VOICE_RECORDING_GCS_BUCKET             = local.recording_bucket
    VOICE_RECORDING_GCS_PREFIX             = "voice-recordings"
    VOICE_CAPACITY_NAMESPACE               = local.name_prefix
    VOICE_RECORDING_MODE                   = "platform"
    VOICE_AUTH_PROVIDER                    = "local"
    VOICE_AUTH_COOKIE_SECURE               = "true"
    VOICE_RUNTIME_PROVIDER                 = var.runtime_provider
    VOICE_SPEECH_STT_URL                   = google_cloud_run_v2_service.speech["stt"].uri
    VOICE_SPEECH_TTS_URL                   = google_cloud_run_v2_service.speech["tts"].uri
    VOICE_RUNTIME_MAX_CALLS                = tostring(var.runtime_max_calls)
    VOICE_MAX_CALLS                        = tostring(var.max_calls)
    VOICE_SUPER_ADMIN_EMAILS               = join(",", var.super_admin_emails)
    VOICE_OTEL_ENABLED                     = "true"
    OTEL_SERVICE_NAME                      = "${local.name_prefix}-programmatic-function"
  }, var.runtime_url != "" ? { VOICE_RUNTIME_URL = var.runtime_url } : {},
     var.runtime_audience != "" ? { VOICE_RUNTIME_AUDIENCE = var.runtime_audience } : {})
  speech_concurrency_by_service = {
    tts = var.environment == "prod" ? 2 : 1
    stt = var.environment == "prod" ? 3 : 1
  }
  speech_max_instances = var.environment == "prod" ? 10 : 1
  speech_min_instances = var.cloud_run_speech_min_instances != null ? var.cloud_run_speech_min_instances : 0
  speech_stt_memory    = var.environment == "prod" ? "3584Mi" : "2Gi"
}

data "archive_file" "programmatic_function_source" {
  type        = "zip"
  source_dir  = "${path.module}/../backend"
  output_path = "${path.root}/.terraform/programmatic-function.zip"
  excludes    = [".venv/**", "tests/**", "**/__pycache__/**", "**/*.pyc"]
}

resource "google_storage_bucket_object" "programmatic_function_source" {
  name       = "functions/programmatic-${data.archive_file.programmatic_function_source.output_md5}.zip"
  bucket     = google_storage_bucket.cloud_build_source.name
  source     = data.archive_file.programmatic_function_source.output_path
}

# Preserve an existing AWS recording bucket during the storage migration. These
# blocks remove the old provider resources from Terraform state without asking
# AWS to delete the bucket or its configuration.
removed {
  from = aws_s3_bucket.recordings
  lifecycle {
    destroy = false
  }
}

removed {
  from = aws_s3_bucket_public_access_block.recordings
  lifecycle {
    destroy = false
  }
}

removed {
  from = aws_s3_bucket_server_side_encryption_configuration.recordings
  lifecycle {
    destroy = false
  }
}

removed {
  from = aws_s3_bucket_versioning.recordings
  lifecycle {
    destroy = false
  }
}

resource "google_project_service" "required" {
  for_each           = local.required_apis
  project            = var.project_id
  service            = each.value
  disable_on_destroy = false
}

resource "google_artifact_registry_repository" "backend" {
  project       = var.project_id
  location      = var.region
  repository_id = local.artifact_repository
  description   = "ChiefVoice Cloud Run backend images"
  format        = "DOCKER"

  depends_on = [google_project_service.required]
}

resource "google_storage_bucket" "cloud_build_source" {
  project                     = var.project_id
  name                        = local.cloud_build_source_bucket
  location                    = var.region
  uniform_bucket_level_access = true
  public_access_prevention    = "enforced"

  lifecycle_rule {
    action {
      type = "Delete"
    }
    condition {
      age = 7
    }
  }

  depends_on = [google_project_service.required]
}

resource "google_storage_bucket_iam_member" "cloud_build_source_reader" {
  bucket = google_storage_bucket.cloud_build_source.name
  role   = "roles/storage.objectViewer"
  member = "serviceAccount:${local.cloud_build_service_account}"
}

resource "google_project_iam_member" "cloud_build_log_writer" {
  project = var.project_id
  role    = "roles/logging.logWriter"
  member  = "serviceAccount:${local.cloud_build_service_account}"
}

resource "google_project_iam_member" "cloud_build_image_writer" {
  project = var.project_id
  role    = "roles/artifactregistry.writer"
  member  = "serviceAccount:${local.cloud_build_service_account}"
}

resource "google_project_iam_member" "cloud_build_builder" {
  project = var.project_id
  role    = "roles/cloudbuild.builds.builder"
  member  = "serviceAccount:${local.cloud_build_service_account}"

  depends_on = [google_project_service.required]
}

resource "google_project_iam_member" "terraform_deployer_secret_admin" {
  count   = var.terraform_deployer_email != "" ? 1 : 0
  project = var.project_id
  role    = "roles/secretmanager.admin"
  member  = "serviceAccount:${var.terraform_deployer_email}"
}

resource "google_project_iam_member" "terraform_deployer_artifactregistry_admin" {
  count   = var.terraform_deployer_email != "" ? 1 : 0
  project = var.project_id
  role    = "roles/artifactregistry.admin"
  member  = "serviceAccount:${var.terraform_deployer_email}"
}

resource "google_project_iam_member" "terraform_deployer_cloud_run_admin" {
  count   = var.terraform_deployer_email != "" ? 1 : 0
  project = var.project_id
  role    = "roles/run.admin"
  member  = "serviceAccount:${var.terraform_deployer_email}"
}

resource "random_password" "database" {
  length  = 40
  special = false
}

resource "random_password" "redis" {
  length  = 40
  special = false
}

resource "random_password" "media" {
  length  = 48
  special = false
}

resource "random_password" "operator" {
  length  = 48
  special = false
}

resource "random_password" "provider_credentials" {
  length  = 64
  special = false
}

resource "google_secret_manager_secret" "database_password" {
  project   = var.project_id
  secret_id = "${local.name_prefix}-database-password"
  replication {
    auto {}
  }
  depends_on = [google_project_service.required]
}

resource "google_secret_manager_secret_version" "database_password" {
  secret      = google_secret_manager_secret.database_password.id
  secret_data = random_password.database.result
}

resource "google_secret_manager_secret" "redis_password" {
  project   = var.project_id
  secret_id = "${local.name_prefix}-redis-password"
  replication {
    auto {}
  }
  depends_on = [google_project_service.required]
}

resource "google_secret_manager_secret_version" "redis_password" {
  secret      = google_secret_manager_secret.redis_password.id
  secret_data = random_password.redis.result
}

resource "google_secret_manager_secret" "database_url" {
  project   = var.project_id
  secret_id = "${local.name_prefix}-database-url"
  replication {
    auto {}
  }
  depends_on = [google_project_service.required]
}

resource "google_secret_manager_secret_version" "database_url" {
  secret      = google_secret_manager_secret.database_url.id
  secret_data = local.database_url
  depends_on  = [google_secret_manager_secret_version.database_password]
}

resource "google_secret_manager_secret" "redis_url" {
  project   = var.project_id
  secret_id = "${local.name_prefix}-redis-url"
  replication {
    auto {}
  }
  depends_on = [google_project_service.required]
}

resource "google_secret_manager_secret_version" "redis_url" {
  secret      = google_secret_manager_secret.redis_url.id
  secret_data = local.redis_url
  depends_on  = [google_secret_manager_secret_version.redis_password]
}

resource "google_secret_manager_secret" "media_secret" {
  project   = var.project_id
  secret_id = "${local.name_prefix}-media-secret"
  replication {
    auto {}
  }
  depends_on = [google_project_service.required]
}

resource "google_secret_manager_secret_version" "media_secret" {
  secret      = google_secret_manager_secret.media_secret.id
  secret_data = random_password.media.result
}

resource "google_secret_manager_secret" "operator_token" {
  project   = var.project_id
  secret_id = "${local.name_prefix}-operator-token"
  replication {
    auto {}
  }
  depends_on = [google_project_service.required]
}

resource "google_secret_manager_secret_version" "operator_token" {
  secret      = google_secret_manager_secret.operator_token.id
  secret_data = random_password.operator.result
}

resource "google_secret_manager_secret" "provider_credential_key" {
  project   = var.project_id
  secret_id = "${local.name_prefix}-provider-credential-key"
  replication {
    auto {}
  }
  depends_on = [google_project_service.required]
}

resource "google_secret_manager_secret_version" "provider_credential_key" {
  secret      = google_secret_manager_secret.provider_credential_key.id
  secret_data = random_password.provider_credentials.result
}

resource "google_storage_bucket" "recordings" {
  count                       = var.create_recording_gcs_bucket ? 1 : 0
  project                     = var.project_id
  name                        = var.recording_gcs_bucket
  location                    = var.recording_gcs_location
  uniform_bucket_level_access = true
  public_access_prevention    = "enforced"

  versioning {
    enabled = true
  }

  depends_on = [google_project_service.required]
}

resource "google_storage_bucket_iam_member" "recording_object_user" {
  bucket = local.recording_bucket
  role   = "roles/storage.objectUser"
  member = "serviceAccount:${google_service_account.api.email}"
  depends_on = [google_project_service.required]
}

resource "google_secret_manager_secret" "vobiz_auth_token" {
  count     = local.vobiz_auth_token_configured ? 1 : 0
  project   = var.project_id
  secret_id = "${local.name_prefix}-vobiz-auth-token"
  replication {
    auto {}
  }
  depends_on = [google_project_service.required]
}

resource "google_secret_manager_secret_version" "vobiz_auth_token" {
  count       = local.vobiz_auth_token_configured ? 1 : 0
  secret      = google_secret_manager_secret.vobiz_auth_token[0].id
  secret_data = var.vobiz_auth_token
}

resource "google_service_account" "api" {
  project      = var.project_id
  account_id   = "${local.name_prefix}-api"
  display_name = "ChiefVoice Cloud Run API"
}

resource "google_service_account" "speech" {
  project      = var.project_id
  account_id   = "${local.name_prefix}-speech"
  display_name = "ChiefVoice private speech services"
}

resource "google_service_account" "database_vm" {
  project      = var.project_id
  account_id   = "${local.name_prefix}-database"
  display_name = "ChiefVoice PostgreSQL and Redis VM"
}

resource "google_service_account" "task_invoker" {
  project      = var.project_id
  account_id   = "${local.name_prefix}-task-invoker"
  display_name = "ChiefVoice Cloud Tasks invoker"
}

data "google_project" "current" {
  project_id = var.project_id
}

resource "google_cloud_tasks_queue" "postcall" {
  project  = var.project_id
  location = var.region
  name     = "${local.name_prefix}-postcall"

  rate_limits {
    max_dispatches_per_second = 5
    max_concurrent_dispatches = 10
  }

  retry_config {
    max_attempts       = 8
    max_backoff        = "300s"
    max_doublings      = 4
    min_backoff        = "2s"
    max_retry_duration = "3600s"
  }

  depends_on = [google_project_service.required]
}

resource "google_cloud_tasks_queue" "programmatic_outbound" {
  project  = var.project_id
  location = var.region
  name     = "${local.name_prefix}-programmatic-outbound"

  rate_limits {
    max_dispatches_per_second = 5
    max_concurrent_dispatches = 10
  }

  retry_config {
    max_attempts       = 8
    max_backoff        = "300s"
    max_doublings      = 4
    min_backoff        = "2s"
    max_retry_duration = "3600s"
  }

  depends_on = [google_project_service.required]
}

resource "google_project_iam_member" "api_tasks_enqueuer" {
  project = var.project_id
  role    = "roles/cloudtasks.enqueuer"
  member  = "serviceAccount:${google_service_account.api.email}"
}

resource "google_project_iam_member" "api_vertex_ai_user" {
  project = var.project_id
  role    = "roles/aiplatform.user"
  member  = "serviceAccount:${google_service_account.api.email}"
}

# The API and media roles share this runtime identity. Cloud Speech-to-Text
# needs its client role; Text-to-Speech uses the project's enabled API and
# service-usage permission. No service-account key is required on Cloud Run.
resource "google_project_iam_member" "api_speech_client" {
  project = var.project_id
  role    = "roles/speech.client"
  member  = "serviceAccount:${google_service_account.api.email}"
}

resource "google_project_iam_member" "api_service_usage_consumer" {
  project = var.project_id
  role    = "roles/serviceusage.serviceUsageConsumer"
  member  = "serviceAccount:${google_service_account.api.email}"
}

resource "google_service_account_iam_member" "cloud_tasks_can_mint_oidc" {
  service_account_id = google_service_account.task_invoker.name
  role               = "roles/iam.serviceAccountUser"
  member             = "serviceAccount:service-${data.google_project.current.number}@gcp-sa-cloudtasks.iam.gserviceaccount.com"
}

resource "google_artifact_registry_repository_iam_member" "api_reader" {
  project    = var.project_id
  location   = var.region
  repository = google_artifact_registry_repository.backend.repository_id
  role       = "roles/artifactregistry.reader"
  member     = "serviceAccount:${google_service_account.api.email}"
}

resource "google_artifact_registry_repository_iam_member" "speech_reader" {
  project    = var.project_id
  location   = var.region
  repository = google_artifact_registry_repository.backend.repository_id
  role       = "roles/artifactregistry.reader"
  member     = "serviceAccount:${google_service_account.speech.email}"
}

resource "google_service_account_iam_member" "terraform_deployer_speech_user" {
  count              = var.terraform_deployer_email != "" ? 1 : 0
  service_account_id = google_service_account.speech.name
  role               = "roles/iam.serviceAccountUser"
  member             = "serviceAccount:${var.terraform_deployer_email}"
}

resource "google_secret_manager_secret_iam_member" "api_secrets" {
  for_each = toset(concat([
    google_secret_manager_secret.database_url.secret_id,
    google_secret_manager_secret.redis_url.secret_id,
    google_secret_manager_secret.media_secret.secret_id,
    google_secret_manager_secret.operator_token.secret_id,
    google_secret_manager_secret.provider_credential_key.secret_id,
  ], local.vobiz_auth_token_configured ? [google_secret_manager_secret.vobiz_auth_token[0].secret_id] : []))
  project   = var.project_id
  secret_id = each.value
  role      = "roles/secretmanager.secretAccessor"
  member    = "serviceAccount:${google_service_account.api.email}"
}

resource "google_secret_manager_secret_iam_member" "vm_secrets" {
  for_each = toset([
    google_secret_manager_secret.database_password.secret_id,
    google_secret_manager_secret.redis_password.secret_id,
  ])
  project   = var.project_id
  secret_id = each.value
  role      = "roles/secretmanager.secretAccessor"
  member    = "serviceAccount:${google_service_account.database_vm.email}"
}

resource "google_compute_network" "voice" {
  project                 = var.project_id
  name                    = "${local.name_prefix}-network"
  auto_create_subnetworks = false
  routing_mode            = "REGIONAL"
  depends_on              = [google_project_service.required]
}

resource "google_compute_subnetwork" "voice" {
  project                  = var.project_id
  name                     = "${local.name_prefix}-${var.region}"
  region                   = var.region
  network                  = google_compute_network.voice.id
  ip_cidr_range            = var.subnet_cidr
  private_ip_google_access = true
}

resource "google_vpc_access_connector" "cloud_run" {
  project        = var.project_id
  name           = "${local.name_prefix}-run"
  region         = var.region
  network        = google_compute_network.voice.name
  ip_cidr_range  = var.connector_cidr
  min_throughput = 200
  max_throughput = 300
  depends_on     = [google_project_service.required]
}

# The data VM has no external address. Cloud NAT lets its boot script fetch OS
# packages and container images; Private Google Access handles Google APIs.
resource "google_compute_router" "voice" {
  project = var.project_id
  name    = "${local.name_prefix}-router"
  region  = var.region
  network = google_compute_network.voice.id
}

resource "google_compute_router_nat" "voice" {
  project                            = var.project_id
  name                               = "${local.name_prefix}-nat"
  router                             = google_compute_router.voice.name
  region                             = var.region
  nat_ip_allocate_option             = "AUTO_ONLY"
  source_subnetwork_ip_ranges_to_nat = "LIST_OF_SUBNETWORKS"

  subnetwork {
    name                    = google_compute_subnetwork.voice.id
    source_ip_ranges_to_nat = ["ALL_IP_RANGES"]
  }
}

resource "google_compute_address" "database" {
  project      = var.project_id
  name         = "${local.name_prefix}-database-private"
  region       = var.region
  address_type = "INTERNAL"
  address      = var.database_internal_ip
  subnetwork   = google_compute_subnetwork.voice.id
}

resource "google_compute_firewall" "database_from_cloud_run" {
  project   = var.project_id
  name      = "${local.name_prefix}-database-from-cloud-run"
  network   = google_compute_network.voice.name
  direction = "INGRESS"
  priority  = 900
  source_ranges = [var.connector_cidr]
  target_tags   = ["${local.name_prefix}-database"]

  allow {
    protocol = "tcp"
    ports    = ["5432", "6379"]
  }
}

resource "google_compute_firewall" "database_ssh_iap" {
  project       = var.project_id
  name          = "${local.name_prefix}-database-ssh-iap"
  network       = google_compute_network.voice.name
  direction     = "INGRESS"
  priority      = 900
  source_ranges = ["35.235.240.0/20"]
  target_tags   = ["${local.name_prefix}-database"]

  allow {
    protocol = "tcp"
    ports    = ["22"]
  }
}

# Serverless VPC Access connectors carry the unique tag below. Permit only the
# database's Postgres/Redis ports, then block private and link-local targets so
# SSRF from the API cannot reach other VPC services or metadata endpoints.
resource "google_compute_firewall" "connector_database_egress" {
  project           = var.project_id
  name              = "${local.name_prefix}-connector-database-egress"
  network           = google_compute_network.voice.name
  direction         = "EGRESS"
  priority          = 800
  destination_ranges = ["${google_compute_address.database.address}/32"]
  target_tags       = ["vpc-connector-${var.region}-${google_vpc_access_connector.cloud_run.name}"]

  allow {
    protocol = "tcp"
    ports    = ["5432", "6379"]
  }
}

resource "google_compute_firewall" "connector_private_egress_deny" {
  for_each = {
    "rfc1918-10"  = "10.0.0.0/8"
    "rfc1918-172" = "172.16.0.0/12"
    "rfc1918-192" = "192.168.0.0/16"
    "link-local"  = "169.254.0.0/16"
  }

  project            = var.project_id
  name               = "${local.name_prefix}-connector-deny-${each.key}"
  network            = google_compute_network.voice.name
  direction          = "EGRESS"
  priority           = 900
  destination_ranges = [each.value]
  target_tags        = ["vpc-connector-${var.region}-${google_vpc_access_connector.cloud_run.name}"]

  deny {
    protocol = "all"
  }
}

resource "google_compute_instance" "database" {
  project      = var.project_id
  name         = "${local.name_prefix}-postgres-redis"
  zone         = var.zone
  machine_type = var.database_vm_machine_type
  tags         = ["${local.name_prefix}-database"]

  boot_disk {
    auto_delete = false
    initialize_params {
      image = var.database_vm_image
      size  = var.database_vm_disk_gb
      type  = "pd-balanced"
    }
  }

  network_interface {
    subnetwork = google_compute_subnetwork.voice.id
    network_ip = google_compute_address.database.address
  }

  service_account {
    email  = google_service_account.database_vm.email
    scopes = ["cloud-platform"]
  }

  metadata_startup_script = templatefile("${path.module}/database-startup.sh.tftpl", {
    project_id             = var.project_id
    database_password_name = google_secret_manager_secret.database_password.secret_id
    redis_password_name    = google_secret_manager_secret.redis_password.secret_id
  })

  depends_on = [
    google_secret_manager_secret_iam_member.vm_secrets,
    google_secret_manager_secret_version.database_password,
    google_secret_manager_secret_version.redis_password,
    google_compute_firewall.database_from_cloud_run,
    google_compute_firewall.database_ssh_iap,
  ]
}

resource "google_cloud_run_v2_service" "services" {
  for_each            = local.services
  project             = var.project_id
  name                = each.value
  location            = var.region
  ingress             = "INGRESS_TRAFFIC_ALL"
  deletion_protection = true

  template {
    service_account                  = google_service_account.api.email
    timeout                          = "3600s"
    max_instance_request_concurrency = local.cloud_run_concurrency_by_service[each.key]
    scaling {
      min_instance_count = local.cloud_run_min_instances_by_service[each.key]
      max_instance_count = var.cloud_run_max_instances
    }

    vpc_access {
      connector = google_vpc_access_connector.cloud_run.id
      egress    = "PRIVATE_RANGES_ONLY"
    }

    containers {
      image = local.backend_image
      ports {
        container_port = 8080
      }
      resources {
        limits   = { cpu = local.cloud_run_cpu_by_service[each.key], memory = "1Gi" }
        cpu_idle = true
      }

      env {
        name  = "VOICE_PUBLIC_ORIGIN"
        value = local.public_api_origin
      }
      env {
        name  = "VOICE_MEDIA_ORIGIN"
        value = local.media_origin
      }
      env {
        name  = "VOICE_SERVICE_ROLE"
        value = each.key
      }
      env {
        name  = "VOICE_CLOUD_TASKS_ENABLED"
        value = "true"
      }
      env {
        name  = "VOICE_CLOUD_TASKS_PROJECT"
        value = var.project_id
      }
      env {
        name  = "VOICE_CLOUD_TASKS_LOCATION"
        value = var.region
      }
      env {
        name  = "VOICE_CLOUD_TASKS_QUEUE"
        value = google_cloud_tasks_queue.postcall.name
      }
      env {
        name  = "VOICE_CLOUD_TASKS_TARGET_URL"
        value = local.cloud_tasks_api_origin
      }
      env {
        name  = "VOICE_CLOUD_TASKS_AUDIENCE"
        value = local.cloud_tasks_api_origin
      }
      env {
        name  = "VOICE_CLOUD_TASKS_INVOKER_EMAIL"
        value = google_service_account.task_invoker.email
      }
      env {
        name  = "VOICE_CORS_ORIGINS"
        value = var.frontend_origin
      }
      env {
        name = "VOICE_DATABASE_URL"
        value_source {
          secret_key_ref {
            secret  = google_secret_manager_secret.database_url.secret_id
            version = "latest"
          }
        }
      }
      env {
        name = "VOICE_CAPACITY_REDIS_URL"
        value_source {
          secret_key_ref {
            secret  = google_secret_manager_secret.redis_url.secret_id
            version = "latest"
          }
        }
      }
      env {
        name = "VOICE_MEDIA_SECRET"
        value_source {
          secret_key_ref {
            secret  = google_secret_manager_secret.media_secret.secret_id
            version = "latest"
          }
        }
      }
      env {
        name = "VOICE_OPERATOR_TOKEN"
        value_source {
          secret_key_ref {
            secret  = google_secret_manager_secret.operator_token.secret_id
            version = "latest"
          }
        }
      }
      env {
        name = "VOICE_PROVIDER_CREDENTIAL_KEY"
        value_source {
          secret_key_ref {
            secret  = google_secret_manager_secret.provider_credential_key.secret_id
            version = "latest"
          }
        }
      }
      env {
        name  = "VOICE_AUTH_COOKIE_DOMAIN"
        value = var.auth_cookie_domain
      }
      env {
        name  = "VOICE_RECORDING_GCS_BUCKET"
        value = local.recording_bucket
      }
      env {
        name  = "VOICE_RECORDING_GCS_PREFIX"
        value = "voice-recordings"
      }
      env {
        name  = "VOICE_CAPACITY_NAMESPACE"
        value = local.name_prefix
      }
      env {
        name  = "VOICE_RECORDING_MODE"
        value = "platform"
      }
      env {
        name  = "VOICE_AUTH_PROVIDER"
        value = "local"
      }
      env {
        name  = "VOICE_AUTH_COOKIE_SECURE"
        value = "true"
      }
      dynamic "env" {
        for_each = var.runtime_url == "" ? [] : [var.runtime_url]
        content {
          name  = "VOICE_RUNTIME_URL"
          value = env.value
        }
      }
      dynamic "env" {
        for_each = var.runtime_audience == "" ? [] : [var.runtime_audience]
        content {
          name  = "VOICE_RUNTIME_AUDIENCE"
          value = env.value
        }
      }
      env {
        name  = "VOICE_RUNTIME_PROVIDER"
        value = var.runtime_provider
      }
      env {
        name  = "VOICE_SPEECH_STT_URL"
        value = google_cloud_run_v2_service.speech["stt"].uri
      }
      env {
        name  = "VOICE_SPEECH_TTS_URL"
        value = google_cloud_run_v2_service.speech["tts"].uri
      }
      env {
        name  = "VOICE_RUNTIME_MAX_CALLS"
        value = tostring(var.runtime_max_calls)
      }
      env {
        name  = "VOICE_MAX_CALLS"
        value = tostring(var.max_calls)
      }
      env {
        name  = "VOICE_SUPER_ADMIN_EMAILS"
        value = join(",", var.super_admin_emails)
      }
      env {
        name  = "VOICE_OTEL_ENABLED"
        value = "true"
      }
      env {
        name  = "OTEL_SERVICE_NAME"
        value = "${local.name_prefix}-${each.key}"
      }

      dynamic "env" {
        for_each = local.vobiz_auth_token_configured ? ["configured"] : []
        content {
          name = "VOBIZ_AUTH_TOKEN"
          value_source {
            secret_key_ref {
              secret  = google_secret_manager_secret.vobiz_auth_token[0].secret_id
              version = "latest"
            }
          }
        }
      }

      startup_probe {
        http_get {
          path = "/readyz"
          port = 8080
        }
        initial_delay_seconds = 2
        period_seconds        = 10
        timeout_seconds       = 5
        failure_threshold     = 36
      }

      liveness_probe {
        http_get {
          path = "/health"
          port = 8080
        }
        period_seconds    = 30
        timeout_seconds   = 5
        failure_threshold = 3
      }
    }
  }

  depends_on = [
    google_project_service.required,
    google_artifact_registry_repository_iam_member.api_reader,
    google_secret_manager_secret_iam_member.api_secrets,
    google_secret_manager_secret_version.database_url,
    google_secret_manager_secret_version.redis_url,
    google_secret_manager_secret_version.media_secret,
    google_secret_manager_secret_version.operator_token,
    google_secret_manager_secret_version.provider_credential_key,
    google_compute_instance.database,
    google_storage_bucket_iam_member.recording_object_user,
    google_cloud_run_v2_service_iam_member.speech_invoker,
  ]
}

resource "google_cloudfunctions2_function" "programmatic" {
  project     = var.project_id
  name        = local.programmatic_function_name
  location    = var.region
  description = "HTTP function for programmatic outbound and Vobiz inbound callbacks."

  build_config {
    runtime     = "python312"
    entry_point = "programmatic_handler"
    source {
      storage_source {
        bucket     = google_storage_bucket_object.programmatic_function_source.bucket
        object     = google_storage_bucket_object.programmatic_function_source.name
        generation = google_storage_bucket_object.programmatic_function_source.generation
      }
    }
  }

  service_config {
    service_account_email            = google_service_account.api.email
    available_cpu                    = "2"
    available_memory                 = "1Gi"
    timeout_seconds                  = 3600
    max_instance_count               = var.cloud_run_max_instances
    # Vobiz answer callbacks have a 15 second gateway deadline. The app's
    # lifespan performs database-backed initialization and takes longer than
    # that on a cold start, so keep one callback instance ready.
    min_instance_count               = 1
    max_instance_request_concurrency = 10
    ingress_settings                 = "ALLOW_ALL"
    vpc_connector                    = google_vpc_access_connector.cloud_run.id
    vpc_connector_egress_settings    = "PRIVATE_RANGES_ONLY"
    environment_variables            = local.programmatic_function_environment

    secret_environment_variables {
      key        = "VOICE_DATABASE_URL"
      project_id = var.project_id
      secret     = google_secret_manager_secret.database_url.secret_id
      version    = "latest"
    }
    secret_environment_variables {
      key        = "VOICE_CAPACITY_REDIS_URL"
      project_id = var.project_id
      secret     = google_secret_manager_secret.redis_url.secret_id
      version    = "latest"
    }
    secret_environment_variables {
      key        = "VOICE_MEDIA_SECRET"
      project_id = var.project_id
      secret     = google_secret_manager_secret.media_secret.secret_id
      version    = "latest"
    }
    secret_environment_variables {
      key        = "VOICE_OPERATOR_TOKEN"
      project_id = var.project_id
      secret     = google_secret_manager_secret.operator_token.secret_id
      version    = "latest"
    }
    secret_environment_variables {
      key        = "VOICE_PROVIDER_CREDENTIAL_KEY"
      project_id = var.project_id
      secret     = google_secret_manager_secret.provider_credential_key.secret_id
      version    = "latest"
    }
    dynamic "secret_environment_variables" {
      for_each = local.vobiz_auth_token_configured ? [1] : []
      content {
        key        = "VOBIZ_AUTH_TOKEN"
        project_id = var.project_id
        secret     = google_secret_manager_secret.vobiz_auth_token[0].secret_id
        version    = "latest"
      }
    }
  }

  depends_on = [
    google_project_service.required,
    google_storage_bucket_iam_member.cloud_build_source_reader,
    google_project_iam_member.cloud_build_log_writer,
    google_project_iam_member.cloud_build_image_writer,
    google_project_iam_member.cloud_build_builder,
    google_secret_manager_secret_iam_member.api_secrets,
    google_secret_manager_secret_version.database_url,
    google_secret_manager_secret_version.redis_url,
    google_secret_manager_secret_version.media_secret,
    google_secret_manager_secret_version.operator_token,
    google_secret_manager_secret_version.provider_credential_key,
  ]
}

resource "google_cloud_run_v2_service" "speech" {
  for_each            = local.speech_services
  project             = var.project_id
  name                = each.value
  location            = var.region
  # Keep service-to-service requests compatible with Cloud Run egress routing;
  # the absence of an allUsers invoker and the API service-account binding below
  # make these services IAM-only.
  ingress             = "INGRESS_TRAFFIC_ALL"
  deletion_protection = true

  template {
    service_account                  = google_service_account.speech.email
    timeout                          = "120s"
    max_instance_request_concurrency = local.speech_concurrency_by_service[each.key]
    scaling {
      min_instance_count = local.speech_min_instances
      max_instance_count = local.speech_max_instances
    }
    containers {
      image = each.key == "tts" ? local.speech_tts_image : local.speech_stt_image
      ports {
        container_port = 8080
      }
      resources {
        limits = {
          cpu    = "2"
          memory = each.key == "stt" ? local.speech_stt_memory : "2Gi"
        }
        cpu_idle = true
      }
      dynamic "env" {
        for_each = each.key == "tts" ? ["tts"] : []
        content {
          name  = "TTS_THREADS"
          value = "2"
        }
      }
      dynamic "env" {
        for_each = each.key == "tts" ? ["tts"] : []
        content {
          name  = "TTS_PRELOAD"
          value = "all"
        }
      }
      startup_probe {
        http_get {
          path = "/api/health"
          port = 8080
        }
        initial_delay_seconds = 5
        period_seconds        = 5
        timeout_seconds       = 5
        failure_threshold     = 48
      }
      liveness_probe {
        http_get {
          path = "/api/health"
          port = 8080
        }
        period_seconds    = 30
        timeout_seconds   = 5
        failure_threshold = 3
      }
    }
  }

  depends_on = [
    google_project_service.required,
    google_artifact_registry_repository_iam_member.speech_reader,
  ]
}

resource "google_cloud_run_v2_service_iam_member" "speech_invoker" {
  for_each = google_cloud_run_v2_service.speech
  project  = var.project_id
  location = each.value.location
  name     = each.value.name
  role     = "roles/run.invoker"
  member   = "serviceAccount:${google_service_account.api.email}"
}

resource "google_cloud_run_v2_service_iam_member" "public_invoker" {
  for_each = google_cloud_run_v2_service.services
  project  = var.project_id
  location = each.value.location
  name     = each.value.name
  role     = "roles/run.invoker"
  member   = "allUsers"
}

resource "google_cloud_run_v2_service_iam_member" "programmatic_function_public_invoker" {
  project  = var.project_id
  location = var.region
  name     = local.programmatic_function_name
  role     = "roles/run.invoker"
  member   = "allUsers"

  depends_on = [google_cloudfunctions2_function.programmatic]
}

resource "google_cloud_run_v2_service_iam_member" "programmatic_function_task_invoker" {
  project  = var.project_id
  location = var.region
  name     = local.programmatic_function_name
  role     = "roles/run.invoker"
  member   = "serviceAccount:${google_service_account.task_invoker.email}"

  depends_on = [google_cloudfunctions2_function.programmatic]
}

resource "google_cloud_run_v2_service_iam_member" "task_invoker" {
  for_each = toset(["api"])
  project  = var.project_id
  location = google_cloud_run_v2_service.services[each.value].location
  name     = google_cloud_run_v2_service.services[each.value].name
  role     = "roles/run.invoker"
  member   = "serviceAccount:${google_service_account.task_invoker.email}"
}

locals {
  api_gateway_openapi = templatefile("${path.module}/api-gateway.yaml.tftpl", {
    backend_url             = google_cloud_run_v2_service.services["api"].uri
    media_backend_url       = google_cloud_run_v2_service.services["media"].uri
    programmatic_backend_url = google_cloudfunctions2_function.programmatic.service_config[0].uri
  })
  api_gateway_config_id = "${local.name_prefix}-api-${substr(sha256(local.api_gateway_openapi), 0, 12)}"
}

resource "google_api_gateway_api" "backend" {
  provider     = google-beta
  project      = var.project_id
  api_id       = "${local.name_prefix}-api"
  display_name = "ChiefVoice ${var.environment} REST API"

  depends_on = [google_project_service.required]
}

resource "google_api_gateway_api_config" "backend" {
  provider      = google-beta
  project       = var.project_id
  api           = google_api_gateway_api.backend.api_id
  api_config_id = local.api_gateway_config_id
  display_name  = "ChiefVoice ${var.environment} REST API config"

  openapi_documents {
    document {
      path     = "openapi.yaml"
      contents = base64encode(local.api_gateway_openapi)
    }
  }

  lifecycle {
    create_before_destroy = true
  }
}

resource "google_api_gateway_gateway" "backend" {
  provider     = google-beta
  project      = var.project_id
  region       = var.api_gateway_region
  gateway_id   = "${local.name_prefix}-api"
  api_config   = google_api_gateway_api_config.backend.id
  display_name = "ChiefVoice ${var.environment} API Gateway"

  depends_on = [google_project_service.required]
}
