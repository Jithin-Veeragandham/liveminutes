"""Wrong owners on the Storyboard B "People" slice: the number the Week 7 action-item decision rule needs
(docs/ACTION_ITEMS.md section 7.5).

    .venv/bin/python 6_evaluation/action_items/owner_slice.py            # score, print the table, log the runs
    .venv/bin/python 6_evaluation/action_items/owner_slice.py --no-log
    .venv/bin/python 6_evaluation/action_items/owner_slice.py --report   # the table again, from the logged runs

Predictions: the latest logged run of each system on synthetic test (rules, zero-shot, Gemini seeds 42-46), read
from their predictions files and scored again with the same matching (settings.MATCHING: the cosine threshold, or
the LLM judge). The matches must equal the logged ones, or this stops. No model or evaluation setting is changed.

People slice: the synthetic test meetings tagged with at least one People edge case of the Storyboard B grouping
(PEOPLE below, the same as 2_summarization/tuning/all_models_table.py and the Week 11 slides): an absent person
discussed, a task to an absent person, a task offered then taken by someone else, a vague owner. Whole meetings,
as in the summary B slice: every gold task of those meetings counts.

Each matched item (a predicted item matched to a gold task):
  gold task names an owner      -> right (the predicted owner is that person) or wrong (someone else, or no owner)
  gold owner unclear, or none   -> counted on its own ("owner unclear")
  wrong owner rate    = wrong / matched items whose gold task names an owner
  owner unclear share = matched items whose gold owner is unclear or none / all matched items
None of the systems gives a confidence score, so every matched item counts.
95% intervals: bootstrap over meetings (B = 2000, numpy default_rng(0), percentile). For Gemini, a meeting's counts
are summed over its 5 seeds first, and the bootstrap resamples meetings, each with all its seeds (as report.py --prf).
"""
import argparse
import json
import os
import platform
import statistics
import sys
from datetime import datetime, timezone

import numpy as np

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import data  # noqa: E402
import metrics  # noqa: E402
import report  # noqa: E402
import score  # noqa: E402
import settings  # noqa: E402  (3_action_items/settings.py, on the path through score)
from common.device import pick_device  # noqa: E402

PEOPLE = {"ABSENT_DISCUSSED", "TASK_TO_ABSENT", "OFFERED_TAKEN_BY_OTHER", "VAGUE_NO_OWNER"}
LOG_DIR = os.path.join(settings.RESULTS_DIR, "owner_slice")
LOG = os.path.join(LOG_DIR, "results_log.jsonl")
FIELDS = ("matched", "named", "wrong", "wrong_no_owner", "unclear", "unclear_named")


def in_people_slice(meeting):
    """Edge-case ids carry the series feature ('F2_VAGUE_NO_OWNER'); the grouping uses the part after it."""
    return bool({scenario.split("_", 1)[1] for scenario, _ in meeting.edge_cases} & PEOPLE)


def owner_counts(meeting, preds, counts):
    """{field: n} for one meeting's matched items (counts: metrics.score_meeting), plus each item's details."""
    out, items = dict.fromkeys(FIELDS, 0), []
    for i, j, _ in counts.pairs:
        g, key = meeting.gold[j], metrics.owner_key(preds[i].get("owner"), meeting.people)
        out["matched"] += 1
        if g.owners:
            out["named"] += 1
            verdict = "right" if key in g.owners else "wrong"
            if verdict == "wrong":
                out["wrong"] += 1
                out["wrong_no_owner"] += key == ""
        else:
            out["unclear"] += 1
            out["unclear_named"] += key != ""
            verdict = "unclear"
        items.append({"gold_id": g.id, "gold": g.text, "gold_owners": sorted(g.owners), "pred": preds[i]["text"],
                      "pred_owner": preds[i].get("owner") or "", "verdict": verdict})
    return out, items


