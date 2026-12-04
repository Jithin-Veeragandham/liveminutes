#!/usr/bin/env bash
# Deploy a commit to the VM, by hand (from a PC, or by the "Deploy" GitHub Action, which runs this same script).
#
#   deploy/scripts/deploy.sh                                   # HEAD, Gemini notes; blocked if the gate fails
#   deploy/scripts/deploy.sh --engine baseline                 # deploy with the baseline notes (the rollback)
#   deploy/scripts/deploy.sh --ref 1a2b3c4                     # an earlier commit (code rollback)
#   deploy/scripts/deploy.sh --override "why the failing check is acceptable"
#
# Steps: 1. the deploy gate (deploy/gate/gate.py) on the commit being deployed: its logged test metrics for the
# chosen engine must pass, or --override with a reason (logged); 2. upload that commit (git archive: committed
# files only, never .env or local data) to the VM through IAP; 3. deploy/vm/up.sh there: build, start, health
# check, set the notes engine, log the deploy.
source "$(dirname "$0")/common.sh"
ENGINE=llm REF=HEAD OVERRIDE="" WHO="${GITHUB_ACTOR:-$(gcloud config get-value account 2>/dev/null)}"
while [ $# -gt 0 ]; do
  case "$1" in
    --engine) ENGINE=$2; shift 2 ;;
    --ref) REF=$2; shift 2 ;;
    --override) OVERRIDE=$2; shift 2 ;;
    -h|--help) sed -n '2,14p' "$0"; exit 0 ;;
    *) echo "unknown option $1"; exit 2 ;;
  esac
done
[[ $ENGINE == llm || $ENGINE == baseline ]] || { echo "--engine must be llm or baseline"; exit 2; }
cd "$REPO_ROOT"
COMMIT=$(git rev-parse --verify "$REF^{commit}")
[ "$REF" != HEAD ] || git diff --quiet HEAD -- . ':!6_evaluation' || echo "note: uncommitted changes are NOT deployed (only commit ${COMMIT:0:8})"

WORK=$(mktemp -d)
trap 'rm -rf "$WORK"' EXIT
git archive --format=tar.gz -o "$WORK/app.tgz" "$COMMIT"
mkdir "$WORK/src" && tar -xzf "$WORK/app.tgz" -C "$WORK/src"

# ---- 1. gate ----
echo "== gate: $ENGINE at ${COMMIT:0:8}"
GATE=passed
PY=$(command -v python3)
if ! "$PY" "$WORK/src/deploy/gate/gate.py" --engine "$ENGINE" --who "$WHO" --no-record; then
  if [ -z "$OVERRIDE" ]; then
    echo; echo "Deploy blocked by the gate. Fix it, or deploy anyway with --override \"<reason>\" (logged)."; exit 1
  fi
  "$PY" "$WORK/src/deploy/gate/gate.py" --engine "$ENGINE" --who "$WHO" --override "$OVERRIDE" > /dev/null
  GATE=overridden
  echo; echo "Gate OVERRIDDEN by $WHO: $OVERRIDE"
fi

# ---- 2. upload ----
echo "== upload ${COMMIT:0:8} to $VM"
to_vm "$WORK/app.tgz" "/tmp/liveminutes-app.tgz"
on_vm "rm -rf /mnt/data/app/incoming && mkdir -p /mnt/data/app/incoming && tar -xzf /tmp/liveminutes-app.tgz -C /mnt/data/app/incoming && rm /tmp/liveminutes-app.tgz"

# ---- 3. start ----
echo "== start (the first deploy also builds Attendee: 10-20 min)"
on_vm "bash /mnt/data/app/incoming/deploy/vm/up.sh --engine $ENGINE --commit $COMMIT --who $(printf '%q' "$WHO") --gate $GATE --reason $(printf '%q' "$OVERRIDE")"
echo "== deployed ${COMMIT:0:8} ($ENGINE notes, gate $GATE): $(site_url)"
