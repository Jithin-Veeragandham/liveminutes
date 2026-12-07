#!/bin/bash
# On the VM, as root: install the code that deploy.sh uploaded, write .env from Secret Manager, set up Attendee
# the first time, move its database to Cloud SQL (once), publish the bot image for the bot servers, build the
# bridge, start everything, wait for /health, set the notes engine, log the deploy.
#
#   up.sh --engine llm|baseline --commit <sha> --who <name> [--gate <passed|overridden>] [--reason <text>]
#   up.sh --boot              (startup.sh: start what is installed; no new code, engine unchanged)
set -euo pipefail
DATA=/mnt/data
REPO=$DATA/app/repo
INCOMING=$DATA/app/incoming
STATE=$DATA/state
ATTENDEE_COMMIT=eaacec16f2939b595f196b3957a717bbb0ed23e9   # the same pin as README section 7
ENGINE="" COMMIT="" WHO="" GATE="" REASON="" BOOT=0
while [ $# -gt 0 ]; do
  case "$1" in
    --engine) ENGINE=$2; shift 2 ;;
    --commit) COMMIT=$2; shift 2 ;;
    --who) WHO=$2; shift 2 ;;
    --gate) GATE=$2; shift 2 ;;
    --reason) REASON=$2; shift 2 ;;
    --boot) BOOT=1; shift ;;
    *) echo "unknown option $1"; exit 2 ;;
  esac
done
log() { echo "up: $*"; logger -t liveminutes-up "$*"; }
dc() { (cd $REPO/1_ingestion/attendee && docker compose --env-file $REPO/.env -f dev.docker-compose.yaml \
          -f ../compose.local.yaml -f ../../deploy/vm/compose.gcp.yaml "$@"); }
secret() { gcloud secrets versions access latest --secret="liveminutes-$1" 2>/dev/null || true; }
meta() { curl -fsS -H "Metadata-Flavor: Google" "http://metadata.google.internal/computeMetadata/v1/instance/attributes/$1"; }
imeta() { curl -fsS -H "Metadata-Flavor: Google" "http://metadata.google.internal/computeMetadata/v1/instance/$1"; }
# Store a file in Secret Manager when it changed (the bot servers read it).
publish_secret() {
  local sum; sum=$(sha256sum "$2" | cut -c1-16)
  [ "$(cat "$STATE/$1.sha" 2>/dev/null)" = "$sum" ] && return 0
  if gcloud secrets versions add "liveminutes-$1" --data-file="$2" >/dev/null; then
    echo "$sum" > "$STATE/$1.sha"; log "secret $1 updated"
  else
    log "could not store secret $1"; return 1
  fi
}

# ---- the code ----
if [ $BOOT = 0 ]; then
  [ -d $INCOMING ] || { log "nothing uploaded to $INCOMING"; exit 1; }
  mkdir -p $REPO
  # Replace the code, keep what lives next to it: Attendee's clone, transcripts, certificates, .env.
  rsync -a --delete --exclude /1_ingestion/attendee/ --exclude /1_ingestion/sessions/ --exclude /1_ingestion/certs/ \
        --exclude /.env $INCOMING/ $REPO/
  rm -rf $INCOMING
  log "code installed: ${COMMIT:-unknown}"
fi
[ -f $REPO/deploy/vm/compose.gcp.yaml ] || { log "no app installed yet"; exit 1; }
mkdir -p $REPO/1_ingestion/sessions && chown 10001 $REPO/1_ingestion/sessions   # the bridge runs as uid 10001

