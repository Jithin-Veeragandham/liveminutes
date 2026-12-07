"""What each change after Week 11 did (docs/ACTION_ITEMS.md, "Changes after Week 11"): the same predictions scored
step by step, so each change's effect shows on its own.

    .venv/bin/python 6_evaluation/action_items/changes_week11.py dev    # the decisions (dev only)
    .venv/bin/python 6_evaluation/action_items/changes_week11.py test   # once, after the test reruns

Steps (each adds one change to the one before):
  week11  gold: one item per AMI sentence; matching: cosine 0.70. The Week 11 numbers.
  split   change 1: one gold item per task (data.split_tasks; AMI only, synthetic gold is unchanged).
  judge   change 2: matching by the LLM judge (judge.py), one to one.
Change 3 (the Gemini prompt) changes the predictions, so it shows as a second Gemini row: the same steps, other items.
  dev:  rules and zero-shot (their logged dev runs); Gemini with the release prompt ("band") and with the role-list
        instruction ("rolelist"), 3 runs each (seeds 42-44), from 2_summarization/tuning/results/dev_actions/.
  test: the Week 11 runs (logged 2026-12-06) and the reruns (the newest logged run of each system and seed).
Several runs (Gemini seeds): a meeting's counts are summed over the runs and the bootstrap resamples meetings
(B = 2000, default_rng(0)), as report.py --prf. Synthetic: also the wrong owner rate on the Storyboard B People slice
(owner_slice.py). Writes results/after_week11/<dev|test>.json and .md.

Change 3 rule, fixed before the dev runs were scored: keep the role-list prompt only if, on dev, with the final
matching, (a) AMI F1 is higher than with the release prompt, (b) synthetic F1 is lower by at most 0.01 (Gemini
reruns differ by about that much), and (c) the summaries' ROUGE-1 is lower by at most 0.005 on each dataset (the
deploy gate's regression tolerance).
"""
import argparse
import glob
import json
import os
import statistics
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
REPO = os.path.dirname(os.path.dirname(HERE))
sys.path.insert(0, HERE)
sys.path.insert(0, os.path.join(REPO, "3_action_items"))
import data  # noqa: E402
import judge as judge_mod  # noqa: E402
import metrics  # noqa: E402
import owner_slice  # noqa: E402
import report  # noqa: E402
import score  # noqa: E402
import settings  # noqa: E402

STEPS = ("week11", "split", "judge")
STEP_NAMES = {"week11": "Week 11", "split": "+ 1 split gold", "judge": "+ 2 LLM judge"}
OUT_DIR = os.path.join(settings.RESULTS_DIR, "after_week11")
DEV_PROMPTS = os.path.join(REPO, "2_summarization", "tuning", "results", "dev_actions")
SPLITS = {"dev": {"ami": "dev", "synthetic": "dev"}, "test": {"ami": "eval", "synthetic": "test"}}
DEV_LOGGED = {"rules": {"ami": ["20261120T175843Z_rules_ami_dev"], "synthetic": ["20261120T175849Z_rules_synthetic_dev"]},
              "zeroshot": {"ami": ["20261120T175847Z_zeroshot_ami_dev"],
                           "synthetic": ["20261120T175850Z_zeroshot_synthetic_dev"]}}
WEEK11_TEST = {
    "rules": {"ami": ["20261206T181858Z_rules_ami_eval"], "synthetic": ["20261206T181903Z_rules_synthetic_test"]},
    "zeroshot": {"ami": ["20261206T181902Z_zeroshot_ami_eval"], "synthetic": ["20261206T181904Z_zeroshot_synthetic_test"]},
    "llm": {"ami": [f"20261206T1819{t}_llm_seed{s}_ami_eval" for t, s in
                    (("50Z", 42), ("54Z", 43), ("56Z", 44), ("57Z", 45), ("59Z", 46))],
            "synthetic": [f"20261206T18{t}_llm_seed{s}_synthetic_test" for t, s in
                          (("1953Z", 42), ("1954Z", 43), ("1956Z", 44), ("1958Z", 45), ("2000Z", 46))]}}
NAMES = {"rules": "Rules", "zeroshot": "Zero-shot", "llm": "Gemini", "llm_band": "Gemini, release prompt",
         "llm_rolelist": "Gemini, role-list prompt", "llm_week11": "Gemini, Week 11 runs",
         "llm_rerun": "Gemini, rerun"}


# ================= prediction sets =================

