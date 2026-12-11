# =============================================================================
# Secret Manager Resources (Metadata Only - NEVER commit secret payloads in IaC)
# =============================================================================

resource "google_secret_manager_secret" "calendar_credentials" {
  secret_id = "gift-scout-calendar-credentials"
  project   = var.project_id

  replication {
    auto {}
  }

  labels = {
    app        = var.service_name
    managed_by = "terraform"
  }

  depends_on = [google_project_service.required_apis]
}

resource "google_secret_manager_secret" "session_db_dsn" {
  secret_id = "gift-scout-session-db-dsn"
  project   = var.project_id

  replication {
    auto {}
  }

  labels = {
    app        = var.service_name
    managed_by = "terraform"
  }

  depends_on = [google_project_service.required_apis]
}

resource "google_secret_manager_secret_iam_member" "app_sa_calendar_secret_accessor" {
  project   = var.project_id
  secret_id = google_secret_manager_secret.calendar_credentials.secret_id
  role      = "roles/secretmanager.secretAccessor"
  member    = "serviceAccount:${google_service_account.app_sa.email}"
}

resource "google_secret_manager_secret_iam_member" "app_sa_db_secret_accessor" {
  project   = var.project_id
  secret_id = google_secret_manager_secret.session_db_dsn.secret_id
  role      = "roles/secretmanager.secretAccessor"
  member    = "serviceAccount:${google_service_account.app_sa.email}"
}
