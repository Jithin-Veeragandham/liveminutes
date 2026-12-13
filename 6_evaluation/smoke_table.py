"""The main results table (README section 9) on the smoke subset, for all three features: one command, no API key.

    .venv/bin/python 6_evaluation/smoke_table.py

What it runs (each in its own process, since every feature folder has its own settings.py):
  Summaries: 2_summarization/run.py, live mode (recursive, 120 s pieces), seed 42, ROUGE + BERTScore, on the smoke
  meetings (3 AMI dev + 3 synthetic dev):
    Gemini    gemini-3.5-flash-lite, tuning/configs/llm_live_120s.json (the release settings). Replayed from the
              committed call cache (SMOKE_CACHE) with LIVEMINUTES_LLM_CACHE_ONLY=1: no API call and no key. The
              summary and the action items come from the same calls.
    TextRank  tuning/configs/textrank_default_live_120s.json (the baseline)
    BART      tuning/results/interval_params/bart_120.json
  Action items: scored by 6_evaluation/action_items/score.py with the LLM judge, whose verdicts are all in its
  committed cache (results/judge_cache.jsonl), on the action-item smoke meetings (2 AMI dev + 1 synthetic dev,
  data.SMOKE; the summary smoke meetings include them):
    Gemini    the items the Gemini run above wrote (3_action_items/llm/score_llm.py --split smoke)
    rules, zero-shot   3_action_items/run.py, the same runs as its --smoke
    wrong owner        Gemini's matched items whose gold task names an owner, on the smoke meetings in the
                       Storyboard B People slice (owner_slice.py's rule)
  Knowledge base: 6_evaluation/qa/run.py --split smoke, every retriever, on the 3 AMI smoke meetings (that
  benchmark is AMI only, so the synthetic column is n/a).

Nothing is logged: every run writes to a temporary folder, deleted at the end (--keep keeps it). The expected
values are in the README (section 9). Intervals are 95% bootstrap intervals over the 1 to 3 smoke meetings, so
they say little; they are there to keep the layout of the main table.

The Gemini call cache was made once, with the paid key (41 calls, about 5 cents), then copied to SMOKE_CACHE:
    LIVEMINUTES_LLM_PROVIDER=gemini LIVEMINUTES_LLM_MODEL=gemini-3.5-flash-lite .venv/bin/python 2_summarization/run.py \\
        --model llm --split smoke --mode recursive --params 2_summarization/tuning/configs/llm_live_120s.json \\
        --tag band --seed 42 --bertscore --results-dir <folder>
"""
import argparse
import glob
import importlib.util
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import time

HERE = os.path.dirname(os.path.abspath(__file__))
REPO = os.path.dirname(HERE)
PY = sys.executable
SEED = 42
SMOKE_CACHE = os.path.join(REPO, "2_summarization", "tuning", "results", "smoke_band", "seed42", "llm_cache.jsonl")
GEMINI_ENV = {"LIVEMINUTES_LLM_PROVIDER": "gemini", "LIVEMINUTES_LLM_MODEL": "gemini-3.5-flash-lite",
              "LIVEMINUTES_LLM_CACHE_ONLY": "1"}
SUMMARIZERS = [   # (row, run.py --model, --params)
    ("Gemini (seed 42)", "llm", "2_summarization/tuning/configs/llm_live_120s.json"),
    ("TextRank (baseline)", "textrank", "2_summarization/tuning/configs/textrank_default_live_120s.json"),
    ("BART", "bart", "2_summarization/tuning/results/interval_params/bart_120.json"),
]
RETRIEVERS = [("bm25", "BM25"), ("vector", "vector"), ("hybrid", "hybrid"), ("two_stage", "two-stage (the app's)")]


def step(n, total, what, cmd, log, env=None):
    """Run one command, its output into log; on failure show the end of the log and stop."""
    print(f"[{n}/{total}] {what} ...", end="", flush=True)
    start = time.perf_counter()
    with open(log, "w") as f:
        code = subprocess.call(cmd, cwd=REPO, env=env, stdout=f, stderr=subprocess.STDOUT)
    print(f" {time.perf_counter() - start:.0f} s", flush=True)
    if code:
        print(open(log).read()[-3000:])
        sys.exit(f"step {n} failed (exit {code}): {' '.join(cmd)}")
    return open(log).read()


