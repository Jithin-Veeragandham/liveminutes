#!/bin/bash
# On the VM, as root: install the code that deploy.sh uploaded, write .env from Secret Manager, set up Attendee
# the first time, build the bridge, start everything, wait for /health, set the notes engine, log the deploy.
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
secret allowed-emails > $STATE/allowed_emails.txt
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
EOF
umask 022

# ---- first time only: Attendee (clone, build, its own .env, certificates, database, account + API key) ----
if [ ! -f $STATE/bootstrapped ]; then
  log "first deploy: setting up Attendee (the build takes 10-20 min)"
  cd $REPO/1_ingestion
  if [ ! -d attendee/.git ]; then
    git clone -q -c core.autocrlf=false https://github.com/attendee-labs/attendee.git attendee
    git -C attendee checkout -q $ATTENDEE_COMMIT
    git -C attendee apply ../patches/teams-speaker-clock.patch
  fi
  dc build
  [ -s attendee/.env ] || dc run --rm -T attendee-app-local python init_env.py > attendee/.env
  bash make_certs.sh
  dc up -d postgres redis attendee-app-local attendee-worker-local attendee-scheduler-local
  for _ in $(seq 1 30); do dc exec -T attendee-app-local python manage.py migrate >/dev/null 2>&1 && break; sleep 5; done
  bash make_account.sh "$(head -1 $STATE/allowed_emails.txt)" | sed 's/: .* \/ .*/: (login made; password not logged)/'
  sed -n 's/^ATTENDEE_API_KEY=//p' $REPO/.env > $STATE/attendee_api_key
  chmod 600 $STATE/attendee_api_key
  touch $STATE/bootstrapped
  log "Attendee is set up"
fi

# The bridge runs as uid 10001 and reads its TLS key (made by make_certs.sh as root).
chown 10001 $REPO/1_ingestion/certs/server.key $REPO/1_ingestion/certs/server.crt

# ---- build + start ----
dc build liveminutes-bridge
dc up -d --remove-orphans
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