def logged(run_ids):
    """[(run id, {meeting: items})] from logged runs' predictions files."""
    out = []
    for r in run_ids:
        rec = report.run_record(r)
        out.append((r, score.load_predictions(os.path.join(REPO, rec["predictions_file"]))))
    return out


def summarization_runs(folder, source):
    """[(run id, {meeting: items}, run record)]: the newest run of each seed<N>/ folder on this dataset."""
    out = []
    for seed_dir in sorted(glob.glob(os.path.join(folder, "seed*"))):
        seed = os.path.basename(seed_dir)[4:]
        runs = [json.load(open(p)) for p in sorted(glob.glob(os.path.join(seed_dir, "runs", "*.json")))]
        runs = [r for r in runs if r["dataset"] == source]
        if runs:
            run = runs[-1]
            items = run["per_seed_runs"][seed]["action_items"]
            out.append((run["run_id"], {mid: [score.normalize_item(it, n) for n, it in enumerate(v, 1)]
                                        for mid, v in items.items()}, run))
    return out


def prediction_sets(which, source):
    """{set name: [(run id, predictions)]} for this split and dataset."""
    if which == "dev":
        sets = {system: logged(by[source]) for system, by in DEV_LOGGED.items()}
        for prompt in ("band", "rolelist"):
            runs = summarization_runs(os.path.join(DEV_PROMPTS, prompt), source)
            if runs:
                sets[f"llm_{prompt}"] = [(r, p) for r, p, _ in runs]
        return sets
    sets = {}
    newest = report.latest_per_seed({source: SPLITS["test"][source]})
    for system in ("rules", "zeroshot", "llm"):
        week11 = WEEK11_TEST[system][source]
        rerun = [r["run_id"] for _, r in sorted(newest.get((system, source), {}).items(), key=lambda kv: kv[0] or 0)]
        if system == "llm":
            sets["llm_week11"] = logged(week11)
            if rerun and rerun != week11:
                sets["llm_rerun"] = logged(rerun)
        else:
            sets[system] = logged(rerun or week11)
    return sets


# ================= scoring =================

def load_meetings(source, split, split_gold):
    data.SPLIT_TWO_TASK_SENTENCES = split_gold
    try:
        return data.load(source, split)[0]
    finally:
        data.SPLIT_TWO_TASK_SENTENCES = True


def score_set(meetings, runs, embed, judge):
    """Pooled counts over the runs (one per seed), P/R/F1 with intervals, and the People slice wrong owner rate."""
    if judge is not None:
        judge.prefetch([([g.match_text for g in m.gold], p["text"]) for _, preds in runs for m in meetings
                        for p in preds.get(m.id, [])])
    per = {m.id: metrics.Counts() for m in meetings}
    owners = {m.id: dict.fromkeys(owner_slice.FIELDS, 0) for m in meetings}
    for _, preds in runs:
        for m in meetings:
            p = preds.get(m.id, [])
            c = metrics.score_meeting(m, p, embed, settings.MATCHING["threshold"], judge)
            per[m.id] = per[m.id] + c
            for f, v in owner_slice.owner_counts(m, p, c)[0].items():
                owners[m.id][f] += v
    cfg = settings.MATCHING["bootstrap"]
    out = {**metrics.summarize([per[m.id] for m in meetings], cfg["B"], 0, cfg["level"]), "runs": len(runs),
           "run_ids": [r for r, _ in runs]}
    if meetings and meetings[0].source == "synthetic":
        people = [m.id for m in meetings if owner_slice.in_people_slice(m)]
        out["people_slice"] = owner_slice.rates(owners, people)
    return out


def summary_scores(source):
    """Dev: the Gemini runs' summary scores (mean over seeds), per prompt."""
    out = {}
    for prompt in ("band", "rolelist"):
        runs = summarization_runs(os.path.join(DEV_PROMPTS, prompt), source)
        if runs:
            keys = runs[0][2]["metrics_mean"].keys()
            out[prompt] = {k: round(statistics.mean(r["metrics_mean"][k] for _, _, r in runs), 4) for k in keys}
            out[prompt]["runs"] = len(runs)
    return out


def change3(results, summaries):
    """The change 3 rule (top of this file), on dev."""
    try:
        f1 = {s: {p: results[s][f"llm_{p}"]["judge"]["f1"] for p in ("band", "rolelist")} for s in ("ami", "synthetic")}
        r1 = {s: {p: summaries[s][p]["rouge1"] for p in ("band", "rolelist")} for s in ("ami", "synthetic")}
    except KeyError:
        return None
    checks = {"ami_f1_higher": f1["ami"]["rolelist"] > f1["ami"]["band"],
              "synthetic_f1_at_most_0.01_lower": f1["synthetic"]["rolelist"] >= f1["synthetic"]["band"] - 0.01,
              "rouge1_at_most_0.005_lower": all(r1[s]["rolelist"] >= r1[s]["band"] - 0.005 for s in r1)}
    return {"f1": f1, "rouge1": r1, "checks": checks, "keep_rolelist_prompt": all(checks.values())}


