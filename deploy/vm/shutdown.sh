#!/bin/bash
# Runs when the main VM stops: the nightly sleep (terraform/schedule.tf), deploy/scripts/vm.sh stop, or a machine
# type change. (Not on a crash: then the "is down" alert stays on and emails, as it should.)
#  - removes the bot servers: the autoscaler runs on this VM, so nothing would remove them while it's off
#  - turns the "is down" alert off: stopping on purpose shouldn't email. startup.sh turns it back on.
# GCP gives a shutdown script ~90 s; both calls take a few seconds.
log() { echo "liveminutes-shutdown: $*"; logger -t liveminutes-shutdown "$*"; }
md() { curl -sf -H Metadata-Flavor:Google "http://metadata.google.internal/computeMetadata/v1/$1"; }

ZONE=$(md instance/zone | awk -F/ '{print $NF}')
gcloud compute instance-groups managed resize liveminutes-launchers --zone "$ZONE" --size=0 --quiet \
  && log "bot servers removed" || log "could not remove the bot servers"

ALERT=$(md instance/attributes/lm-down-alert)
TOKEN=$(md instance/service-accounts/default/token | python3 -c 'import json,sys; print(json.load(sys.stdin)["access_token"])')
[ -n "$ALERT" ] && curl -sf -X PATCH -H "Authorization: Bearer $TOKEN" -H "Content-Type: application/json" \
  "https://monitoring.googleapis.com/v3/$ALERT?updateMask=enabled" -d '{"enabled": false}' >/dev/null \
  && log "down alert off while stopped" || log "could not turn the down alert off"
