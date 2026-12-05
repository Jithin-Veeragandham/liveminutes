# Production state off the VM + autoscaled bot servers.
#
#   Cloud SQL (Postgres)   Attendee's database: managed, daily backups, private IP only
#   Artifact Registry      the Attendee image the bot servers run (pushed by deploy/vm/up.sh)
#   Cloud Storage          transcripts backed up every hour from the VM (deploy/vm/backup.sh)
#   bot servers            a managed instance group of launcher VMs (deploy/vm/launcher.sh), each running up to
#                          var.bots_per_launcher meeting bots. Sized by deploy/vm/scaler.py on the main VM, which keeps
#                          one free bot slot ready and never removes a server with a meeting running on it.

locals {
  scale_apis = ["sqladmin.googleapis.com", "servicenetworking.googleapis.com", "artifactregistry.googleapis.com",
  "storage.googleapis.com"]
}

resource "google_project_service" "scale_apis" {
  for_each           = toset(local.scale_apis)
  service            = each.value
  disable_on_destroy = false
}

# ================= Cloud SQL =================

resource "google_compute_global_address" "sql_private" {
  name          = "liveminutes-sql-private"
  purpose       = "VPC_PEERING"
  address_type  = "INTERNAL"
  prefix_length = 20
  network       = "projects/${var.project_id}/global/networks/default"
  depends_on    = [google_project_service.scale_apis]
}

resource "google_service_networking_connection" "sql" {
  network                 = "projects/${var.project_id}/global/networks/default"
  service                 = "servicenetworking.googleapis.com"
  reserved_peering_ranges = [google_compute_global_address.sql_private.name]
}

resource "google_sql_database_instance" "db" {
  name             = "liveminutes-db"
  database_version = "POSTGRES_15"
  region           = var.region
  settings {
    tier              = var.db_tier
    edition           = "ENTERPRISE"
    disk_type         = "PD_SSD"
    disk_size         = 10
    disk_autoresize   = true
    availability_type = "ZONAL"
    ip_configuration {
      ipv4_enabled    = false # private IP only: reachable from our VMs, not the internet
      private_network = "projects/${var.project_id}/global/networks/default"
    }
    backup_configuration {
      enabled    = true
      start_time = "09:00" # UTC
      backup_retention_settings {
        retained_backups = 7
      }
    }
    maintenance_window {
      day  = 7
      hour = 10
    }
  }
  deletion_protection = true
  depends_on          = [google_service_networking_connection.sql]
}

resource "google_sql_database" "attendee" {
  name     = "attendee"
  instance = google_sql_database_instance.db.name
}

resource "random_password" "db" {
  length  = 32
  special = false
}

resource "google_sql_user" "attendee" {
  name     = "attendee"
  instance = google_sql_database_instance.db.name
  password = random_password.db.result
}

# ================= image registry + transcript backups =================

resource "google_artifact_registry_repository" "images" {
  repository_id = "liveminutes"
  location      = var.region
  format        = "DOCKER"
  cleanup_policies {
    id     = "keep-recent"
    action = "KEEP"
    most_recent_versions {
      keep_count = 3
    }
  }
  cleanup_policies {
    id     = "delete-old"
    action = "DELETE"
    condition {
      older_than = "2592000s" # 30 days, except the 3 most recent
    }
  }
  depends_on = [google_project_service.scale_apis]
}

resource "google_storage_bucket" "transcripts" {
  name                        = "${var.project_id}-liveminutes-transcripts"
  location                    = var.region
  uniform_bucket_level_access = true
  public_access_prevention    = "enforced"
  versioning {
    enabled = true
  }
  lifecycle_rule {
    condition {
      days_since_noncurrent_time = 7 # a deleted or replaced file's old copy is gone after a week
    }
    action {
      type = "Delete"
    }
  }
  depends_on = [google_project_service.scale_apis]
}

# ================= secrets for the bot servers =================

resource "random_password" "redis" {
  length  = 32
  special = false
}

resource "google_secret_manager_secret" "scale" {
  for_each  = toset(["db-password", "redis-password", "attendee-env", "bridge-ca-bundle"])
  secret_id = "liveminutes-${each.value}"
  replication {
    auto {}
  }
  depends_on = [google_project_service.apis]
}

resource "google_secret_manager_secret_version" "db" {
  secret      = google_secret_manager_secret.scale["db-password"].id
  secret_data = random_password.db.result
}

resource "google_secret_manager_secret_version" "redis" {
  secret      = google_secret_manager_secret.scale["redis-password"].id
  secret_data = random_password.redis.result
}

# attendee-env (Attendee's own keys) and bridge-ca-bundle (our CA certificate, which signed the bridge's) are written by
# deploy/vm/up.sh on the main VM, which made them.
resource "google_secret_manager_secret_iam_member" "vm_scale_read" {
  for_each  = google_secret_manager_secret.scale
  secret_id = each.value.id
  role      = "roles/secretmanager.secretAccessor"
  member    = "serviceAccount:${google_service_account.vm.email}"
}

