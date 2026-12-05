# Nightly sleep: the main VM stops at var.sleep_cron and starts at var.wake_cron (time zone var.schedule_time_zone),
# done by GCP itself (an instance schedule). Wake it any time: deploy/scripts/wake.sh, or Actions -> Ops -> wake.
# While it sleeps: its shutdown script (deploy/vm/shutdown.sh) removes the bot servers and turns the "is down" alert
# off, so stopping on purpose sends no email; startup.sh turns the alert back on.
# Data, the IP and Cloud SQL stay (Cloud SQL keeps running: it's small and the bot servers' state lives there).

resource "google_compute_resource_policy" "schedule" {
  count  = var.schedule_enabled ? 1 : 0
  name   = "liveminutes-sleep"
  region = var.region
  instance_schedule_policy {
    vm_stop_schedule {
      schedule = var.sleep_cron
    }
    vm_start_schedule {
      schedule = var.wake_cron
    }
    time_zone = var.schedule_time_zone
  }
}

# GCP's Compute Engine service agent starts and stops the VM for the schedule.
resource "google_project_iam_member" "schedule_agent" {
  count   = var.schedule_enabled ? 1 : 0
  project = var.project_id
  role    = "roles/compute.instanceAdmin.v1"
  member  = "serviceAccount:service-${data.google_project.this.number}@compute-system.iam.gserviceaccount.com"
}

# The VM turns the "is down" alert off while it sleeps on purpose, and back on when it starts.
resource "google_project_iam_member" "vm_alert_toggle" {
  project = var.project_id
  role    = "roles/monitoring.alertPolicyEditor"
  member  = "serviceAccount:${google_service_account.vm.email}"
}
