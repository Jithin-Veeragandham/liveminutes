output "url" {
  value       = "https://${local.host}"
  description = "The site: organizer pages behind Google sign-in, participant links /m/<meeting>."
}

output "oauth_redirect_uri" {
  value       = "https://${local.host}/oauth2/callback"
  description = "Paste into the Google OAuth client's Authorized redirect URIs."
}

output "vm" {
  value = google_compute_instance.vm.name
}

output "zone" {
  value = var.zone
}

output "github_workload_identity_provider" {
  value       = google_iam_workload_identity_pool_provider.github.name
  description = "GitHub repo variable GCP_WORKLOAD_IDENTITY_PROVIDER."
}

output "github_service_account" {
  value       = google_service_account.deployer.email
  description = "GitHub repo variable GCP_SERVICE_ACCOUNT."
}

output "ip" {
  value       = google_compute_address.web.address
  description = "Point the domain's DNS A record here."
}
