output "api_service_url" {
  value       = google_cloud_run_v2_service.services["api"].uri
  description = "Implementation URL for the REST API Cloud Run service. Public API traffic uses the custom-domain HTTPS load balancer."
}

output "media_service_url" {
  value       = google_cloud_run_v2_service.services["media"].uri
  description = "Private implementation URL for the media service; WebSocket clients use the media domain through the load balancer."
}

output "api_domain" {
  value       = var.api_domain
  description = "Stable REST API and telephony callback hostname routed to Cloud Run through the HTTPS load balancer."
}

output "api_load_balancer_ip" {
  value       = google_compute_global_address.api_gateway.address
  description = "Create A records for api_domain and media_domain with this value. The global L7 HTTPS frontend routes to Mumbai Cloud Run services."
}

output "media_domain" {
  value       = var.media_domain
  description = "WebSocket hostname routed through the global HTTPS load balancer to the Mumbai media service."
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