# ---- .env from Secret Manager (never in git, never in Terraform state for the API keys) ----
HOST=$(meta lm-host)
CONTROL_HOST=$(imeta hostname)               # e.g. liveminutes.us-central1-a.c.<project>.internal
INTERNAL_IP=$(imeta network-interfaces/0/ip)
REGION=$(meta lm-region)
IMAGE="$REGION-docker.pkg.dev/$(curl -fsS -H "Metadata-Flavor: Google" http://metadata.google.internal/computeMetadata/v1/project/project-id)/liveminutes/attendee"
secret allowed-emails > $STATE/allowed_emails.txt
# The knowledge base's database (made once by deploy/scripts/knowledge_db.sh). Until then the secret is empty
# and the bridge keeps the knowledge base in memory.
KNOWLEDGE_DB_PASSWORD=$(secret knowledge-db-password)
KNOWLEDGE_DB_URL=""
if [ -n "$KNOWLEDGE_DB_PASSWORD" ]; then
  KNOWLEDGE_DB_URL="postgresql://knowledge:$KNOWLEDGE_DB_PASSWORD@$(meta lm-db-host):5432/knowledge"
fi
umask 077
cat > $REPO/.env <<EOF
# Written by deploy/vm/up.sh from Secret Manager on every deploy. Don't edit: change the secret, then redeploy.
ATTENDEE_API_KEY=$(cat $STATE/attendee_api_key 2>/dev/null || true)
GROQ_API_KEY=$(secret groq-api-key)
GEMINI_API_KEY=$(secret gemini-api-key)
GEMINI_API_KEY_PAID=$(secret gemini-api-key-paid)
LIVE_NOTES_GEMINI_KEY=paid
LIVEMINUTES_LLM_PROVIDER=gemini
LIVEMINUTES_LLM_MODEL=gemini-3.5-flash-lite
PUBLIC_BASE_URL=https://$HOST
SITE_HOST=$HOST
ORGANIZER_PROXY_SECRET=$(secret organizer-proxy-secret)
OAUTH2_PROXY_CLIENT_ID=$(secret oauth-client-id)
OAUTH2_PROXY_CLIENT_SECRET=$(secret oauth-client-secret)
OAUTH2_PROXY_COOKIE_SECRET=$(secret oauth-cookie-secret)
# Cloud SQL, Redis and this VM's private address: Attendee and the bot servers (compose.gcp.yaml)
CONTROL_HOST=$CONTROL_HOST
INTERNAL_IP=$INTERNAL_IP
DB_HOST=$(meta lm-db-host)
DB_PASSWORD=$(secret db-password)
# The knowledge base: its database on the same Cloud SQL instance (ui/knowledge.py). Empty = in memory.
LIVEMINUTES_DB_URL=$KNOWLEDGE_DB_URL
REDIS_PASSWORD=$(secret redis-password)
ATTENDEE_DIR=$REPO/1_ingestion/attendee
EOF
umask 022
set -a; . $REPO/.env; set +a

# ---- first time only: Attendee (clone, build, its own .env, certificates, database, account + API key) ----
if [ ! -f $STATE/bootstrapped ]; then
  log "first deploy: setting up Attendee (the build takes 10-20 min)"
  cd $REPO/1_ingestion
  if [ ! -d attendee/.git ]; then
    git clone -q -c core.autocrlf=false https://github.com/attendee-labs/attendee.git attendee
    git -C attendee checkout -q $ATTENDEE_COMMIT
  fi
  cp $REPO/deploy/vm/attendee_settings.py attendee/attendee/settings/liveminutes_cloud.py
  dc build
  [ -s attendee/.env ] || dc run --rm -T attendee-app-local python init_env.py > attendee/.env
  CERT_EXTRA_SAN="DNS:$CONTROL_HOST" bash make_certs.sh
  dc up -d redis attendee-app-local attendee-worker-local attendee-scheduler-local
  for _ in $(seq 1 30); do dc exec -T attendee-app-local python manage.py migrate >/dev/null 2>&1 && break; sleep 5; done
  bash make_account.sh "$(head -1 $STATE/allowed_emails.txt)" | sed 's/: .* \/ .*/: (login made; password not logged)/'
  sed -n 's/^ATTENDEE_API_KEY=//p' $REPO/.env > $STATE/attendee_api_key
  chmod 600 $STATE/attendee_api_key
  touch $STATE/bootstrapped $STATE/db_on_cloudsql   # a fresh install starts on Cloud SQL
  log "Attendee is set up"
