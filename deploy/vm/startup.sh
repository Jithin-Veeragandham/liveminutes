#!/bin/bash
# Runs as root on every boot of the VM (Terraform: metadata_startup_script). Idempotent.
#  1. mounts the data disk at /mnt/data (formats it the first time): docker, the app, transcripts, certificates
#  2. installs Docker (data on the data disk, logs to Cloud Logging) and the Ops Agent (memory/disk metrics)
#  3. installs the watchdog (restarts the stack when /health fails 3 minutes in a row) and the bot-server autoscaler
#     (scaler.py)
#  4. starts the app if it was deployed before (deploy/vm/up.sh --boot)
set -euo pipefail
DATA=/mnt/data
DEV=/dev/disk/by-id/google-data
log() { echo "liveminutes-startup: $*"; logger -t liveminutes-startup "$*"; }

# ---- 1. data disk ----
mkdir -p $DATA
blkid $DEV >/dev/null 2>&1 || { log "formatting the data disk"; mkfs.ext4 -F -m 0 -E lazy_itable_init=0,discard $DEV; }
mountpoint -q $DATA || mount -o discard,defaults $DEV $DATA
grep -q "google-data" /etc/fstab || echo "$DEV $DATA ext4 discard,defaults,nofail 0 2" >> /etc/fstab
mkdir -p $DATA/state $DATA/app $DATA/caddy
if [ ! -f $DATA/swapfile ]; then   # 2 GB swap: a cushion for the Chrome bot's peaks on a 4 GB VM
  fallocate -l 2G $DATA/swapfile && chmod 600 $DATA/swapfile && mkswap $DATA/swapfile >/dev/null
fi
swapon --show | grep -q $DATA/swapfile || swapon $DATA/swapfile

# ---- 2. Docker + Ops Agent ----
mkdir -p /etc/docker
cat > /etc/docker/daemon.json <<'EOF'
{"data-root": "/mnt/data/docker", "log-driver": "gcplogs", "log-opts": {"gcp-meta-name": "liveminutes"},
 "features": {"containerd-snapshotter": false}}
EOF
if ! command -v docker >/dev/null; then
  log "installing docker"
  apt-get update -qq
  apt-get install -y -qq ca-certificates curl gnupg rsync git jq >/dev/null
  install -m 0755 -d /etc/apt/keyrings
  curl -fsSL https://download.docker.com/linux/debian/gpg -o /etc/apt/keyrings/docker.asc
  echo "deb [arch=$(dpkg --print-architecture) signed-by=/etc/apt/keyrings/docker.asc] https://download.docker.com/linux/debian $(. /etc/os-release && echo "$VERSION_CODENAME") stable" \
    > /etc/apt/sources.list.d/docker.list
  apt-get update -qq
  apt-get install -y -qq docker-ce docker-ce-cli containerd.io docker-buildx-plugin docker-compose-plugin >/dev/null
fi
# Docker 29 keeps images in containerd's store (/var/lib/containerd, on the small boot disk) unless the classic
# store is chosen above; then everything is under data-root on the data disk. Restart if the setting changed.
if ! docker info --format '{{.DockerRootDir}}' 2>/dev/null | grep -q /mnt/data/docker \
   || docker info 2>/dev/null | grep -q "io.containerd.snapshotter"; then
  systemctl restart docker
  rm -rf /var/lib/containerd/io.containerd.snapshotter.v1.overlayfs /var/lib/containerd/io.containerd.content.v1.content
  systemctl restart containerd docker
fi
systemctl enable --now docker
if ! systemctl is-active --quiet google-cloud-ops-agent; then
  log "installing the ops agent"
  curl -fsSL https://dl.google.com/cloudagents/add-google-cloud-ops-agent-repo.sh -o /tmp/ops.sh
  bash /tmp/ops.sh --also-install >/dev/null
fi

# ---- 3. watchdog ----
cat > /etc/systemd/system/liveminutes-watchdog.service <<'EOF'
[Unit]
Description=LiveMinutes watchdog: restart the stack when /health keeps failing
[Service]
Type=oneshot
ExecStart=/bin/bash /mnt/data/app/repo/deploy/vm/watchdog.sh
EOF
cat > /etc/systemd/system/liveminutes-watchdog.timer <<'EOF'
[Unit]
Description=Run the LiveMinutes watchdog every minute
[Timer]
OnBootSec=10min
OnUnitActiveSec=1min
[Install]
WantedBy=timers.target
EOF
systemctl daemon-reload
systemctl enable --now liveminutes-watchdog.timer

# ---- 3b. bot-server autoscaler ----
cat > /etc/systemd/system/liveminutes-scaler.service <<'EOF'
[Unit]
Description=LiveMinutes bot-server autoscaler (deploy/vm/scaler.py)
After=docker.service
[Service]
ExecStart=/usr/bin/python3 /mnt/data/app/repo/deploy/vm/scaler.py --loop
Restart=always
RestartSec=20
[Install]
WantedBy=multi-user.target
EOF
systemctl disable --now liveminutes-backup.timer 2>/dev/null || true   # removed: no transcript backup
rm -f /etc/systemd/system/liveminutes-backup.*
systemctl daemon-reload
[ -f $DATA/app/repo/deploy/vm/scaler.py ] && systemctl enable --now liveminutes-scaler.service || true

# ---- 3c. the "is down" alert: back on (shutdown.sh turns it off when the VM stops on purpose) ----
md() { curl -sf -H Metadata-Flavor:Google "http://metadata.google.internal/computeMetadata/v1/$1"; }
ALERT=$(md instance/attributes/lm-down-alert || true)
if [ -n "$ALERT" ]; then
  TOKEN=$(md instance/service-accounts/default/token | python3 -c 'import json,sys; print(json.load(sys.stdin)["access_token"])')
  curl -sf -X PATCH -H "Authorization: Bearer $TOKEN" -H "Content-Type: application/json" \
    "https://monitoring.googleapis.com/v3/$ALERT?updateMask=enabled" -d '{"enabled": true}' >/dev/null \
    && log "down alert on" || log "could not turn the down alert on"
fi

# ---- 4. the app ----
if [ -f $DATA/app/repo/deploy/vm/up.sh ]; then
  log "starting the app"
  bash $DATA/app/repo/deploy/vm/up.sh --boot || log "up.sh failed: see journalctl -t liveminutes-up"
else
  log "no app yet: run deploy/scripts/deploy.sh"
fi
