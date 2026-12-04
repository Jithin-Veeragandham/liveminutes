#!/usr/bin/env bash
# Stop the VM when nobody needs it (saves ~$24/month of credit; the disk, data and IP stay), start it again.
#   deploy/scripts/vm.sh stop | start
# On start the app comes back by itself (startup.sh), with the same code and notes engine; takes ~2 min.
source "$(dirname "$0")/common.sh"
case "${1:-}" in
  stop|start) gcloud compute instances "$1" "$VM" --project "$PROJECT" --zone "$ZONE" ;;
  *) echo "usage: $0 stop|start"; exit 2 ;;
esac
