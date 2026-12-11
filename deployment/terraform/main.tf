# =============================================================================
# Core Infrastructure: APIs, Artifact Registry, Cloud Run, Telemetry, Scheduler
# =============================================================================

locals {
  required_services = toset([
    "aiplatform.googleapis.com",
    "artifactregistry.googleapis.com",
    "cloudscheduler.googleapis.com",
    "cloudtrace.googleapis.com",
    "dlp.googleapis.com",
    "iam.googleapis.com",
    "iamcredentials.googleapis.com",
    "logging.googleapis.com",
    "pubsub.googleapis.com",
    "run.googleapis.com",
    "secretmanager.googleapis.com",
  ])
}

resource "google_project_service" "required_apis" {
  for_each           = local.required_services
  project            = var.project_id
  service            = each.value
  disable_on_destroy = false
}

resource "google_artifact_registry_repository" "agent_repo" {
  project       = var.project_id
  location      = var.region
  repository_id = "gift-scout"
  description   = "Container images for GiftScout Birthday Gift Concierge."
  format        = "DOCKER"

  depends_on = [google_project_service.required_apis]
}

resource "google_storage_bucket" "telemetry_logs" {
  name                        = "${var.project_id}-${var.service_name}-telemetry"
  project                     = var.project_id
  location                    = var.region
  uniform_bucket_level_access = true
  force_destroy               = false

  lifecycle_rule {
    condition {
      age = 30
    }
    action {
      type = "Delete"
    }
  }
}

resource "google_storage_bucket_iam_member" "app_sa_logs_writer" {
  bucket = google_storage_bucket.telemetry_logs.name
  role   = "roles/storage.objectCreator"
  member = "serviceAccount:${google_service_account.app_sa.email}"
}

resource "google_cloud_run_v2_service" "gift_scout" {
  name     = var.service_name
  location = var.region
  project  = var.project_id
  ingress  = "INGRESS_TRAFFIC_INTERNAL_LOAD_BALANCER"

  template {
    service_account = google_service_account.app_sa.email

    scaling {
      min_instance_count = 0
      max_instance_count = 5
    }

    containers {
      image = var.container_image

      ports {
        container_port = 8080
      }

      resources {
        limits = {
          cpu    = "2"
          memory = "2Gi"
        }
      }

      env {
        name  = "GOOGLE_GENAI_USE_VERTEXAI"
        value = "true"
      }
      env {
        name  = "GOOGLE_CLOUD_PROJECT"
        value = var.project_id
      }
      env {
        name  = "GOOGLE_CLOUD_LOCATION"
        value = var.region
      }
      env {
        name  = "GIFTSCOUT_FAST_MODEL"
        value = var.fast_model
      }
      env {
        name  = "GIFTSCOUT_BALANCED_MODEL"
        value = var.balanced_model
      }
      env {
        name  = "GIFTSCOUT_REASONING_MODEL"
        value = var.reasoning_model
      }
      env {
        name  = "GIFTSCOUT_EMBEDDING_MODEL"
        value = var.embedding_model
      }
      env {
        name  = "GIFTSCOUT_MIN_LEAD_DAYS"
        value = tostring(var.min_lead_days)
      }
      env {
        name  = "GIFTSCOUT_DEFAULT_BUDGET_USD"
        value = tostring(var.default_budget_usd)
      }
      env {
        name  = "GIFTSCOUT_ENABLE_CLOUD_DLP"
        value = tostring(var.enable_cloud_dlp)
      }
      env {
        name  = "GIFTSCOUT_CALENDAR_SECRET_NAME"
        value = google_secret_manager_secret.calendar_credentials.secret_id
      }
      env {
        name  = "OTEL_SDK_DISABLED"
        value = "false"
      }
      env {
        name  = "OTEL_TRACES_EXPORTER"
        value = "google_cloud_trace"
      }
      env {
        name  = "OTEL_INSTRUMENTATION_GENAI_CAPTURE_MESSAGE_CONTENT"
        value = "NO_CONTENT"
      }
      env {
        name  = "LOGS_BUCKET_NAME"
        value = google_storage_bucket.telemetry_logs.name
      }
      env {
        name = "GIFTSCOUT_SESSION_DB_DSN"
        value_source {
          secret_key_ref {
            secret  = google_secret_manager_secret.session_db_dsn.secret_id
            version = "latest"
          }
        }
      }
    }
  }

  depends_on = [
    google_project_service.required_apis,
    google_secret_manager_secret_iam_member.app_sa_db_secret_accessor,
  ]
}

# Proactive weekly birthday scan (>= 30 days ahead) via Cloud Scheduler -> Pub/Sub -> Cloud Run.
resource "google_pubsub_topic" "proactive_birthday_scan" {
  name    = "${var.service_name}-proactive-scan"
  project = var.project_id

  depends_on = [google_project_service.required_apis]
}

resource "google_cloud_scheduler_job" "weekly_birthday_scan" {
  name        = "${var.service_name}-weekly-scan"
  description = "Triggers proactive >=30-day birthday scan and gift planning every Monday morning."
  schedule    = "0 9 * * 1"
  time_zone   = "UTC"
  region      = var.region
  project     = var.project_id

  pubsub_target {
    topic_name = google_pubsub_topic.proactive_birthday_scan.id
    data = base64encode(jsonencode({
      prompt = "Run proactive birthday scan for friends whose birthdays are 30 to 60 days ahead and prepare gift recommendations."
    }))
  }

  depends_on = [google_project_service.required_apis]
}
