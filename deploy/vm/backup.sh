#!/bin/bash
# Every hour (systemd timer from startup.sh): copy the meeting folders to Cloud Storage (lm-transcripts-bucket).
# Mirrors deletions too: a meeting deleted on the VM (someone said no, or it was removed) is deleted from the backup,
# and its old versions expire after 7 days (deploy/terraform/scale.tf). Audio pieces (*.wav) are never copied.
set -euo pipefail
BUCKET=$(curl -fsS -H "Metadata-Flavor: Google" \
  "http://metadata.google.internal/computeMetadata/v1/instance/attributes/lm-transcripts-bucket")
SRC=/mnt/data/app/repo/1_ingestion/sessions
[ -d "$SRC" ] || exit 0
gcloud storage rsync --recursive --delete-unmatched-destination-objects --exclude='.*\.wav$' \
  "$SRC" "gs://$BUCKET/sessions" --quiet 2>&1 | tail -1
logger -t liveminutes-backup "sessions backed up to gs://$BUCKET/sessions"