resource "google_secret_manager_secret_iam_member" "vm_scale_write" {
  for_each  = toset(["attendee-env", "bridge-ca-bundle"])
  secret_id = google_secret_manager_secret.scale[each.value].id
  role      = "roles/secretmanager.secretVersionAdder"
  member    = "serviceAccount:${google_service_account.vm.email}"
}

# ================= the bot servers =================

resource "google_service_account" "launcher" {
  account_id   = "liveminutes-launcher"
  display_name = "LiveMinutes bot server (logs, metrics, image, its secrets)"
  depends_on   = [google_project_service.apis]
}

resource "google_project_iam_member" "launcher" {
  for_each = toset(["roles/logging.logWriter", "roles/monitoring.metricWriter"])
  project  = var.project_id
  role     = each.value
  member   = "serviceAccount:${google_service_account.launcher.email}"
}

resource "google_artifact_registry_repository_iam_member" "launcher_pull" {
  location   = google_artifact_registry_repository.images.location
  repository = google_artifact_registry_repository.images.name
  role       = "roles/artifactregistry.reader"
  member     = "serviceAccount:${google_service_account.launcher.email}"
}

resource "google_secret_manager_secret_iam_member" "launcher" {
  for_each  = google_secret_manager_secret.scale
  secret_id = each.value.id
  role      = "roles/secretmanager.secretAccessor"
  member    = "serviceAccount:${google_service_account.launcher.email}"
}

resource "google_compute_instance_template" "launcher" {
  name_prefix  = "liveminutes-launcher-"
  machine_type = var.launcher_machine_type
  tags         = ["liveminutes-launcher"]

  disk {
    source_image = "cos-cloud/cos-stable" # Container-Optimized OS: Docker built in, boots fast
    disk_size_gb = 30
    disk_type    = "pd-balanced"
    boot         = true
    auto_delete  = true
  }

  network_interface {
    network = "default"
    access_config {} # an ephemeral public IP: the bots join Meet / Teams on the internet. No inbound rule allows anything.
  }

  metadata = {
    startup-script            = file("${path.module}/../vm/launcher.sh")
    google-logging-enabled    = "true" # container logs -> Cloud Logging
    google-monitoring-enabled = "true"
    lm-control-host           = "${google_compute_instance.vm.name}.${var.zone}.c.${var.project_id}.internal"
    lm-image                  = "${var.region}-docker.pkg.dev/${var.project_id}/liveminutes/attendee:latest"
    lm-bots-per-launcher      = tostring(var.bots_per_launcher)
    lm-db-host                = google_sql_database_instance.db.private_ip_address
  }

  service_account {
    email  = google_service_account.launcher.email
    scopes = ["cloud-platform"]
  }

  scheduling {
    automatic_restart   = true
    on_host_maintenance = "MIGRATE"
  }

  lifecycle {
    create_before_destroy = true
  }
}

resource "google_compute_instance_group_manager" "launchers" {
  name               = "liveminutes-launchers"
  base_instance_name = "liveminutes-launcher"
  zone               = var.zone
  target_size        = 0 # the scaler sets it (deploy/vm/scaler.py)
  version {
    instance_template = google_compute_instance_template.launcher.id
  }
  update_policy {
    type                  = "OPPORTUNISTIC" # a new template applies to new servers; running meetings are never restarted
    minimal_action        = "REPLACE"
    max_surge_fixed       = 1
    max_unavailable_fixed = 0
  }
  lifecycle {
    ignore_changes = [target_size]
  }
}

# The bot servers reach the main VM's Redis (6379) and bridge (8775 audio, 8776 webhooks) inside the network.
# (GCP's default-allow-internal rule covers this too; this rule keeps it explicit if that one is removed.)
resource "google_compute_firewall" "launchers_to_main" {
  name        = "liveminutes-launchers-to-main"
  network     = "default"
  source_tags = ["liveminutes-launcher"]
  target_tags = ["liveminutes"]
  allow {
    protocol = "tcp"
    ports    = ["6379", "8775", "8776"]
  }
}

# ================= what the main VM needs for this =================

resource "google_project_iam_member" "vm_scaler" {
  for_each = toset(["roles/compute.instanceAdmin.v1"]) # resize the bot server group, remove an idle server
  project  = var.project_id
  role     = each.value
  member   = "serviceAccount:${google_service_account.vm.email}"
}

resource "google_service_account_iam_member" "vm_acts_as_launcher" {
  service_account_id = google_service_account.launcher.name
  role               = "roles/iam.serviceAccountUser"
  member             = "serviceAccount:${google_service_account.vm.email}"
}

resource "google_artifact_registry_repository_iam_member" "vm_push" {
  location   = google_artifact_registry_repository.images.location
  repository = google_artifact_registry_repository.images.name
  role       = "roles/artifactregistry.writer"
  member     = "serviceAccount:${google_service_account.vm.email}"
}

resource "google_storage_bucket_iam_member" "vm_backup" {
  bucket = google_storage_bucket.transcripts.name
  role   = "roles/storage.objectAdmin"
  member = "serviceAccount:${google_service_account.vm.email}"
}
