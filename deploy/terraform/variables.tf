variable "project_id" {
  type = string
}

variable "region" {
  type    = string
  default = "us-central1"
}

variable "zone" {
  type    = string
  default = "us-central1-a"
}

variable "machine_type" {
  type        = string
  default     = "e2-medium" # 2 vCPU, 4 GB: the Chrome bot needs ~2 GB, the rest ~0.8 GB
  description = "e2-micro (free tier, 1 GB) is too small for the meeting bot."
}

variable "data_disk_gb" {
  type    = number
  default = 30
}

variable "snapshot_days" {
  type    = number
  default = 7
}

variable "allowed_emails" {
  type        = list(string)
  description = "Google accounts that may sign in to the organizer pages. Kept in terraform.tfvars (gitignored) and Secret Manager, never in the repo."
}

variable "alert_email" {
  type        = string
  description = "Where uptime, memory and budget alerts go."
}

variable "github_repo" {
  type        = string
  default     = "Jithin-Veeragandham/liveminutes"
  description = "owner/name: the only repo whose GitHub Actions may deploy."
}

variable "billing_account" {
  type        = string
  default     = ""
  description = "Billing account id for the budget alert (gcloud billing accounts list). Empty: no budget."
}

variable "monthly_budget_usd" {
  type    = number
  default = 40
}

variable "domain" {
  type        = string
  default     = ""
  description = "The site's host name, e.g. liveminutes.duckdns.org. Its DNS A record must point at the static IP (terraform output ip). Empty: <ip>.sslip.io."
}

variable "db_tier" {
  type        = string
  default     = "db-f1-micro"
  description = "Cloud SQL machine (~$9/month). db-g1-small (~$26) if Attendee's database gets busy."
}

variable "launcher_machine_type" {
  type        = string
  default     = "e2-standard-2"
  description = "Bot server: 2 vCPUs, 8 GB = up to bots_per_launcher meeting bots (~2 GB each). Billed only while it runs."
}

variable "bots_per_launcher" {
  type    = number
  default = 2
}

variable "max_launchers" {
  type        = number
  default     = 3
  description = "The scaler never runs more bot servers than this (cost cap)."
}
