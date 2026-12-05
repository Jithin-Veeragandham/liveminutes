#!/usr/bin/env bash
# Wake the app outside its hours (it sleeps every night: terraform/schedule.tf), and wait until the site answers.
#   deploy/scripts/wake.sh
# It stays up until the next scheduled sleep. To put it back to sleep early: deploy/scripts/vm.sh stop
source "$(dirname "$0")/common.sh"
gcloud compute instances start "$VM" --project "$PROJECT" --zone "$ZONE"
URL="$(site_url)"
echo "Waiting for $URL (about 2 min) ..."
for _ in $(seq 60); do
  if [ "$(curl -s --max-time 5 "$URL/health")" = ok ]; then echo "Up: $URL"; exit 0; fi
  sleep 5
done
echo "Not answering after 5 min: deploy/scripts/status.sh"; exit 1
