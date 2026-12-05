# LiveMinutes on GCP: one VM running the same docker compose stack as a laptop, behind Caddy (HTTPS) and
# oauth2-proxy (Google sign-in). Everything the cloud side needs is here; see deploy/README.md.

terraform {
  required_version = ">= 1.6"
  required_providers {
    google = { source = "hashicorp/google", version = "~> 6.0" }
    random = { source = "hashicorp/random", version = "~> 3.6" }
  }
  # State lives in a GCS bucket made by deploy/scripts/setup.sh (terraform init -backend-config=bucket=...).
  backend "gcs" {
    prefix = "liveminutes"
  }
}

provider "google" {
  project               = var.project_id
  region                = var.region
  zone                  = var.zone
  billing_project       = var.project_id # the budget API needs a quota project with user credentials
  user_project_override = true
}

locals {
  # The site's name: var.domain (its DNS A record must point at the static IP), else a free sslip.io name for the IP.
  host = var.domain != "" ? var.domain : "${replace(google_compute_address.web.address, ".", "-")}.sslip.io"
  apis = ["compute.googleapis.com", "iap.googleapis.com", "secretmanager.googleapis.com",
    "monitoring.googleapis.com", "logging.googleapis.com", "iam.googleapis.com", "iamcredentials.googleapis.com",
  "sts.googleapis.com", "cloudresourcemanager.googleapis.com", "billingbudgets.googleapis.com", "oslogin.googleapis.com"]
}

resource "google_project_service" "apis" {
  for_each           = toset(local.apis)
  service            = each.value
  disable_on_destroy = false
}

# ================= network =================

resource "google_compute_address" "web" {
  name       = "liveminutes-ip"
  depends_on = [google_project_service.apis]
}

resource "google_compute_firewall" "web" {
  name          = "liveminutes-allow-web"
  network       = "default"
  source_ranges = ["0.0.0.0/0"]
  target_tags   = ["liveminutes"]
  allow {
    protocol = "tcp"
    ports    = ["80", "443"] # Caddy: HTTPS + the Let's Encrypt challenge. Nothing else is open to the internet.
  }
  depends_on = [google_project_service.apis]
}

resource "google_compute_firewall" "iap_ssh" {
  name          = "liveminutes-allow-iap-ssh"
  network       = "default"
  source_ranges = ["35.235.240.0/20"] # Google's IAP range only: SSH works through `gcloud compute ssh --tunnel-through-iap`
  target_tags   = ["liveminutes"]
  allow {
    protocol = "tcp"
    ports    = ["22"]
  }
  depends_on = [google_project_service.apis]
}

# ================= the VM =================

resource "google_service_account" "vm" {
  account_id   = "liveminutes-vm"
  display_name = "LiveMinutes VM (logs, metrics, its secrets)"
  depends_on   = [google_project_service.apis]
}

resource "google_project_iam_member" "vm" {
  for_each = toset(["roles/logging.logWriter", "roles/monitoring.metricWriter"])
  project  = var.project_id
  role     = each.value
  member   = "serviceAccount:${google_service_account.vm.email}"
}

# The data disk: docker (images, postgres, redis), the app, transcripts, certificates. Kept when the VM is
# recreated; snapshotted every day.
resource "google_compute_disk" "data" {
  name       = "liveminutes-data"
  type       = "pd-standard"
  size       = var.data_disk_gb
  depends_on = [google_project_service.apis]
  lifecycle {
    prevent_destroy = true
  }
}

resource "google_compute_resource_policy" "daily_snapshot" {
  name = "liveminutes-daily-snapshot"
  snapshot_schedule_policy {
    schedule {
      daily_schedule {
        days_in_cycle = 1
        start_time    = "08:00" # UTC, ~midnight Pacific
      }
    }
    retention_policy {
      max_retention_days    = var.snapshot_days
      on_source_disk_delete = "KEEP_AUTO_SNAPSHOTS"
    }
  }
  depends_on = [google_project_service.apis]
}

resource "google_compute_disk_resource_policy_attachment" "data" {
  name = google_compute_resource_policy.daily_snapshot.name
  disk = google_compute_disk.data.name
}

resource "google_compute_instance" "vm" {
  name         = "liveminutes"
  machine_type = var.machine_type
  tags         = ["liveminutes"]

  boot_disk {
    initialize_params {
      image = "debian-cloud/debian-12"
      size  = 20
      type  = "pd-standard"
    }
  }

  attached_disk {
    source      = google_compute_disk.data.id
    device_name = "data"
  }

  network_interface {
    network = "default"
    access_config {
      nat_ip = google_compute_address.web.address
    }
  }

  metadata = {
    enable-oslogin        = "TRUE"
    lm-host               = local.host
    lm-db-host            = google_sql_database_instance.db.private_ip_address
    lm-region             = var.region
    lm-max-launchers      = tostring(var.max_launchers)
    lm-bots-per-launcher  = tostring(var.bots_per_launcher)
    lm-transcripts-bucket = google_storage_bucket.transcripts.name
    startup-script        = file("${path.module}/../vm/startup.sh") # in metadata (not metadata_startup_script): updates without recreating the VM
  }

  service_account {
    email  = google_service_account.vm.email
    scopes = ["cloud-platform"]
  }

  scheduling {
    automatic_restart   = true # GCP restarts it after a host failure
    on_host_maintenance = "MIGRATE"
  }

  allow_stopping_for_update = true
  depends_on                = [google_project_iam_member.vm]
}
