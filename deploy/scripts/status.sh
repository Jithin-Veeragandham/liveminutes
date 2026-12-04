#!/usr/bin/env bash
# What runs on the VM: VM state, deployed commit, notes engine, containers, memory, the last deploys.
source "$(dirname "$0")/common.sh"
STATUS=$(gcloud compute instances describe "$VM" --project "$PROJECT" --zone "$ZONE" --format='value(status)')
echo "VM $VM: $STATUS   site: $(site_url)"
[ "$STATUS" = RUNNING ] || exit 0
on_vm '
echo "deployed commit: $(cat /mnt/data/state/deployed_commit 2>/dev/null || echo none)"
echo "health: $(curl -fsS -m 5 http://localhost:8776/health || echo FAILING)"
echo "notes: $(curl -fsS -m 5 http://localhost:8776/live/api/notes-engine || echo unknown)"
echo; docker ps --format "table {{.Names}}\t{{.Status}}"
echo; free -h | head -2
echo; echo "last deploys:"; tail -5 /mnt/data/state/deploys.jsonl 2>/dev/null || echo "  none"
'