def summaries(tmp, n, total, row, model, params):
    out = os.path.join(tmp, "summaries", model, f"seed{SEED}")
    os.makedirs(out)
    env = dict(os.environ)
    if model == "llm":
        if not os.path.exists(SMOKE_CACHE):
            sys.exit(f"missing {os.path.relpath(SMOKE_CACHE, REPO)}: the committed Gemini call cache")
        shutil.copy(SMOKE_CACHE, os.path.join(out, "llm_cache.jsonl"))
        env.update(GEMINI_ENV)
    cmd = [PY, "2_summarization/run.py", "--model", model, "--split", "smoke", "--mode", "recursive", "--params", params,
           "--seed", str(SEED), "--bertscore", "--results-dir", out] + (["--tag", "band"] if model == "llm" else [])
    step(n, total, f"summaries, {row}", cmd, os.path.join(tmp, f"summaries_{model}.log"), env)
    runs = {}
    for path in glob.glob(os.path.join(out, "runs", "*.json")):
        run = json.load(open(path))
        runs[run["dataset"]] = {"meetings": len(run["meetings"]), **run["metrics_mean"]}
        if model == "llm" and run.get("llm_usage", {}).get("calls"):
            sys.exit("the Gemini replay made API calls; it must come from the cache only")
    return runs


def knowledge_base(tmp, n, total):
    text = step(n, total, "knowledge base, every retriever", [PY, "6_evaluation/qa/run.py", "--split", "smoke", "--no-log"],
                os.path.join(tmp, "kb.log"))
    out = {"queries": int(re.search(r"^queries: (\d+) with gold", text, re.M).group(1))}
    for name, _ in RETRIEVERS:
        m = re.search(rf"^{name}\s+hit@1 ([\d.]+)\s+hit@5 ([\d.]+)\s+hit@10 ([\d.]+)\s+MRR ([\d.]+)", text, re.M)
        out[name] = dict(zip(["hit@1", "hit@5", "hit@10", "mrr"], map(float, m.groups())))
    return out


# ---------------------------------------------------------------- action items (run in a child process)

def load_module(name, path):
    spec = importlib.util.spec_from_file_location(name, os.path.join(REPO, path))
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def action_items(gemini_runs, out_path):
    ai_run = load_module("ai_run", "3_action_items/run.py")   # puts 3_action_items, action_items eval on the path
    ai_run.fix_hash_seed(ai_run.settings.SEED)                # as run.py does (restarts this process once)
    score_llm = load_module("score_llm", "3_action_items/llm/score_llm.py")
    import data          # noqa: E402  (6_evaluation/action_items)
    import owner_slice   # noqa: E402

    def cell(result):
        o = result["overall"]
        return {k: o.get(k) for k in ("n", "precision", "recall", "f1", "f1_ci")}

    rows = {"gemini": {}, "rules": {}, "zeroshot": {}}
    for source in ("ami", "synthetic"):
        for name in ("rules", "zeroshot"):
            _, result = ai_run.run(name, source, "smoke", no_log=True)
            rows[name][source] = cell(result)
    for source, seeds in score_llm.score_runs(gemini_runs, [SEED], "smoke", no_log=True).items():
        (_, result), = seeds
        rows["gemini"][source] = cell(result)
        if source == "synthetic":
            meetings, _ = data.load("synthetic", "smoke")
            people = [m.id for m in meetings if owner_slice.in_people_slice(m)]
            named = [p for mid in people for p in result["per_meeting"][mid]["pairs"] if p["gold_owners"]]
            rows["wrong_owner"] = {"meetings": people, "named": len(named), "wrong": sum(not p["owner_ok"] for p in named)}
    json.dump(rows, open(out_path, "w"), indent=1)


# ---------------------------------------------------------------- the table

