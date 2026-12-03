#!/usr/bin/env bash
# LLM (Gemini) in live mode on the test split of both datasets: notes updated every 120 s, 5 seeds (42-46),
# BERTScore. This is how the release numbers in RELEASE_PLAN.md section 6 were made. From the repo root:
#   bash 2_summarization/tuning/scripts/eval_llm_live.sh            # all 5 seeds
#   SEEDS="42" bash 2_summarization/tuning/scripts/eval_llm_live.sh  # one seed
# Each seed logs to its own folder, results/eval_band/seed<N>/, because the call cache (llm_cache.jsonl) ignores the
# seed: seeds sharing a folder would reuse each other's answers. Every call is saved as it returns, so a run stopped
# by the free tier's daily quota (~500 calls/day; one seed is ~430 calls) resumes where it stopped: this script
# waits 20 min and tries again, up to 60 times. Log: results/eval_llm_live.log.
set -u
cd "$(dirname "$0")/../../.."
PY=.venv/Scripts/python; [ -x "$PY" ] || PY=.venv/bin/python
export PYTHONHASHSEED=42
HPO=2_summarization/tuning
LOG=$HPO/results/eval_llm_live.log
for seed in ${SEEDS:-42 43 44 45 46}; do
  for try in $(seq 1 60); do
    echo "=== $(date '+%F %T') seed $seed, try $try" >> "$LOG"
    $PY 2_summarization/run.py --model llm --split eval --mode recursive --params $HPO/configs/llm_live_120s.json \
        --tag band --seed "$seed" --bertscore --results-dir $HPO/results/eval_band/seed$seed 2>&1 \
      | grep --line-buffered -v -i -e "warn" -e "Loading weights" -e "unauth" -e "lm_head" -e "pooler" -e "Fetching" \
      >> "$LOG"
    if [ "${PIPESTATUS[0]}" -eq 0 ]; then echo "=== $(date '+%F %T') seed $seed done" >> "$LOG"; continue 2; fi
    echo "=== $(date '+%F %T') stopped (see above); waiting 20 min" >> "$LOG"
    sleep 1200
  done
  echo "=== $(date '+%F %T') seed $seed: gave up after 60 tries" >> "$LOG"; exit 1
done
echo "=== $(date '+%F %T') all seeds done" >> "$LOG"
