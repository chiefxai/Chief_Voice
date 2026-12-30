variable "project_id" {
  description = "GCP project that owns Cloud Run, the database VM, and Secret Manager."
  type        = string
}

variable "environment" {
  description = "Deployment environment. Each environment uses its own GCP project, Vercel environment variables, and Terraform state bucket."
  type        = string
  validation {
    condition     = contains(["dev", "prod"], var.environment)
    error_message = "environment must be either dev or prod."
  }
}

variable "region" {
  description = "Mumbai GCP region."
  type        = string
  default     = "asia-south1"
}

variable "api_gateway_region" {
  description = "Google API Gateway region. Mumbai is not currently supported, so the gateway uses a supported nearby region."
  type        = string
  default     = "asia-northeast1"
}

variable "zone" {
  description = "Mumbai zone for the PostgreSQL and Redis VM."
  type        = string
  default     = "asia-south1-a"
}

variable "frontend_origin" {
  description = "Exact Vercel frontend origin allowed by backend CORS."
  type        = string
}

variable "public_api_origin" {
  description = "Generated API Gateway origin used for telephony callbacks. The deploy script fills this after gateway creation."
  type        = string
  default     = ""
}

variable "cloud_tasks_api_url" {
  description = "Direct Cloud Run API URL used by Cloud Tasks OIDC callbacks. The deploy script fills this after the API service exists."
  type        = string
  default     = ""
}

variable "media_origin" {
  description = "Generated Cloud Run media service origin used by browser WebSockets. The deploy script fills this after service creation."
  type        = string
  default     = ""
}

variable "auth_cookie_domain" {
  description = "Cookie domain shared by the frontend and media/API subdomains for this environment."
  type        = string
}

variable "service_name" {
  description = "Optional Cloud Run service name. Defaults to chiefvoice-<environment>-api."
  type        = string
  default     = ""
}

variable "programmatic_service_name" {
  description = "Optional Cloud Run function name for programmatic outbound calls and Vobiz inbound callbacks."
  type        = string
  default     = ""
}

variable "programmatic_service_url" {
  description = "Direct URL of the programmatic Cloud Run function, persisted by deploy.sh after function creation."
  type        = string
  default     = ""
}

variable "media_service_name" {
  description = "Optional Cloud Run media service name. Defaults to chiefvoice-<environment>-media."
  type        = string
  default     = ""
}

variable "artifact_repository" {
  description = "Optional Artifact Registry repository. Defaults to chiefvoice-<environment>."
  type        = string
  default     = ""
}

variable "backend_image" {
  description = "Container image to deploy. infra/deploy.sh builds this image before the full apply."
  type        = string
  default     = ""
}

variable "speech_tts_image" {
  description = "ChiefVoice Indic TTS Cloud Run image built from the private TTS repository by infra/deploy.sh."
  type        = string
  default     = ""
}

variable "speech_stt_image" {
  description = "Sherpa Indic STT Cloud Run image built from speech/sherpa by infra/deploy.sh."
  type        = string
  default     = ""
}

variable "subnet_cidr" {
  description = "Private VPC subnet for the data VM."
  type        = string
  default     = "10.40.0.0/24"
}

variable "connector_cidr" {
  description = "Dedicated /28 range for the Cloud Run Serverless VPC Access connector."
  type        = string
  default     = "10.40.1.0/28"
}

variable "database_internal_ip" {
  type    = string
  default = "10.40.0.10"
}

variable "database_vm_machine_type" {
  description = "2 vCPU and 4 GB RAM as requested."
  type        = string
  default     = "e2-custom-2-4096"
}

variable "database_vm_disk_gb" {
  description = "Persistent boot disk capacity for PostgreSQL and Redis data."
  type        = number
  default     = 50
}

variable "database_vm_image" {
  type    = string
  default = "ubuntu-os-cloud/ubuntu-2204-lts"
}

variable "cloud_run_max_instances" {
  description = "Maximum instance count for each of the API and media Cloud Run services."
  type    = number
  default = 10
  validation {
    condition     = floor(var.cloud_run_max_instances) == var.cloud_run_max_instances && var.cloud_run_max_instances >= 1 && var.cloud_run_max_instances <= 100
    error_message = "cloud_run_max_instances must be between 1 and 100."
  }
}

variable "cloud_run_concurrency" {
  description = "Legacy shared concurrency fallback for non-production API and media services."
  type        = number
  default     = 20
}