def prf(c):
    if not c:
        return "n/a"
    ci = f" [{c['f1_ci'][0]:.2f}, {c['f1_ci'][1]:.2f}]" if c.get("f1_ci") else ""
    return f"{c['precision']:.2f} / {c['recall']:.2f} / {c['f1']:.2f}{ci}"


def table(summ, items, kb):
    lines = ["| | AMI smoke | Synthetic smoke |", "|---|---|---|"]
    n_sum = {s: summ[SUMMARIZERS[0][0]][s]["meetings"] for s in ("ami", "synthetic")}
    n_ai = {s: items["rules"][s]["n"] for s in ("ami", "synthetic")}
    lines.append(f"| Meetings: summaries / action items / knowledge base | {n_sum['ami']} / {n_ai['ami']} / 3 "
                 f"| {n_sum['synthetic']} / {n_ai['synthetic']} / n/a |")
    for i, (row, _, _) in enumerate(SUMMARIZERS):
        label = f"Summary, {row}" + (": ROUGE-1 / BERTScore" if i == 0 else "")
        cells = [f"{summ[row][s]['rouge1']:.3f} / {summ[row][s]['bertscore_f1']:.3f}" for s in ("ami", "synthetic")]
        lines.append(f"| {label} | {cells[0]} | {cells[1]} |")
    for key, label in (("gemini", "Action items, Gemini (seed 42): precision / recall / F1"),
                       ("rules", "Action items, rules"), ("zeroshot", "Action items, zero-shot")):
        lines.append(f"| {label} | {prf(items[key].get('ami'))} | {prf(items[key].get('synthetic'))} |")
    w = items.get("wrong_owner")
    if w and w["named"]:
        owner = f"{100 * w['wrong'] / w['named']:.1f}% ({w['wrong']} of {w['named']}; {', '.join(w['meetings'])})"
    else:
        owner = "n/a (no People-slice item with a named owner in the smoke meetings)"
    lines.append(f"| Wrong owner on the Storyboard B People slice, Gemini (seed 42) | n/a | {owner} |")
    for i, (name, label) in enumerate(RETRIEVERS):
        r = kb[name]
        head = f"Knowledge base, {label}" + (f": hit@1 / hit@5 / MRR ({kb['queries']} questions)" if i == 0 else "")
        lines.append(f"| {head} | {r['hit@1']:.3f} / {r['hit@5']:.3f} / {r['mrr']:.3f} | n/a |")
    return "\n".join(lines)


def main():
    p = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    p.add_argument("--keep", action="store_true", help="keep the temporary folder (logs and run records)")
    p.add_argument("--part", choices=["action_items"], help=argparse.SUPPRESS)   # internal: one child process
    p.add_argument("--gemini-runs", help=argparse.SUPPRESS)
    p.add_argument("--out", help=argparse.SUPPRESS)
    a = p.parse_args()
    if a.part == "action_items":
        return action_items(a.gemini_runs, a.out)

    start = time.perf_counter()
    tmp = tempfile.mkdtemp(prefix="smoke_table_")
    total = len(SUMMARIZERS) + 2
    try:
        summ = {row: summaries(tmp, i, total, row, model, params)
                for i, (row, model, params) in enumerate(SUMMARIZERS, 1)}
        items_json = os.path.join(tmp, "action_items.json")
        step(len(SUMMARIZERS) + 1, total, "action items: Gemini, rules, zero-shot",
             [PY, os.path.abspath(__file__), "--part", "action_items",
              "--gemini-runs", os.path.join(tmp, "summaries", "llm"), "--out", items_json],
             os.path.join(tmp, "action_items.log"))
        items = json.load(open(items_json))
        kb = knowledge_base(tmp, total, total)
    finally:
        if a.keep:
            print(f"kept {tmp}")
        else:
            shutil.rmtree(tmp, ignore_errors=True)
    print(f"\nSmoke subset, live mode (120 s), no API calls; done in {(time.perf_counter() - start) / 60:.1f} min\n")
    print(table(summ, items, kb))


if __name__ == "__main__":
    main()