fi

cd $REPO/1_ingestion

# ---- Attendee's cloud settings (Cloud SQL from the environment), in the clone and so in the bot image ----
cp $REPO/deploy/vm/attendee_settings.py attendee/attendee/settings/liveminutes_cloud.py

# ---- the bridge's certificate must name this VM's internal host: bots on the bot servers connect to it ----
if ! openssl x509 -in certs/server.crt -noout -text | grep -q "DNS:$CONTROL_HOST"; then
  CERT_EXTRA_SAN="DNS:$CONTROL_HOST" bash make_certs.sh
  log "bridge certificate now includes $CONTROL_HOST"
fi
# The bridge runs as uid 10001 and reads its TLS key (made by make_certs.sh as root).
chown 10001 certs/server.key certs/server.crt
# Bots trust our CA through the code folder they mount (SSL_CERT_FILE=/attendee/local-ca/ca-bundle.pem).
mkdir -p attendee/local-ca && install -m 644 certs/container/ca-bundle.pem attendee/local-ca/ca-bundle.pem
publish_secret bridge-ca-bundle certs/ca.crt   # our CA only (Secret Manager holds 64 KB); bot servers add the system CAs
publish_secret attendee-env attendee/.env

# ---- once: Attendee's database from the local Postgres container to Cloud SQL ----
if [ ! -f $STATE/db_on_cloudsql ]; then
  log "moving Attendee's database to Cloud SQL ($DB_HOST)"
  dc stop attendee-app-local attendee-worker-local attendee-scheduler-local attendee-launcher-local >/dev/null 2>&1 || true
  dc --profile local-db up -d postgres
  for _ in $(seq 1 30); do docker exec attendee-postgres-1 pg_isready -q && break; sleep 2; done
  docker exec attendee-postgres-1 pg_dump -U attendee_development_user -d attendee_development --no-owner --no-acl \
    > $STATE/attendee-before-cloudsql.sql
  docker run --rm -i --network host -e PGPASSWORD="$DB_PASSWORD" postgres:15.3-alpine \
    psql -h "$DB_HOST" -U attendee -d attendee -v ON_ERROR_STOP=1 -q < $STATE/attendee-before-cloudsql.sql
  chmod 600 $STATE/attendee-before-cloudsql.sql
  dc --profile local-db stop postgres
  touch $STATE/db_on_cloudsql
  log "database moved; the old container is stopped and kept, with a dump in $STATE"
fi

