"""All models, test split: metrics for every model, full (whole meeting) vs live (recursive, 120 s), with subsets:
synthetic B slice (Time / People / Intent) and feature tier, AMI gender mix and non-native groups.
Reads only logged runs (2_summarization/tuning/results/eval and eval_band). Seeds are averaged per meeting first.
"""
import glob
import json
import os
import statistics as st

REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
H = os.path.join(REPO, "2_summarization/tuning/results")
GROUPS = {"Time": {"PLAN_CHANGE", "SELF_CORRECTION", "INTERLEAVED_TOPICS", "REASSIGNED_OR_DROPPED", "ACTION_REMOVED"},
          "People": {"ABSENT_DISCUSSED", "TASK_TO_ABSENT", "OFFERED_TAKEN_BY_OTHER", "VAGUE_NO_OWNER"},
          "Intent": {"SARCASM_AS_FACT", "UNAGREED_DECISION", "OFF_TOPIC_TANGENT"}}

log = [(json.loads(l), os.path.join(H, "eval/runs")) for l in open(os.path.join(H, "eval/results_log.jsonl"))]
for f in sorted(glob.glob(os.path.join(H, "eval_band/seed*/results_log.jsonl"))):
    log += [(json.loads(l), os.path.join(os.path.dirname(f), "runs")) for l in open(f)]


def tag(r):
    t = r["run_id"].split("_")[2]
    return "-" if t in ("ami", "synthetic") else t


def chunk(r):
    m = r["config"]["model"]
    return m.get("chunk_seconds") if r["model"] != "bart" else m.get("window_seconds")


def has_bert(r):
    return "bertscore_f1" in r["metrics_mean"]


# (row label, mode label, predicate on a log record)
MODELS = [
    ("TextRank default (baseline)", "full", lambda r: r["model"] == "textrank" and tag(r) == "-" and r["mode"] == "full"),
    ("TextRank default (baseline)", "live 120s", lambda r: r["model"] == "textrank" and tag(r) == "default" and chunk(r) == 120),
    ("TextRank tuned", "full", lambda r: r["model"] == "textrank" and tag(r) == "tuned" and r["mode"] == "full"),
    ("TextRank tuned", "live 120s", lambda r: r["model"] == "textrank" and tag(r) == "tuned" and r["mode"] == "recursive" and chunk(r) == 120),
    ("BART tuned", "full", lambda r: r["model"] == "bart" and tag(r) == "tuned" and r["mode"] == "full"),
    ("BART tuned", "live 120s", lambda r: r["model"] == "bart" and tag(r) == "every120s"),
    ("BART tuned", "live 180s", lambda r: r["model"] == "bart" and tag(r) == "tuned" and r["mode"] == "recursive"),
    ("Gemini, v0 prompt (release)", "full", lambda r: r["model"] == "llm" and tag(r) == "-" and r["mode"] == "full"),
    ("Gemini, v0 prompt (release)", "live 120s", lambda r: r["model"] == "llm" and tag(r) == "120s"),
    ("Gemini, band prompt (new)", "live 120s", lambda r: r["model"] == "llm" and tag(r) == "band"),
]


def per_meeting(name, mode, pred, ds):
    recs = [(r, d) for r, d in log if r["dataset"] == ds and pred(r) and has_bert(r)]
    if not recs:
        return None, 0
    out = {}
    for r, d in recs:
        run = json.load(open(os.path.join(d, r["run_id"] + ".json")))
        for seed in run["per_seed_runs"].values():
            for m, s in seed["per_meeting"].items():
                out.setdefault(m, []).append(s)
    groups = recs[0][0]["meeting_groups"]
    return ({m: {k: st.mean(x[k] for x in v) for k in ("rouge1", "bertscore_f1")} for m, v in out.items()}, groups), len(recs)


def cell(pm, ms):
    return f"{st.mean(pm[m]['rouge1'] for m in ms):.3f} / {st.mean(pm[m]['bertscore_f1'] for m in ms):.3f}" if ms else "–"


print("| Model | Mode | Seeds | AMI R-1 / BERT | Synthetic R-1 / BERT | Time | People | Intent | F1 | F2 | F3 | AMI all-male | AMI all-female | AMI mixed |")
print("|---|---|---|---|---|---|---|---|---|---|---|---|---|---|")
for name, mode, pred in MODELS:
    (a, n_a), (s, n_s) = per_meeting(name, mode, pred, "ami"), per_meeting(name, mode, pred, "synthetic")
    row = [name, mode, str(max(n_a, n_s))]
    row.append(cell(a[0], list(a[0])) if a else "–")
    row.append(cell(s[0], list(s[0])) if s else "–")
    if s:
        pm, g = s
        for grp, tags in GROUPS.items():
            row.append(cell(pm, [m for m in pm if {t.split("_", 1)[1] for t in g[m]["scenario"]} & tags]))
        for f in ("F1", "F2", "F3"):
            row.append(cell(pm, [m for m in pm if g[m]["feature"] == f]))
    else:
        row += ["–"] * 6
    if a:
        pm, g = a
        for gm in ("all_male", "all_female", "mixed"):
            row.append(cell(pm, [m for m in pm if g[m].get("gender_mix") == gm]))
    else:
        row += ["–"] * 3
    print("| " + " | ".join(row) + " |")
