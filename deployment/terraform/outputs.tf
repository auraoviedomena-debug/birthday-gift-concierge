output "cloud_run_service_url" {
  description = "URL of the deployed GiftScout Cloud Run service."
  value       = google_cloud_run_v2_service.gift_scout.uri
}

output "runtime_service_account_email" {
  description = "Least-privilege service account attached to the runtime container."
  value       = google_service_account.app_sa.email
}

output "artifact_registry_repository" {
  description = "Artifact Registry repository path for container images."
  value       = "${var.region}-docker.pkg.dev/${var.project_id}/${google_artifact_registry_repository.agent_repo.repository_id}"
}

output "calendar_secret_resource_name" {
  description = "Secret Manager resource name for optional Google Calendar credentials."
  value       = google_secret_manager_secret.calendar_credentials.name
}

output "proactive_scan_pubsub_topic" {
  description = "Pub/Sub topic triggered weekly by Cloud Scheduler for >=30d birthday scans."
  value       = google_pubsub_topic.proactive_birthday_scan.id
}

output "github_wif_provider_name" {
  description = "Workload Identity Federation provider resource name for GitHub Actions."
  value       = google_iam_workload_identity_pool_provider.github_provider.name
}
