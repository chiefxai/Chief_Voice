output "api_service_url" {
  value       = google_cloud_run_v2_service.services["api"].uri
  description = "Direct Cloud Run REST API URL. API Gateway and telephony callbacks use the generated gateway URL."
}

output "media_service_url" {
  value       = google_cloud_run_v2_service.services["media"].uri
  description = "Direct Cloud Run URL for media WebSocket clients."
}

output "api_gateway_url" {
  value       = "https://${google_api_gateway_gateway.backend.default_hostname}"
  description = "Generated API Gateway URL. Set this as API_GATEWAY_URL in the matching Vercel project."
}

output "api_domain" {
  value       = var.api_domain
  description = "Legacy REST hostname retained only during the API Gateway cutover."
}

output "api_load_balancer_ip" {
  value       = google_compute_global_address.api_gateway.address
  description = "Legacy HTTPS load balancer IP retained only during the API Gateway cutover."
}

output "media_domain" {
  value       = var.media_domain
  description = "Legacy media hostname retained only during the API Gateway cutover."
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
