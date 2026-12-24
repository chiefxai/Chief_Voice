output "api_service_url" {
  value       = google_cloud_run_v2_service.services["api"].uri
  description = "Implementation URL for the REST API Cloud Run service. Browser requests use API Gateway."
}

output "media_service_url" {
  value       = google_cloud_run_v2_service.services["media"].uri
  description = "Cloud Run media service URL; the media domain maps directly here for WebSockets."
}

output "api_domain" {
  value       = var.api_domain
  description = "Stable API Gateway and telephony callback hostname."
}

output "api_gateway_default_hostname" {
  value       = google_api_gateway_gateway.api.default_hostname
  description = "API Gateway's default hostname; custom traffic uses the HTTPS load balancer IP below."
}

output "api_gateway_load_balancer_ip" {
  value       = google_compute_global_address.api_gateway.address
  description = "Create an A record for the environment's api_domain with this value."
}

output "media_domain" {
  value       = var.media_domain
  description = "Create the DNS record requested by the Cloud Run domain mapping for this WebSocket hostname."
}

output "media_domain_mapping_records" {
  value       = try(google_cloud_run_domain_mapping.media.status[0].resource_records, [])
  description = "DNS records required to route the environment's media_domain to Cloud Run."
}

output "postcall_queue_name" {
  value       = google_cloud_tasks_queue.postcall.name
  description = "Cloud Tasks queue used to schedule post-call evaluation jobs."
}

output "database_private_ip" {
  value       = google_compute_address.database.address
  description = "Private VM IP for PostgreSQL and Redis."
}

output "database_vm_name" {
  value = google_compute_instance.database.name
}

output "recording_gcs_bucket" {
  value = local.recording_bucket
}

output "frontend_origin" {
  value = var.frontend_origin
}