def rates(per_meeting, ids, B=2000, seed=0, level=0.95):
    """Wrong owner rate and owner unclear share over these meetings, with bootstrap intervals over meetings.
    per_meeting: {meeting id: {field: n}}."""
    rows = np.array([[per_meeting[m][f] for f in FIELDS] for m in ids], float)
    tot = rows.sum(axis=0)
    out = {"n_meetings": len(ids), **{f: int(v) for f, v in zip(FIELDS, tot)},
           "wrong_owner_rate": round(tot[2] / tot[1], 4) if tot[1] else None,
           "owner_unclear_share": round(tot[4] / tot[0], 4) if tot[0] else None}
    idx = np.random.default_rng(seed).integers(0, len(ids), size=(B, len(ids)))
    s = rows[idx].sum(axis=1)
    lo, hi = (1 - level) / 2 * 100, (1 + level) / 2 * 100
    for name, num, den in (("wrong_owner_rate", 2, 1), ("owner_unclear_share", 4, 0)):
        with np.errstate(divide="ignore", invalid="ignore"):
            v = s[:, num] / s[:, den]
        v = v[~np.isnan(v)]
        out[name + "_ci"] = [round(float(np.percentile(v, lo)), 4), round(float(np.percentile(v, hi)), 4)] if len(v) else None
    return out


def gold_counts(meetings):
    golds = [g for m in meetings for g in m.gold]
    return {"meetings": [m.id for m in meetings], "gold": len(golds), "gold_named": sum(1 for g in golds if g.owners),
            "gold_unclear": sum(1 for g in golds if not g.owners)}


# ================= scoring the logged runs =================

def score_run(meetings, source, embed, judge=None):
    """Score one logged run's predictions again and check the matches are the logged ones. judge: the LLM judge
    (score.make_judge()) when settings.MATCHING["method"] is "judge"."""
    logged = report.run_record(source["run_id"])
    path = os.path.join(score.REPO, source["predictions_file"])
    if score.sha256_file(path) != source["predictions_sha256"]:
        sys.exit(f"{path} changed since run {source['run_id']} logged it; not scoring")
    preds = score.load_predictions(path)
    per, items = {}, {}
    for m in meetings:
        p = preds.get(m.id, [])
        c = metrics.score_meeting(m, p, embed, settings.MATCHING["threshold"], judge)
        was = logged["per_meeting"][m.id]
        now = [(p[i]["text"], m.gold[j].text) for i, j, _ in c.pairs]
        if (c.tp, c.owner_ok, now) != (was["matched"], was["owner_ok"], [(x["pred"], x["gold"]) for x in was["pairs"]]):
            sys.exit(f"{source['run_id']} {m.id}: the matches differ from the logged run; not scoring")
        per[m.id], items[m.id] = owner_counts(m, p, c)
    return per, items


def record(source, name, meetings, info, slice_ids, per, device):
    commit, changed = score.git_state()
    matching = settings.MATCHING
    if matching.get("method") == "judge":
        matching = {**matching, "judge": score.judge_module().config()}
    cfg = {"slice": "Storyboard B People", "edge_cases": sorted(PEOPLE), "matching": matching,
           "confidence": "none: every matched item counts"}
    return {
        "run_id": datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ") + f"_{name}_synthetic_test_owner_people",
        "commit": commit, "uncommitted_changes": changed, "system": source["system"], "seed": source["config"].get("seed"),
        "data": "synthetic", "split": "test", "meetings": info["meetings"],
        "meetings_hash": score.short_hash(info["meetings"]),
        "data_hashes": {k: v for k, v in info.items() if k not in ("meetings", "source", "split")},
        "slice": gold_counts([m for m in meetings if m.id in slice_ids]),
        "source_run": source["run_id"], "predictions_file": source["predictions_file"],
        "predictions_sha256": source["predictions_sha256"], "config": cfg, "config_hash": score.short_hash(cfg),
        "metrics": {"people": rates(per, slice_ids), "all": rates(per, info["meetings"])},
        "per_meeting": per, "python": platform.python_version(), "packages": score.package_versions(),
        "hardware": score.hardware(device),
    }


def save(rec, items):
    os.makedirs(os.path.join(LOG_DIR, "runs"), exist_ok=True)
    with open(os.path.join(LOG_DIR, "runs", rec["run_id"] + ".json"), "w") as f:
        json.dump({**rec, "items": items}, f, indent=1)
    with open(LOG, "a") as f:
        f.write(json.dumps(rec) + "\n")


# ================= the table =================

NAMES = {"rules": "Rules", "zeroshot": "Zero-shot", "llm": "Gemini"}


