#!/bin/bash
# Every minute (systemd timer from startup.sh): if the bridge's /health fails 3 times in a row, restart the stack.
# Docker already restarts a container that exits; this catches one that hangs.
STATE=/run/liveminutes-watchdog
[ -f /mnt/data/state/bootstrapped ] || exit 0
if curl -fsS -m 5 http://localhost:8776/health >/dev/null 2>&1; then
  echo 0 > $STATE
  exit 0
fi
n=$(( $(cat $STATE 2>/dev/null || echo 0) + 1 ))
echo $n > $STATE
logger -t liveminutes-watchdog "/health failed ($n in a row)"
if [ $n -ge 3 ]; then
  logger -t liveminutes-watchdog "restarting the stack"
  bash /mnt/data/app/repo/deploy/vm/up.sh --boot
  echo 0 > $STATE
fi
