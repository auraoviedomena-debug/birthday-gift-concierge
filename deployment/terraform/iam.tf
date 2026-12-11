# =============================================================================
# Least-Privilege Runtime & Keyless CI/CD Service Accounts (Workload Identity)
# =============================================================================

resource "google_service_account" "app_sa" {
  account_id   = "gift-scout-runtime"
  display_name = "GiftScout Birthday Concierge Runtime SA"
  project      = var.project_id
}

locals {
  runtime_roles = toset([
    "roles/aiplatform.user",
    "roles/cloudtrace.agent",
    "roles/logging.logWriter",
    "roles/monitoring.metricWriter",
    "roles/dlp.user",
    "roles/cloudsql.client",
  ])
}

resource "google_project_iam_member" "app_sa_roles" {
  for_each = local.runtime_roles
  project  = var.project_id
  role     = each.value
  member   = "serviceAccount:${google_service_account.app_sa.email}"
}

resource "google_service_account" "cicd_runner_sa" {
  account_id   = "gift-scout-cicd"
  display_name = "GiftScout GitHub Actions CI/CD SA"
  project      = var.project_id
}

locals {
  cicd_roles = toset([
    "roles/run.admin",
    "roles/artifactregistry.writer",
    "roles/aiplatform.user",
  ])
}

resource "google_project_iam_member" "cicd_runner_roles" {
  for_each = local.cicd_roles
  project  = var.project_id
  role     = each.value
  member   = "serviceAccount:${google_service_account.cicd_runner_sa.email}"
}

resource "google_service_account_iam_member" "cicd_can_act_as_runtime" {
  service_account_id = google_service_account.app_sa.name
  role               = "roles/iam.serviceAccountUser"
  member             = "serviceAccount:${google_service_account.cicd_runner_sa.email}"
}

resource "google_iam_workload_identity_pool" "github_pool" {
  project                   = var.project_id
  workload_identity_pool_id = "gift-scout-github-pool"
  display_name              = "GiftScout GitHub Actions Pool"

  depends_on = [google_project_service.required_apis]
}

resource "google_iam_workload_identity_pool_provider" "github_provider" {
  project                            = var.project_id
  workload_identity_pool_id          = google_iam_workload_identity_pool.github_pool.workload_identity_pool_id
  workload_identity_pool_provider_id = "github-oidc"
  display_name                       = "GitHub OIDC Provider"

  attribute_mapping = {
    "google.subject"       = "assertion.sub"
    "attribute.repository" = "assertion.repository"
  }

  attribute_condition = "assertion.repository == '${var.github_repository}'"

  oidc {
    issuer_uri = "https://token.actions.githubusercontent.com"
  }
}

resource "google_service_account_iam_member" "github_wif_binding" {
  service_account_id = google_service_account.cicd_runner_sa.name
  role               = "roles/iam.workloadIdentityUser"
  member             = "principalSet://iam.googleapis.com/${google_iam_workload_identity_pool.github_pool.name}/attribute.repository/${var.github_repository}"
}