variable "cloud_run_api_concurrency" {
  description = "Optional concurrency override for the API Cloud Run service. Production defaults to 50; non-production environments use cloud_run_concurrency."
  type        = number
  default     = null
  nullable    = true
  validation {
    condition     = var.cloud_run_api_concurrency == null ? true : try(floor(var.cloud_run_api_concurrency) == var.cloud_run_api_concurrency && var.cloud_run_api_concurrency >= 1 && var.cloud_run_api_concurrency <= 1000, false)
    error_message = "cloud_run_api_concurrency must be an integer from 1 to 1000 when set."
  }
}

variable "cloud_run_api_min_instances" {
  description = "Optional minimum instances for the API Cloud Run service. Production and non-production default to zero; set this to one or more when latency requirements justify warm capacity."
  type        = number
  default     = null
  nullable    = true
  validation {
    condition     = var.cloud_run_api_min_instances == null ? true : try(floor(var.cloud_run_api_min_instances) == var.cloud_run_api_min_instances && var.cloud_run_api_min_instances >= 0 && var.cloud_run_api_min_instances <= 100, false)
    error_message = "cloud_run_api_min_instances must be an integer from 0 to 100 when set."
  }
}

variable "cloud_run_media_min_instances" {
  description = "Optional minimum instances for the media Cloud Run service. Production and non-production default to zero; set this to one or more when latency requirements justify warm capacity."
  type        = number
  default     = null
  nullable    = true
  validation {
    condition     = var.cloud_run_media_min_instances == null ? true : try(floor(var.cloud_run_media_min_instances) == var.cloud_run_media_min_instances && var.cloud_run_media_min_instances >= 0 && var.cloud_run_media_min_instances <= 100, false)
    error_message = "cloud_run_media_min_instances must be an integer from 0 to 100 when set."
  }
}

variable "cloud_run_speech_min_instances" {
  description = "Optional minimum instances for each managed STT and TTS Cloud Run service. Production and non-production default to zero; set this to one or more when latency requirements justify warm capacity."
  type        = number
  default     = null
  nullable    = true
  validation {
    condition     = var.cloud_run_speech_min_instances == null ? true : try(floor(var.cloud_run_speech_min_instances) == var.cloud_run_speech_min_instances && var.cloud_run_speech_min_instances >= 0 && var.cloud_run_speech_min_instances <= 100, false)
    error_message = "cloud_run_speech_min_instances must be an integer from 0 to 100 when set."
  }
}

variable "cloud_run_media_concurrency" {
  description = "Optional concurrency override for the media Cloud Run service. Production defaults to 40; non-production environments use cloud_run_concurrency."
  type        = number
  default     = null
  nullable    = true
  validation {
    condition     = var.cloud_run_media_concurrency == null ? true : try(floor(var.cloud_run_media_concurrency) == var.cloud_run_media_concurrency && var.cloud_run_media_concurrency >= 1 && var.cloud_run_media_concurrency <= 1000, false)
    error_message = "cloud_run_media_concurrency must be an integer from 1 to 1000 when set."
  }
}

variable "runtime_url" {
  description = "Optional externally hosted realtime WebSocket endpoint, used when runtime_provider is huggingface."
  type        = string
  default     = ""
}

variable "runtime_audience" {
  description = "Optional HTTPS audience used to mint an OIDC token for the external speech runtime."
  type        = string
  default     = ""
}

variable "runtime_provider" {
  type    = string
  default = "chiefvoice-managed"
}

variable "runtime_max_calls" {
  type    = number
  default = 20
}

variable "max_calls" {
  type    = number
  default = 30
}

variable "super_admin_emails" {
  description = "Comma-separated list of existing account emails granted super-admin access."
  type        = list(string)
  default     = []
}

variable "terraform_deployer_email" {
  description = "Dedicated deployment service account email that needs scoped Secret Manager and Artifact Registry administration."
  type        = string
  default     = ""
}

variable "recording_gcs_bucket" {
  description = "Globally unique Google Cloud Storage bucket name for private recording objects."
  type        = string
}

variable "recording_gcs_location" {
  description = "Google Cloud Storage bucket location. Choose a location compatible with the data residency policy."
  type        = string
  default     = "asia-south1"
}

variable "create_recording_gcs_bucket" {
  description = "Create the GCS bucket. Set false to attach an existing bucket with the name above; Terraform will still manage its bucket IAM bindings."
  type        = bool
  default     = true
}

variable "vobiz_auth_token" {
  description = "Optional Vobiz credential; set this before enabling carrier callbacks."
  type        = string
  sensitive   = true
  default     = ""
}
