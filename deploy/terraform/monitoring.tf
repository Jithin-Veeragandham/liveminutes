# Uptime check + alerts (email), and a budget alert. All within the free tier of Cloud Monitoring.

resource "google_monitoring_notification_channel" "email" {
  display_name = "LiveMinutes alerts"
  type         = "email"
  labels       = { email_address = var.alert_email }
  depends_on   = [google_project_service.apis]
}

# https://<host>/health answers "ok" when Caddy and the bridge are up (deploy/vm/Caddyfile).
resource "google_monitoring_uptime_check_config" "health" {
  display_name = "LiveMinutes /health"
  timeout      = "10s"
  period       = "300s"
  http_check {
    path         = "/health"
    port         = 443
    use_ssl      = true
    validate_ssl = true
  }
  monitored_resource {
    type   = "uptime_url"
    labels = { project_id = var.project_id, host = local.host }
  }
  content_matchers {
    content = "ok"
  }
  lifecycle {
    create_before_destroy = true # a new host makes a new check; the alert must move to it before the old one goes
  }
}

resource "google_monitoring_alert_policy" "down" {
  display_name          = "LiveMinutes is down"
  combiner              = "OR"
  notification_channels = [google_monitoring_notification_channel.email.id]
  conditions {
    display_name = "/health failing"
    condition_threshold {
      filter          = "metric.type=\"monitoring.googleapis.com/uptime_check/check_passed\" AND resource.type=\"uptime_url\" AND metric.label.check_id=\"${google_monitoring_uptime_check_config.health.uptime_check_id}\""
      comparison      = "COMPARISON_GT"
      threshold_value = 1
      duration        = "600s"
      aggregations {
        alignment_period     = "1200s"
        per_series_aligner   = "ALIGN_NEXT_OLDER"
        cross_series_reducer = "REDUCE_COUNT_FALSE"
        group_by_fields      = ["resource.label.host"]
      }
      trigger {
        count = 1
      }
    }
  }
  lifecycle {
    ignore_changes = [enabled] # the VM turns it off while it sleeps on purpose (deploy/vm/shutdown.sh)
  }
  documentation {
    content = "https://${local.host}/health is failing. Check: deploy/scripts/status.sh, then Logs Explorer (deploy/README.md, Logs)."
  }
}

# Memory (Ops Agent): the Chrome bot is the big user; over 85% for 5 min means meetings may start failing.
resource "google_monitoring_alert_policy" "memory" {
  display_name          = "LiveMinutes VM memory high"
  combiner              = "OR"
  notification_channels = [google_monitoring_notification_channel.email.id]
  conditions {
    display_name = "memory used > 85%"
    condition_threshold {
      filter          = "metric.type=\"agent.googleapis.com/memory/percent_used\" AND resource.type=\"gce_instance\" AND metric.label.state=\"used\""
      comparison      = "COMPARISON_GT"
      threshold_value = 85
      duration        = "300s"
      aggregations {
        alignment_period   = "60s"
        per_series_aligner = "ALIGN_MEAN"
      }
    }
  }
  depends_on = [google_project_service.apis]
}

# Live-notes errors (Gemini quota, network) in the bridge's logs, as a metric: shows on the dashboard and can be
# alerted on. The rollback when they keep coming: deploy/scripts/notes_engine.sh baseline.
resource "google_logging_metric" "notes_errors" {
  name   = "liveminutes/notes_errors"
  filter = "jsonPayload.container.name=\"/attendee-liveminutes-bridge-1\" AND (jsonPayload.message=~\"notes: \" OR jsonPayload.message=~\"429\")"
  metric_descriptor {
    metric_kind = "DELTA"
    value_type  = "INT64"
  }
  depends_on = [google_project_service.apis]
}

resource "google_billing_budget" "monthly" {
  count           = var.billing_account == "" ? 0 : 1
  billing_account = var.billing_account
  display_name    = "LiveMinutes monthly"
  budget_filter {
    projects = ["projects/${data.google_project.this.number}"]
  }
  amount {
    specified_amount {
      currency_code = "USD"
      units         = tostring(var.monthly_budget_usd)
    }
  }
  threshold_rules {
    threshold_percent = 0.5
  }
  threshold_rules {
    threshold_percent = 1.0
  }
  all_updates_rule {
    monitoring_notification_channels = [google_monitoring_notification_channel.email.id]
    disable_default_iam_recipients   = false
  }
}

data "google_project" "this" {}

# The live notes fell back to the deterministic baseline: by hand (deploy/scripts/notes_engine.sh, Actions -> Notes
# engine) or by the drift check's alarm (monitoring/drift_cusum.py --act). The bridge logs
# "live notes engine: baseline (...), switched by ..., reason: ..."; this emails it (MONITORING.md, "Trigger").
resource "google_monitoring_alert_policy" "fallback" {
  display_name          = "LiveMinutes notes fell back to the baseline"
  combiner              = "OR"
  notification_channels = [google_monitoring_notification_channel.email.id]
  conditions {
    display_name = "live notes engine: baseline"
    condition_matched_log {
      filter = join(" AND ", [
        "resource.type=\"gce_instance\"",
        "jsonPayload.container.name=\"/attendee-liveminutes-bridge-1\"",
        "jsonPayload.message:\"live notes engine: baseline\"",
        "jsonPayload.message:\"reason:\"", # a switch, not the bridge starting up on the saved engine
      ])
      label_extractors = {
        reason = "REGEXP_EXTRACT(jsonPayload.message, \"reason: (.*)\")"
      }
    }
  }
  alert_strategy {
    notification_rate_limit {
      period = "300s"
    }
    auto_close = "1800s"
  }
  documentation {
    content   = "The live notes switched from Gemini to the deterministic baseline (TextRank + rules). Reason: $${log.extracted_label.reason}. Meetings keep running; their notes now come from the baseline. Next (MONITORING.md, Trigger): re-run the test evals to tell a model change from unusual meetings, then re-tune the prompt, pin another model or roll back. Back to Gemini: deploy/scripts/notes_engine.sh llm."
    mime_type = "text/markdown"
  }
  depends_on = [google_project_service.apis]
}
