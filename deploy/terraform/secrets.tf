# Secrets the VM reads at deploy time (deploy/vm/up.sh). API keys and the OAuth client are added by
# deploy/scripts/setup.sh with `gcloud secrets versions add`, so their values never enter Terraform state.
# The two random ones are made here.

locals {
  secrets_from_setup = ["gemini-api-key", "gemini-api-key-paid", "groq-api-key", "oauth-client-id", "oauth-client-secret"]
}

resource "google_secret_manager_secret" "from_setup" {
  for_each  = toset(local.secrets_from_setup)
  secret_id = "liveminutes-${each.value}"
  replication {
    auto {}
  }
  depends_on = [google_project_service.apis]
}

resource "random_password" "cookie" {
  length  = 32
  special = false # oauth2-proxy wants 16, 24 or 32 bytes
}

resource "random_password" "organizer_proxy" {
  length  = 48
  special = false
}

resource "google_secret_manager_secret" "generated" {
  for_each  = toset(["oauth-cookie-secret", "organizer-proxy-secret", "allowed-emails"])
  secret_id = "liveminutes-${each.value}"
  replication {
    auto {}
  }
  depends_on = [google_project_service.apis]
}

resource "google_secret_manager_secret_version" "cookie" {
  secret      = google_secret_manager_secret.generated["oauth-cookie-secret"].id
  secret_data = random_password.cookie.result
}

resource "google_secret_manager_secret_version" "organizer_proxy" {
  secret      = google_secret_manager_secret.generated["organizer-proxy-secret"].id
  secret_data = random_password.organizer_proxy.result
}

resource "google_secret_manager_secret_version" "allowed_emails" {
  secret      = google_secret_manager_secret.generated["allowed-emails"].id
  secret_data = "${join("\n", var.allowed_emails)}\n"
}

# The VM may read its own secrets, nothing else.
resource "google_secret_manager_secret_iam_member" "vm" {
  for_each  = merge(google_secret_manager_secret.from_setup, google_secret_manager_secret.generated)
  secret_id = each.value.id
  role      = "roles/secretmanager.secretAccessor"
  member    = "serviceAccount:${google_service_account.vm.email}"
}