# ================= tables =================

def pct(x):
    return f"{100 * x:.1f}%"


def cell(s, key):
    c = s.get(key + "_ci")
    return f"{s[key]:.2f} [{c[0]:.2f}, {c[1]:.2f}]" if c else f"{s[key]:.2f}"


def markdown(which, results):
    lines = [f"Split: {which} (AMI {SPLITS[which]['ami']}, synthetic {SPLITS[which]['synthetic']}). "
             "Per run = divided by the number of runs (Gemini: seeds). 95% intervals: bootstrap over meetings.", "",
             "| System | Data | Step | Meetings | Runs | Gold (per run) | Predicted (per run) | Matched (per run) | "
             "Precision | Recall | F1 | People slice wrong owner rate |", "|---|---|---|---|---|---|---|---|---|---|---|---|"]
    for source in ("ami", "synthetic"):
        for name, steps in results[source].items():
            for step in STEPS:
                s = steps[step]
                k = s["runs"]
                per = lambda v: f"{v / k:.1f}" if k > 1 else str(v)   # noqa: E731
                ppl = ""
                if "people_slice" in s:
                    p = s["people_slice"]
                    ppl = (f"{pct(p['wrong_owner_rate'])} [{pct(p['wrong_owner_rate_ci'][0])}, "
                           f"{pct(p['wrong_owner_rate_ci'][1])}] ({p['wrong']}/{p['named']})") if p["named"] else "n/a"
                lines.append(f"| {NAMES.get(name, name)} | {source} | {STEP_NAMES[step]} | {s['n']} | {k} | "
                             f"{per(s['gold'])} | {per(s['pred'])} | {per(s['matched'])} | {cell(s, 'precision')} | "
                             f"{cell(s, 'recall')} | {cell(s, 'f1')} | {ppl} |")
    return "\n".join(lines)


def main():
    p = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    p.add_argument("which", choices=["dev", "test"])
    p.add_argument("--max-new-judge-calls", type=int, default=2500, help="stop before spending more (default 2500)")
    a = p.parse_args()
    embed = metrics.Embedder(settings.MATCHING, settings.CACHE_DIR, "cpu")
    judge = judge_mod.Judge(max_new_calls=a.max_new_judge_calls)
    results, summaries = {}, {}
    for source in ("ami", "synthetic"):
        split = SPLITS[a.which][source]
        meetings = {True: load_meetings(source, split, True), False: load_meetings(source, split, False)}
        results[source] = {}
        for name, runs in prediction_sets(a.which, source).items():
            results[source][name] = {"week11": score_set(meetings[False], runs, embed, None),
                                     "split": score_set(meetings[True], runs, embed, None),
                                     "judge": score_set(meetings[True], runs, embed, judge)}
            print(f"{source} {name}: " + "  ".join(f"{st} F1 {results[source][name][st]['f1']:.3f}" for st in STEPS),
                  flush=True)
        if a.which == "dev":
            summaries[source] = summary_scores(source)
    out = {"which": a.which, "steps": STEP_NAMES, "results": results, "judge": judge_mod.config(),
           "judge_usage_this_run": {**judge.usage, "usd": round(judge.cost(), 4)}}
    if a.which == "dev":
        out["summaries"] = summaries
        out["change3"] = change3(results, summaries)
    commit, changed = score.git_state()
    out.update(commit=commit, uncommitted_changes=changed)
    os.makedirs(OUT_DIR, exist_ok=True)
    with open(os.path.join(OUT_DIR, f"{a.which}.json"), "w") as f:
        json.dump(out, f, indent=1)
    md = markdown(a.which, results)
    with open(os.path.join(OUT_DIR, f"{a.which}.md"), "w") as f:
        f.write(md + "\n")
    print(md)
    if a.which == "dev":
        print("\nsummaries (dev, mean over seeds):", json.dumps(summaries))
        print("change 3:", json.dumps(out["change3"]))
    print(f"judge: {judge.usage['calls']} new calls, {judge.usage['cache_hits']} cached, ${judge.cost():.3f}")
    if changed:
        print(f"WARNING: uncommitted files: {changed}")


if __name__ == "__main__":
    main()
