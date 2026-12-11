variable "project_id" {
  description = "Google Cloud project ID for deploying GiftScout."
  type        = string
}

variable "region" {
  description = "Google Cloud region for Cloud Run, Artifact Registry, and Cloud Scheduler."
  type        = string
  default     = "us-central1"
}

variable "service_name" {
  description = "Cloud Run service and resource prefix."
  type        = string
  default     = "birthday-gift-concierge"
}

variable "container_image" {
  description = "Fully qualified Artifact Registry image URI deployed to Cloud Run."
  type        = string
  default     = "us-central1-docker.pkg.dev/example-project/gift-scout/birthday-gift-concierge:latest"
}

variable "fast_model" {
  description = "Non-deprecated Gemini 4 fast workhorse model ID."
  type        = string
  default     = "gemini-4-hydrogen"
}

variable "balanced_model" {
  description = "Non-deprecated Gemini 4 balanced model ID."
  type        = string
  default     = "gemini-4-neon"
}

variable "reasoning_model" {
  description = "Non-deprecated Gemini 4 frontier reasoning model ID."
  type        = string
  default     = "gemini-4-carbon"
}

variable "embedding_model" {
  description = "Non-deprecated Vertex AI embedding model ID."
  type        = string
  default     = "gemini-embedding-001"
}

variable "min_lead_days" {
  description = "Minimum lead-time days ahead to trigger proactive birthday gift planning."
  type        = number
  default     = 30
}

variable "default_budget_usd" {
  description = "Default maximum gift budget per friend in USD."
  type        = number
  default     = 150
}

variable "enable_cloud_dlp" {
  description = "Enable Google Cloud DLP (Sensitive Data Protection) in logs and memory pipelines."
  type        = bool
  default     = true
}

variable "github_repository" {
  description = "GitHub repository (owner/repo) allowed to deploy via Workload Identity Federation."
  type        = string
  default     = "example-user/birthday-gift-concierge"
}
