"""Score the LLM's action items, the same way as the baselines, and log them next to them.

The LLM writes its action items together with the summary, in one call per update (2_summarization/llm/summarizer.py:
{"summary", "action_items": [{task, owner, due}]}). Its summarization test runs keep every meeting's final action
items (runs/<run_id>.json, per_seed_runs.<seed>.action_items), so scoring them needs no API calls.

    .venv/bin/python 3_action_items/llm/score_llm.py                  # every seed in the release runs, logged
    .venv/bin/python 3_action_items/llm/score_llm.py --seeds 42 --no-log
    .venv/bin/python 3_action_items/llm/score_llm.py --split smoke --runs-dir 2_summarization/tuning/results/smoke_band --no-log

For each seed and dataset (AMI eval, synthetic test): the items are written to results/predictions/<run_id>.json
(contract format), then scored and logged by 6_evaluation/action_items/score.py, like the rules and zero-shot
baselines. The edge-case breakdown needs source_line_ids, which the offline LLM output doesn't have (the meeting
page adds them, ui/live_notes.py), so it shows no predictions there; the other breakdowns are complete.
"""
import argparse
import glob
import json
import os
import statistics
import sys
from datetime import datetime, timezone

HERE = os.path.dirname(os.path.abspath(__file__))
REPO = os.path.dirname(os.path.dirname(HERE))
for folder in ["3_action_items", "6_evaluation/action_items", "5_data/ami"]:
    sys.path.insert(0, os.path.join(REPO, folder))
import data  # noqa: E402
import score  # noqa: E402
import settings  # noqa: E402

# The LLM's release runs (live mode, 120 s, 5 seeds): one folder per seed. AMI is scored on eval, synthetic on test,
# the same meetings the summaries were scored on.
RUNS = os.path.join(REPO, "2_summarization", "tuning", "results", "eval_band")
# --split: which meetings are scored, per dataset, and which summarization split the runs must be from.
#   release  AMI eval + synthetic test (the reported numbers), from the release runs
#   smoke    the action-item smoke meetings (2 AMI dev + 1 synthetic dev, data.SMOKE), from a summarization smoke
#            run (3 + 3 meetings, which include them): 2_summarization/tuning/results/smoke_band
SPLITS = {"release": {"ami": "eval", "synthetic": "test"}, "smoke": {"ami": "smoke", "synthetic": "smoke"}}
SPLIT = SPLITS["release"]


def summarization_runs(runs_dir, seeds):
    """(seed, summarization run record) for every seed folder and dataset, newest run per seed and dataset."""
    out = []
    for folder in sorted(glob.glob(os.path.join(runs_dir, "seed*"))):
        seed = int(os.path.basename(folder)[4:])
        if seeds and seed not in seeds:
            continue
        latest = {}
        for path in sorted(glob.glob(os.path.join(folder, "runs", "*.json"))):
            run = json.load(open(path))
            latest[run["dataset"]] = run   # sorted by run id (a timestamp), so the newest wins
        out += [(seed, run) for _, run in sorted(latest.items())]
    return out


def score_runs(runs_dir=RUNS, seeds=None, split_name="release", no_log=False):
    """Score every seed's action items -> {dataset: [(seed, result)]}, result as score.score_and_log returns it."""
    split_of = SPLITS[split_name]
    out = {}
    for seed, run in summarization_runs(runs_dir, seeds):
        if split_name == "smoke" and run.get("split") != "smoke":
            sys.exit(f"--split smoke needs a summarization smoke run; {run['run_id']} is split {run.get('split')!r}")
        source, split = run["dataset"], split_of[run["dataset"]]
        meetings, info = data.load(source, split)
        items = run["per_seed_runs"][str(seed)]["action_items"]
        predictions = {mid: [score.normalize_item(it, n) for n, it in enumerate(items.get(mid, []), 1)]
                       for mid in (m.id for m in meetings)}
        run_id = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ") + f"_llm_seed{seed}_{source}_{split}"
        path = os.path.join(settings.PREDICTIONS_DIR, run_id + ".json")
        if not no_log:
            score.write_predictions(path, "llm", info, predictions)
        llm_cfg = run["config"]["model"]
        config = {"system": "llm", "seed": seed, "summarization_run": run["run_id"],
                  "summarization_commit": run["commit"], "summarization_config_hash": run["config_hash"],
                  "llm": {k: llm_cfg.get(k) for k in ("provider", "model", "chunk_seconds", "context_lines",
                                                      "summary_words_lo", "summary_words_hi", "mode")}}
        timing = {"seconds_per_meeting": run.get("seconds_per_meeting"), "note": "the LLM call writes summary and items together"}
        _, result = score.score_and_log("llm", meetings, info, predictions, config, {"llm": run["model_version"]},
                                        timing, None if no_log else path, no_log, run_id=run_id)
        out.setdefault(source, []).append((seed, result))
    return out


def main():
    p = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    p.add_argument("--runs-dir", default=RUNS, help="folder with one seed<N>/ folder per seed (default: release runs)")
    p.add_argument("--seeds", type=int, nargs="*", help="only these seeds (default: all found)")
    p.add_argument("--split", choices=sorted(SPLITS), default="release",
                   help="release: AMI eval + synthetic test (default); smoke: the action-item smoke meetings, "
                        "from a summarization smoke run (--runs-dir)")
    p.add_argument("--no-log", action="store_true")
    a = p.parse_args()

    scores = {source: [result["overall"] for _, result in rows]
              for source, rows in score_runs(a.runs_dir, a.seeds, a.split, a.no_log).items()}
    print("\nmean over seeds:")
    for source, rows in scores.items():
        mean = {k: statistics.mean(r[k] for r in rows if r.get(k) is not None)
                for k in ("precision", "recall", "f1", "owner_acc", "due_acc") if any(r.get(k) is not None for r in rows)}
        print(f"  {source} {SPLITS[a.split][source]} ({len(rows)} seeds): " + "  ".join(f"{k} {v:.3f}" for k, v in mean.items()))


if __name__ == "__main__":
    main()
