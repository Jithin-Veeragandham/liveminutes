"""Deploy gate: checks the logged test-set metrics of the engine being deployed, and blocks the deploy unless all
checks pass (or someone overrides it, with a reason, after approval).

    python deploy/gate/gate.py --engine llm                    # exit 0 = pass, 1 = fail
    python deploy/gate/gate.py --engine baseline
    python deploy/gate/gate.py --engine llm --override "ROUGE dip accepted for the demo, approved by <name>"
    python deploy/gate/gate.py --fingerprint                   # print the current fingerprints (after new evals)

What it checks (thresholds in gate.json; every number comes from the logged runs, nothing is re-run):
  llm       the release decision rule (RELEASE_PLAN.md section 2), live mode 120 s, test split:
            summary      beats the TextRank default baseline on ROUGE-1 and BERTScore, AMI and synthetic
            storyboard   on the B slice (Time / People / Intent), at least as good as every other architecture
                         (TextRank tuned, BART tuned) on ROUGE-1 and BERTScore
            regression   no worse than the previous release prompt (v0) by more than the tolerance
            fairness     AMI ROUGE-1 gap between gender groups within the limit
            action items mean F1 over seeds at least the rules and zero-shot baselines', AMI eval and synthetic test
  baseline  the rollback engine: tuned TextRank over the meeting so far + the phrase rules
            summary      tuned TextRank (full mode = what the live engine ends with) beats the TextRank default
            storyboard   on the B slice, beats the TextRank default
            action items rules F1 at least the floors in gate.json
  both      fresh: the code that decides the output (prompt, schema, model; or the baseline code and settings) has
            the fingerprint the metrics were measured with. Changed since? Re-run the evals, then update
            gate.json "fingerprints" (--fingerprint prints them).

Override: --override "<reason>" turns a fail into a pass, prints every failed check with the reason given, and
writes an override record (deploy/gate/overrides.jsonl, and the GitHub job summary). The GitHub workflow only
offers it behind the "gate-override" environment, which needs a reviewer's approval.
"""
import argparse
import hashlib
import importlib.util
import json
import os
import statistics
import subprocess
import sys
from datetime import datetime, timezone

HERE = os.path.dirname(os.path.abspath(__file__))
REPO = os.path.dirname(os.path.dirname(HERE))
CONFIG = os.path.join(HERE, "gate.json")
ACTION_LOG = os.path.join(REPO, "6_evaluation", "action_items", "results", "results_log.jsonl")
OVERRIDES = os.path.join(HERE, "overrides.jsonl")


def load(name, path):
    spec = importlib.util.spec_from_file_location(name, path)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


# ================= fingerprints: what decides each engine's output =================

def sha(*parts):
    h = hashlib.sha256()
    for p in parts:
        h.update(p.encode() if isinstance(p, str) else json.dumps(p, sort_keys=True).encode())
    return h.hexdigest()[:16]


def read(rel):
    with open(os.path.join(REPO, rel), encoding="utf-8") as f:   # not the OS default (cp1252 on Windows): same fingerprint everywhere
        return f.read()


def fingerprints():
    summ = os.path.join(REPO, "2_summarization")
    sys.path.insert(0, summ)
    try:
        llm = load("gate_llm_summarizer", os.path.join(summ, "llm", "summarizer.py"))
        settings = load("gate_summ_settings", os.path.join(summ, "settings.py"))
    finally:
        sys.path.remove(summ)
    # Not provider/model: those come from the environment (.env). The deployed model is checked separately
    # (deployed_model() against the model of the logged runs).
    cfg = {k: settings.LLM.get(k) for k in ("context_lines", "effort", "max_tokens")}
    sys.path.insert(0, os.path.join(REPO, "1_ingestion"))
    try:
        baseline = load("gate_notes_baseline", os.path.join(REPO, "1_ingestion", "notes_baseline.py"))
    finally:
        sys.path.pop(0)
    rules_cfg = load("gate_ai_settings", os.path.join(REPO, "3_action_items", "settings.py")).RULES
    return {
        "llm": sha(llm.SYSTEM, llm.SCHEMA, cfg, settings.LLM_LIVE_SUMMARY_RANGE),
        "baseline": sha(read("2_summarization/baselines/textrank.py"), read("3_action_items/baselines/rules.py"),
                        read("3_action_items/common/due.py"), baseline.TEXTRANK, rules_cfg),
    }