def system_rows(records):
    """{system: {"people": {...}, "all": {...}}}: one record per system, or Gemini's seeds as mean, SD and a pooled
    interval."""
    by_system = {}
    for r in records:
        by_system.setdefault(r["system"], []).append(r)
    out = {}
    for system, recs in by_system.items():
        row = {}
        for part in ("people", "all"):
            ids = recs[0]["slice"]["meetings"] if part == "people" else recs[0]["meetings"]
            pooled = {m: {f: sum(r["per_meeting"][m][f] for r in recs) for f in FIELDS} for m in ids}
            cell = {**rates(pooled, ids), "seeds": len(recs)}
            for key in ("wrong_owner_rate", "owner_unclear_share", "matched", "named", "wrong", "wrong_no_owner",
                        "unclear", "unclear_named"):
                vals = [r["metrics"][part][key] for r in recs]
                cell[key + "_mean"] = statistics.mean(vals)
                cell[key + "_sd"] = statistics.stdev(vals) if len(vals) > 1 else 0.0
            row[part] = cell
        out[system] = row
    return out


def pct(x):
    return f"{100 * x:.1f}%"


def table(records):
    rows = system_rows(records)
    lines = ["| System | Part | Matched items | Gold names an owner | Wrong owner (no owner given) | Wrong owner rate "
             "[95% CI] | Gold owner unclear or none | Owner unclear share [95% CI] |", "|---|---|---|---|---|---|---|---|"]
    for part, label in (("people", "People slice"), ("all", "All synthetic test")):
        for system in ("rules", "zeroshot", "llm"):
            if system not in rows:
                continue
            c = rows[system][part]
            k = c["seeds"]

            def n(key):
                return f"{c[key + '_mean']:.1f}" if k > 1 else str(c[key + "_mean"])

            def r(key):
                sd = f" ± {pct(c[key + '_sd'])}" if k > 1 else ""
                ci = c[key + "_ci"]
                return f"{pct(c[key + '_mean'])}{sd} [{pct(ci[0])}, {pct(ci[1])}]"

            name = f"{NAMES[system]} ({k} seeds, mean ± SD)" if k > 1 else NAMES[system]
            lines.append(f"| {name} | {label} | {n('matched')} | {n('named')} | {n('wrong')} ({n('wrong_no_owner')}) | "
                         f"{r('wrong_owner_rate')} | {n('unclear')} | {r('owner_unclear_share')} |")
    return "\n".join(lines)


def latest_logged():
    """The newest logged record of each system and seed."""
    out = {}
    with open(LOG) as f:
        for line in f:
            r = json.loads(line)
            out[(r["system"], r["seed"])] = r
    return list(out.values())


def main():
    p = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    p.add_argument("--no-log", action="store_true")
    p.add_argument("--report", action="store_true", help="print the table from the logged runs, scoring nothing")
    a = p.parse_args()
    if a.report:
        print(table(latest_logged()))
        return
    meetings, info = data.load("synthetic", "test")
    slice_meetings = [m for m in meetings if in_people_slice(m)]
    slice_ids = [m.id for m in slice_meetings]
    g = gold_counts(slice_meetings)
    print(f"People slice: {len(slice_ids)} of {len(meetings)} synthetic test meetings, {g['gold']} gold tasks "
          f"({g['gold_named']} name an owner, {g['gold_unclear']} owner unclear or none): {', '.join(slice_ids)}")
    device = pick_device(settings.ZEROSHOT["device"])
    embed = metrics.Embedder(settings.MATCHING, settings.CACHE_DIR, device)
    runs = report.latest_per_seed({"synthetic": "test"})
    judge = score.make_judge()
    records = []
    for system in ("rules", "zeroshot", "llm"):
        by_seed = runs[(system, "synthetic")]
        for seed, source in sorted(by_seed.items(), key=lambda kv: kv[0] or 0):
            per, items = score_run(meetings, source, embed, judge)
            name = system + (f"_seed{seed}" if len(by_seed) > 1 else "")
            rec = record(source, name, meetings, info, slice_ids, per, device)
            records.append(rec)
            if not a.no_log:
                save(rec, items)
            print(f"{'logged' if not a.no_log else 'not logged'} {rec['run_id']}  from {source['run_id']}  "
                  f"commit {rec['commit'][:12]}")
            if rec["uncommitted_changes"]:
                print(f"WARNING: uncommitted files: {rec['uncommitted_changes']}")
    print()
    print(table(records))


if __name__ == "__main__":
    main()