# ---- our fixes to Attendee (1_ingestion/patches/*.patch), on every deploy: each one applied once ----
# Bots on this VM run Attendee's code from this folder; the bot servers get it from the image (below).
for p in $REPO/1_ingestion/patches/*.patch; do
  if git -C attendee apply -R --check "$p" 2>/dev/null; then continue; fi   # already applied
  git -C attendee apply "$p" && log "applied $(basename "$p")" || { log "patch $(basename "$p") does not apply"; exit 1; }
done

# ---- the bot image for the bot servers (Artifact Registry), when it changed ----
TAG="$(git -C attendee rev-parse --short HEAD)-$(cat attendee/attendee/settings/liveminutes_cloud.py $REPO/1_ingestion/patches/*.patch | sha256sum | cut -c1-8)"
if [ "$(cat $STATE/pushed_image 2>/dev/null)" != "$TAG" ]; then
  log "building and publishing the bot image $TAG"
  dc build attendee-worker-local
  gcloud auth configure-docker "$REGION-docker.pkg.dev" --quiet >/dev/null 2>&1
  docker tag attendee-attendee-worker-local:latest "$IMAGE:$TAG"
  docker tag attendee-attendee-worker-local:latest "$IMAGE:latest"
  docker push -q "$IMAGE:$TAG" && docker push -q "$IMAGE:latest" && echo "$TAG" > $STATE/pushed_image
fi

# ---- build + start ----
dc build liveminutes-bridge
dc up -d --remove-orphans
# Caddy and oauth2-proxy read files mounted from the repo; rsync replaces those files (new inode), which a running
# container never sees. Restart them when their files changed (a 1-2 s blip on the site).
SUM=$(cat $REPO/deploy/vm/Caddyfile $REPO/deploy/vm/oauth2-proxy/* $REPO/deploy/vm/pages/* 2>/dev/null | sha256sum | cut -c1-16)
if [ "$SUM" != "$(cat $STATE/proxy-files.sum 2>/dev/null)" ]; then
  log "proxy files changed: restarting caddy and oauth2-proxy"
  dc restart caddy oauth2-proxy && echo "$SUM" > $STATE/proxy-files.sum
fi
for _ in $(seq 1 30); do dc exec -T attendee-app-local python manage.py migrate --noinput >/dev/null 2>&1 && break; sleep 5; done
systemctl restart liveminutes-scaler 2>/dev/null || systemctl enable --now liveminutes-scaler 2>/dev/null || true
for i in $(seq 1 60); do
  curl -fsS -m 3 http://localhost:8776/health >/dev/null 2>&1 && break
  [ $i = 60 ] && { log "the bridge did not become healthy in 5 min"; dc ps; exit 1; }
  sleep 5
done

# ---- notes engine ----
if [ -n "$ENGINE" ]; then
  curl -fsS -X POST -H "Content-Type: application/json" -d "{\"engine\": \"$ENGINE\"}" \
       http://localhost:8776/live/api/notes-engine >/dev/null
fi
NOW_ENGINE=$(curl -fsS http://localhost:8776/live/api/notes-engine | jq -c .)

# ---- record ----
if [ $BOOT = 0 ]; then
  REC=$(jq -cn --arg commit "$COMMIT" --arg who "$WHO" --arg gate "$GATE" --arg reason "$REASON" \
           --argjson engine "$NOW_ENGINE" --arg time "$(date -u +%FT%TZ)" \
           '{time: $time, commit: $commit, who: $who, gate: $gate, override_reason: $reason, notes: $engine}')
  echo "$REC" >> $STATE/deploys.jsonl
  logger -t liveminutes-deploy "$REC"
  echo "$COMMIT" > $STATE/deployed_commit
fi
log "up: https://$HOST  notes: $NOW_ENGINE"

# ---- daily drift check (MONITORING.md): the live app's summary edit rate, CUSUM; on an alarm it switches the
# notes to the baseline itself (--act), which emails the alert address. Under 20 meetings it only reports. ----
cat > /etc/systemd/system/liveminutes-drift.service <<UNIT
[Unit]
Description=LiveMinutes drift check (monitoring/drift_cusum.py prod --act)
[Service]
Type=oneshot
ExecStart=/usr/bin/python3 $REPO/monitoring/drift_cusum.py prod $REPO/1_ingestion/sessions --act
SyslogIdentifier=liveminutes-drift
UNIT
cat > /etc/systemd/system/liveminutes-drift.timer <<'UNIT'
[Unit]
Description=LiveMinutes drift check, daily
[Timer]
OnCalendar=*-*-* 11:00:00 UTC
Persistent=true
[Install]
WantedBy=timers.target
UNIT
systemctl daemon-reload
systemctl enable --now liveminutes-drift.timer >/dev/null 2>&1 || log "could not enable the drift check timer"

# ---- warm-up: load Chrome and the bot's Python into memory, so the first meeting doesn't read them from disk ----
# (Chrome starts in ~28 s from a cold cache, ~2 s warm.) In the background: the site is already up.
( docker run --rm --entrypoint "" attendee-attendee-worker-local:latest sh -c \
    '/usr/bin/google-chrome --headless=new --no-sandbox --disable-gpu --dump-dom about:blank >/dev/null 2>&1;
     python -c "import django, selenium, numpy, redis, websockets" >/dev/null 2>&1; true'
  find $REPO/1_ingestion/attendee -type f \( -name "*.py" -o -name "*.js" \) -exec cat {} + >/dev/null 2>&1   # the bots' code
  log "warm-up done" ) >/dev/null 2>&1 &