def deployed_model():
    """provider:model the VM runs (deploy/vm/up.sh writes them into its .env)."""
    text = read("deploy/vm/up.sh")
    get = lambda key: next((l.split("=", 1)[1].strip() for l in text.splitlines() if l.startswith(key + "=")), "")
    return f"{get('LIVEMINUTES_LLM_PROVIDER')}:{get('LIVEMINUTES_LLM_MODEL')}"


def measured_models(name):
    """The model_version of every logged test run of this row (all_models_table.MODELS)."""
    table = load("gate_all_models_m", os.path.join(REPO, "2_summarization", "tuning", "all_models_table.py"))
    pred = next(p for n, m, p in table.MODELS if (n, m) == tuple(name))
    return sorted({r["model_version"] for r, _ in table.log if pred(r)})


# ================= metrics =================

def summary_rows():
    path = os.path.join(REPO, "2_summarization", "tuning", "all_models_table.py")
    rows = load("gate_all_models", path).scores()
    return {(r["name"], r["mode"]): r for r in rows}


def action_item_f1():
    """{(system, data): mean F1 over seeds}, newest run per (system, data, seed), AMI eval and synthetic test."""
    split = {"ami": "eval", "synthetic": "test"}
    latest = {}
    for line in open(ACTION_LOG):
        r = json.loads(line)
        if r["split"] != split.get(r["data"]) or r["metrics"].get("f1") is None:
            continue
        seed = r["config"].get("seed")
        latest[(r["system"], r["data"], seed)] = r   # the log is in time order: the newest wins
    out = {}
    for (system, data, _), r in latest.items():
        out.setdefault((system, data), []).append(r["metrics"]["f1"])
    return {k: statistics.mean(v) for k, v in out.items()}


# ================= checks =================

class Gate:
    def __init__(self):
        self.checks = []

    def check(self, group, name, ok, detail):
        self.checks.append({"group": group, "check": name, "ok": bool(ok), "detail": detail})

    def compare(self, group, name, value, other, other_name, tolerance=0.0, higher=True):
        if value is None or other is None:
            self.check(group, name, False, f"no logged result ({'candidate' if value is None else other_name})")
            return
        ok = value >= other - tolerance if higher else value <= other + tolerance
        sign = ">=" if higher else "<="
        tol = f" - {tolerance}" if tolerance else ""
        self.check(group, name, ok, f"{value:.3f} {sign} {other_name} {other:.3f}{tol}")

    @property
    def failed(self):
        return [c for c in self.checks if not c["ok"]]


def metric(row, column, key):
    return ((row or {}).get(column) or {}).get(key)


METRICS = {"rouge1": "ROUGE-1", "bertscore_f1": "BERTScore"}


def gate_llm(g, cfg, rows, ai):
    c = cfg["llm"]
    cand = rows.get(tuple(c["candidate"]))
    if cand is None:
        g.check("results", "candidate results logged", False, f"no logged runs for {c['candidate']}")
        return
    deployed, measured = deployed_model(), measured_models(c["candidate"])
    g.check("fresh", "deployed model is the measured one", measured == [deployed],
            f"deploys {deployed}; metrics measured with {', '.join(measured) or 'nothing'}")
    base = rows.get(tuple(c["baseline"]))
    for ds in ("ami", "synthetic"):
        for key, label in METRICS.items():
            g.compare("summary", f"{label} {ds} beats {c['baseline'][0]}", metric(cand, ds, key),
                      metric(base, ds, key), c["baseline"][0])
    for other in c["storyboard_rivals"]:
        rival = rows.get(tuple(other))
        for grp in ("Time", "People", "Intent"):
            for key, label in METRICS.items():
                g.compare("storyboard", f"B slice {grp} {label} vs {other[0]}", metric(cand, grp, key),
                          metric(rival, grp, key), other[0], c["storyboard_tolerance"])
    prev = rows.get(tuple(c["previous_release"]))
    for ds in ("ami", "synthetic"):
        for key, label in METRICS.items():
            g.compare("regression", f"{label} {ds} vs previous release", metric(cand, ds, key),
                      metric(prev, ds, key), c["previous_release"][0], c["regression_tolerance"])
    gender = [metric(cand, gm, "rouge1") for gm in ("all_male", "all_female", "mixed")]
    gender = [x for x in gender if x is not None]
    gap = max(gender) - min(gender) if gender else None
    g.compare("fairness", "AMI ROUGE-1 gap between gender groups", gap, c["max_gender_gap"], "limit", higher=False)
    for ds in ("ami", "synthetic"):
        for rival in ("rules", "zeroshot"):
            g.compare("action items", f"F1 {ds} vs {rival}", ai.get(("llm", ds)), ai.get((rival, ds)), rival)


