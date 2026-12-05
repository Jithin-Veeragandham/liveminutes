#!/usr/bin/env bash
# Switch the engine that writes the live notes, on the running VM, no restart, meetings in progress included.
#   deploy/scripts/notes_engine.sh baseline    # rollback: TextRank + rules, no LLM calls
#   deploy/scripts/notes_engine.sh llm         # back to Gemini
#   deploy/scripts/notes_engine.sh             # show which one runs
source "$(dirname "$0")/common.sh"
ENGINE="${1:-}"
if [ -n "$ENGINE" ]; then
  [[ $ENGINE == llm || $ENGINE == baseline ]] || { echo "usage: $0 [llm|baseline]"; exit 2; }
  WHO="${GITHUB_ACTOR:-$(gcloud config get-value account 2>/dev/null)}"
  on_vm "curl -fsS -X POST -H 'Content-Type: application/json' -d '{\"engine\": \"$ENGINE\"}' http://localhost:8776/live/api/notes-engine \
         && logger -t liveminutes-deploy '{\"notes_engine\": \"$ENGINE\", \"who\": \"$WHO\"}' && echo"
else
  on_vm "curl -fsS http://localhost:8776/live/api/notes-engine; echo"
fi
