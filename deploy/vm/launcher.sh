#!/bin/bash
# A bot server (Container-Optimized OS), every boot. Terraform: google_compute_instance_template.launcher.
#  1. pulls the Attendee image from Artifact Registry and unpacks its code (the bots mount it, as Attendee expects)
#  2. writes the settings from Secret Manager: database (Cloud SQL), Redis on the main VM, Attendee's keys, and the
#     certificate authority that the bridge's certificate is signed by (the bots stream audio to it over wss://)
#  3. runs Attendee's bot launcher: it takes bots from the bot_launcher_vm queue and runs each in its own container,
#     at most lm-bots-per-launcher at once
#  4. reports every 15 s how many bots run here (Redis key lm:launcher:<name>), which deploy/vm/scaler.py reads
set -euo pipefail
export HOME=/var/lib/lm
mkdir -p "$HOME"
log() { echo "launcher: $*"; logger -t liveminutes-launcher "$*" || true; }
meta() { curl -fsS -H "Metadata-Flavor: Google" "http://metadata.google.internal/computeMetadata/v1/$1"; }
attr() { meta "instance/attributes/$1"; }
token() { meta "instance/service-accounts/default/token" | sed -E 's/.*"access_token":"([^"]+)".*/\1/'; }
PROJECT=$(meta project/project-id)
NAME=$(meta instance/name)
secret() {
  curl -fsS -H "Authorization: Bearer $(token)" \
    "https://secretmanager.googleapis.com/v1/projects/$PROJECT/secrets/liveminutes-$1/versions/latest:access" \
    | tr -d '\n ' | sed -E 's/.*"data":"([^"]+)".*/\1/' | base64 -d
}

IMG=$(attr lm-image)
CONTROL=$(attr lm-control-host)
CAP=$(attr lm-bots-per-launcher)
DB_HOST=$(attr lm-db-host)
CODE=$HOME/attendee

# ---- 1. image + code ----
docker-credential-gcr configure-docker --registries="${IMG%%/*}" >/dev/null
for i in 1 2 3 4 5; do docker pull -q "$IMG" && break; log "pull failed, retrying"; sleep 10; done
IMAGE_ID=$(docker image inspect -f '{{.Id}}' "$IMG")
if [ "$(cat "$HOME/code_image" 2>/dev/null)" != "$IMAGE_ID" ]; then
  rm -rf "$CODE"
  cid=$(docker create "$IMG")
  docker cp "$cid:/attendee" "$CODE"
  docker rm "$cid" >/dev/null
  echo "$IMAGE_ID" > "$HOME/code_image"
fi

# ---- 2. settings ----
secret attendee-env > "$CODE/.env"
mkdir -p "$CODE/local-ca"
# The bots trust the system CAs (for Meet, Teams, ...) plus ours, which signed the bridge's certificate.
docker run --rm --entrypoint cat "$IMG" /etc/ssl/certs/ca-certificates.crt > "$CODE/local-ca/ca-bundle.pem"
secret bridge-ca-bundle >> "$CODE/local-ca/ca-bundle.pem"
umask 077
cat > "$HOME/worker.env" <<EOF
DJANGO_SETTINGS_MODULE=attendee.settings.liveminutes_cloud
POSTGRES_HOST=$DB_HOST
POSTGRES_DB=attendee
POSTGRES_USER=attendee
POSTGRES_PASSWORD=$(secret db-password)
REDIS_URL=redis://:$(secret redis-password)@$CONTROL:6379/5
ENABLE_CHROME_SANDBOX=false
HOME=/home/app
LAUNCH_BOT_METHOD=docker-compose-multi-host
BOT_CONTAINER_IMAGE=$IMG
BOT_HOST_CODE_PATH=$CODE
BOT_MAX_SIMULTANEOUS_BOTS=$CAP
BOT_MEMORY_LIMIT=2g
ENABLE_BOT_WEBSOCKET_PORT_SELECTION_BY_OS=true
SSL_CERT_FILE=/attendee/local-ca/ca-bundle.pem
EOF
umask 022
chmod -R a+rX "$CODE"

# ---- 3. the launcher ----
docker rm -f launcher >/dev/null 2>&1 || true
docker run -d --name launcher --restart unless-stopped --network host --user root --entrypoint "" \
  -v /var/run/docker.sock:/var/run/docker.sock -v "$CODE:/attendee" --env-file "$HOME/worker.env" \
  "$IMG" celery -A attendee worker -Q bot_launcher_vm --concurrency 1 -n "launcher@$NAME" -l INFO >/dev/null
log "launcher running: up to $CAP bots, main VM $CONTROL"

# ---- warm-up: Chrome starts in ~28 s from a cold disk cache, ~2 s warm. Load it (and the bots' code) once now,
# before the first meeting lands here. In the background. ----
( docker run --rm --entrypoint "" "$IMG" sh -c \
    '/usr/bin/google-chrome --headless=new --no-sandbox --disable-gpu --dump-dom about:blank >/dev/null 2>&1;
     python -c "import django, selenium, numpy, redis, websockets" >/dev/null 2>&1; true'
  find "$CODE" -type f \( -name "*.py" -o -name "*.js" \) -exec cat {} + >/dev/null 2>&1
  log "warm-up done" ) >/dev/null 2>&1 &

# ---- 4. heartbeat ----
cat > "$HOME/heartbeat.sh" <<EOF
#!/bin/bash
# How many bots run here, every 15 s, for the scaler on the main VM (expires after 60 s: a dead server drops out).
while true; do
  n=\$(docker ps -q --filter label=attendee.type=ephemeral-bot --filter status=running | wc -l)
  docker exec -e N="\$n" launcher python -c 'import os, redis; redis.from_url(os.environ["REDIS_URL"]).setex("lm:launcher:$NAME", 60, os.environ["N"])' >/dev/null 2>&1 || true
  sleep 15
done
EOF
chmod +x "$HOME/heartbeat.sh"
pkill -f "heartbeat.sh" 2>/dev/null || true
nohup bash "$HOME/heartbeat.sh" >/dev/null 2>&1 & # via bash: /var may be noexec on this OS
log "heartbeat started"