def gate_baseline(g, cfg, rows, ai):
    c = cfg["baseline"]
    cand, base = rows.get(tuple(c["candidate"])), rows.get(tuple(c["baseline"]))
    for ds in ("ami", "synthetic"):
        for key, label in METRICS.items():
            g.compare("summary", f"{label} {ds} beats {c['baseline'][0]}", metric(cand, ds, key),
                      metric(base, ds, key), c["baseline"][0])
    for grp in ("Time", "People", "Intent"):
        g.compare("storyboard", f"B slice {grp} ROUGE-1 vs {c['baseline'][0]}", metric(cand, grp, "rouge1"),
                  metric(base, grp, "rouge1"), c["baseline"][0])
    for ds, floor in c["rules_f1_floor"].items():
        g.compare("action items", f"rules F1 {ds} at least the floor", ai.get(("rules", ds)), floor, "floor")


def run(engine, cfg):
    g = Gate()
    now = fingerprints()[engine]
    pinned = cfg["fingerprints"].get(engine)
    g.check("fresh", "metrics measured on this code", now == pinned,
            f"fingerprint {now}" + ("" if now == pinned else f", metrics were measured on {pinned}: the "
                                    f"{engine} code or settings changed since. Re-run the evals, then update gate.json"))
    rows, ai = summary_rows(), action_item_f1()
    (gate_llm if engine == "llm" else gate_baseline)(g, cfg, rows, ai)
    return g


# ================= report =================

def report(engine, g, override, who):
    lines = [f"## Deploy gate: {engine}", ""]
    if not g.failed:
        lines.append(f"**PASS**: all {len(g.checks)} checks passed.")
    elif override:
        lines.append(f"**OVERRIDDEN**: {len(g.failed)} of {len(g.checks)} checks failed; deploy allowed by {who}. "
                     f"Reason: {override}")
    else:
        lines.append(f"**FAIL**: {len(g.failed)} of {len(g.checks)} checks failed. The deploy is blocked. To deploy "
                     f"anyway, run it again with an override reason (needs approval).")
    lines += ["", "| | Group | Check | Result |", "|---|---|---|---|"]
    for c in sorted(g.checks, key=lambda c: c["ok"]):
        lines.append(f"| {'✅' if c['ok'] else '❌'} | {c['group']} | {c['check']} | {c['detail']} |")
    return "\n".join(lines)


def git(*cmd):
    return subprocess.run(["git", *cmd], cwd=REPO, capture_output=True, text=True).stdout.strip()


def main():
    p = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    p.add_argument("--engine", choices=["llm", "baseline"])
    p.add_argument("--override", default="", help="deploy even if checks fail; the reason is logged")
    p.add_argument("--who", default=os.environ.get("GITHUB_ACTOR") or os.environ.get("USER", "unknown"))
    p.add_argument("--json", help="also write the result here")
    p.add_argument("--config", default=CONFIG, help="gate settings (default: gate.json next to this file)")
    p.add_argument("--no-record", action="store_true", help="don't append an override to overrides.jsonl")
    p.add_argument("--fingerprint", action="store_true", help="print the current fingerprints and exit")
    a = p.parse_args()
    if a.fingerprint:
        print(json.dumps(fingerprints(), indent=1))
        return 0
    if not a.engine:
        p.error("--engine is required")
    with open(a.config) as f:
        cfg = json.load(f)
    g = run(a.engine, cfg)
    text = report(a.engine, g, a.override.strip(), a.who)
    print(text)
    if os.environ.get("GITHUB_STEP_SUMMARY"):
        with open(os.environ["GITHUB_STEP_SUMMARY"], "a") as f:
            f.write(text + "\n")
    passed = not g.failed
    result = {"time": datetime.now(timezone.utc).isoformat(timespec="seconds"), "engine": a.engine,
              "commit": git("rev-parse", "HEAD"), "passed": passed, "overridden": bool(g.failed and a.override.strip()),
              "who": a.who, "reason": a.override.strip(), "failed": g.failed, "checks": len(g.checks)}
    if a.json:
        with open(a.json, "w") as f:
            json.dump(result, f, indent=1)
    if g.failed and a.override.strip():
        if a.no_record:
            return 0
        with open(OVERRIDES, "a") as f:
            f.write(json.dumps(result) + "\n")
        return 0
    return 0 if passed else 1


if __name__ == "__main__":
    sys.exit(main())
