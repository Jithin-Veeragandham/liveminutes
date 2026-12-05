#!/usr/bin/env bash
# Store one secret in Secret Manager (a new version; the VM reads the latest on the next deploy).
# The value is read from stdin or a prompt, never from the command line (it would land in shell history).
#   deploy/scripts/set_secret.sh gemini-api-key          # then paste the key, Enter
#   deploy/scripts/set_secret.sh groq-api-key < file
# Names: gemini-api-key (free), gemini-api-key-paid, groq-api-key, oauth-client-id, oauth-client-secret.
# Takes effect on the next deploy (deploy/scripts/deploy.sh), which rewrites the VM's .env.
source "$(dirname "$0")/common.sh"
NAME="${1:?usage: $0 gemini-api-key|gemini-api-key-paid|groq-api-key|oauth-client-id|oauth-client-secret}"
case "$NAME" in gemini-api-key|gemini-api-key-paid|groq-api-key|oauth-client-id|oauth-client-secret) ;; *) echo "unknown secret $NAME"; exit 2 ;; esac
if [ -t 0 ]; then read -rsp "Value for $NAME (hidden): " VALUE; echo; else VALUE=$(cat); fi
VALUE=$(printf '%s' "$VALUE" | tr -d '\r\n')
[ -n "$VALUE" ] || { echo "empty value, nothing stored"; exit 1; }
printf '%s' "$VALUE" | gcloud secrets versions add "liveminutes-$NAME" --project "$PROJECT" --data-file=- >/dev/null
echo "stored liveminutes-$NAME (new version). Redeploy to use it."
