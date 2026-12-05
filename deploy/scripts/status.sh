#!/usr/bin/env bash
# What runs on the VM: VM state, deployed commit, notes engine, containers, memory, the last deploys.
source "$(dirname "$0")/common.sh"
STATUS=$(gcloud compute instances describe "$VM" --project "$PROJECT" --zone "$ZONE" --format='value(status)')
echo "VM $VM: $STATUS   site: $(site_url)"
echo; echo "bot servers (autoscaled):"
gcloud compute instance-groups managed list-instances liveminutes-launchers --project "$PROJECT" --zone "$ZONE" \
  --format="table(instance.basename(),status,currentAction)" 2>/dev/null || echo "  none"
echo "database: $(gcloud sql instances describe liveminutes-db --project "$PROJECT" --format='value(state,settings.tier)' 2>/dev/null)"
[ "$STATUS" = RUNNING ] || exit 0
on_vm '
echo "deployed commit: $(cat /mnt/data/state/deployed_commit 2>/dev/null || echo none)"
echo "health: $(curl -fsS -m 5 http://localhost:8776/health || echo FAILING)"
echo "notes: $(curl -fsS -m 5 http://localhost:8776/live/api/notes-engine || echo unknown)"
echo; docker ps --format "table {{.Names}}\t{{.Status}}"
echo; free -h | head -2
echo; echo "bots running on this VM: $(docker ps -q --filter label=attendee.type=ephemeral-bot | wc -l) (of 1)"
echo "bots waiting in the queue: $(docker exec attendee-redis-1 redis-cli --no-auth-warning -a "$(grep ^REDIS_PASSWORD= /mnt/data/app/repo/.env | cut -d= -f2-)" -n 5 LLEN bot_launcher_vm 2>/dev/null)"
echo; echo "scaler (last decisions):"; journalctl -t liveminutes-scaler --no-pager -n 5 -o cat 2>/dev/null || echo "  none"
echo; echo "last deploys:"; tail -5 /mnt/data/state/deploys.jsonl 2>/dev/null || echo "  none"
'
