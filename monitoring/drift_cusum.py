"""Drift detector for the live summaries (MONITORING.md, "Drift"): a one-sided CUSUM.

Two signals, same statistic:

  test    per-meeting BERTScore F1 of the live summary (Gemini, live 120 s) on the test split, from the logged
          eval runs (2_summarization/tuning/results; seeds averaged per meeting). Lower is worse, so the CUSUM
          accumulates drops below the reference mean:
              z_t = (x_t - mu) / sigma          (mu, sigma per dataset, from the reference meetings)
              S_t = max(0, S_{t-1} + (-z_t) - k)    alarm when S_t > h
          k = delta / sigma and h = lambda / sigma; we use k = 0.5, h = 5 (a shift of 1 sigma is found in ~10
          meetings; with no shift a false alarm comes about once in ~900 meetings for normal data).
          Two runs:
            A "in control": the 40 test meetings with the deployed prompt (band). Expected: no alarm.
            B "replayed change": the same 40, then the same meetings as the previous prompt (v0) answered them:
              a real, measured change of the model's behaviour on identical inputs (what a silent model update
              behind the same name would look like). Expected: an alarm, and we report after how many meetings.
  prod    per-meeting share of summary points that people edited or deleted, from the meetings' edit logs
          (sessions/<id>/edits.jsonl) and notes (notes.json). Higher is worse (upper-sided CUSUM). Needs
          MIN_N meetings before its baseline means anything; below that it only reports the rates.

On an alarm, --act runs the trigger's first action (MONITORING.md, "Trigger"): it switches the live notes to the
deterministic baseline, with the alarm as the reason. That switch is logged by the bridge and emails the alert
address (deploy/terraform/monitoring.tf, "notes fell back to the baseline"). A person then decides what next.

Run (repo root):
  .venv/bin/python monitoring/drift_cusum.py test
      -> monitoring/drift_cusum_test.json (+ a summary on stdout)
  .venv/bin/python monitoring/drift_cusum.py test --act      (on alarm: deploy/scripts/notes_engine.sh baseline)
  python3 drift_cusum.py prod <sessions dir>          (standard library only: runs on the server as is)
      -> JSON on stdout (saved as monitoring/drift_cusum_prod.json): per-meeting counts only, no content
  python3 drift_cusum.py prod <sessions dir> --act    (on the server, daily: deploy/vm/up.sh installs the timer;
                                                     on alarm: switches the bridge at localhost:8776 itself)
"""
import json
import os
import re
import statistics as st
import subprocess
import sys
import urllib.request

K, H = 0.5, 5.0          # in units of the reference sigma: delta = K * sigma, lambda = H * sigma
MIN_N = 20               # meetings before a baseline (and so an alarm) counts
HERE = os.path.dirname(os.path.abspath(__file__))
REPO = os.path.dirname(HERE)


def cusum(values, mu, sigma, lower=True, k=K, h=H):
    """One-sided CUSUM. lower=True: alarms on drops below mu. Returns (S per step, index of first alarm or None)."""
    s, path, alarm = 0.0, [], None
    for i, x in enumerate(values):
        z = (x - mu) / sigma
        s = max(0.0, s + ((-z) if lower else z) - k)
        path.append(round(s, 3))
        if alarm is None and s > h:
            alarm = i
    return path, alarm


def fall_back(reason, local_bridge=False):
    """The trigger's first action: switch the live notes to the baseline. local_bridge: we run on the server."""
    print(f"ACTION: switching the live notes to the baseline ({reason})", flush=True)
    if local_bridge:
        req = urllib.request.Request("http://localhost:8776/live/api/notes-engine", method="POST",
                                     data=json.dumps({"engine": "baseline", "reason": reason}).encode(),
                                     headers={"Content-Type": "application/json"})
        print(urllib.request.urlopen(req, timeout=60).read().decode())
    else:
        subprocess.run(["bash", os.path.join(REPO, "deploy", "scripts", "notes_engine.sh"), "baseline", reason],
                       check=True)


# ================= test split =================

def test_split(act=False):
    sys.path.insert(0, os.path.join(REPO, "2_summarization", "tuning"))
    import all_models_table as t
    rows = {name: pred for name, mode, pred in t.MODELS if mode == "live 120s"}
    deployed, previous = "Gemini, band prompt (new)", "Gemini, v0 prompt (release)"
    streams, ref = {"deployed": [], "previous": []}, {}
    for ds in ("ami", "synthetic"):
        (pm_new, _), seeds_new = t.per_meeting(deployed, "live 120s", rows[deployed], ds)
        (pm_old, _), seeds_old = t.per_meeting(previous, "live 120s", rows[previous], ds)
        meetings = sorted(set(pm_new) & set(pm_old))
        scores = [pm_new[m]["bertscore_f1"] for m in meetings]
        ref[ds] = {"mu": st.mean(scores), "sigma": st.stdev(scores), "n": len(scores),
                   "seeds_deployed": seeds_new, "seeds_previous": seeds_old}
        for m in meetings:
            streams["deployed"].append((ds, m, pm_new[m]["bertscore_f1"]))
            streams["previous"].append((ds, m, pm_old[m]["bertscore_f1"]))

    def run(stream):
        # standardise per dataset (AMI and synthetic sit at different levels), then one CUSUM over the stream
        z = [(x - ref[ds]["mu"]) / ref[ds]["sigma"] for ds, _, x in stream]
        path, alarm = cusum(z, 0.0, 1.0, lower=True)
        return path, alarm

    a_path, a_alarm = run(streams["deployed"])
    b_stream = streams["deployed"] + streams["previous"]
    b_path, b_alarm = run(b_stream)
    change_at = len(streams["deployed"])
    out = {
        "signal": "per-meeting BERTScore F1 of the live summary (Gemini, live 120 s), test split, seeds averaged",
        "statistic": "one-sided (lower) CUSUM on per-dataset z-scores",
        "k_sigma": K, "h_sigma": H, "min_n": MIN_N,
        "reference": {ds: {**r, "delta": round(K * r["sigma"], 4), "lambda": round(H * r["sigma"], 4),
                           "mu": round(r["mu"], 4), "sigma": round(r["sigma"], 4)} for ds, r in ref.items()},
        "A_in_control": {"meetings": len(a_path), "max_S": max(a_path), "alarm_at": a_alarm,
                         "S": a_path},
        "B_replayed_change": {"meetings": len(b_path), "change_at": change_at, "alarm_at": b_alarm,
                              "delay_meetings": (b_alarm - change_at + 1) if b_alarm is not None else None,
                              "mean_before": round(st.mean(x for _, _, x in streams["deployed"]), 4),
                              "mean_after": round(st.mean(x for _, _, x in streams["previous"]), 4),
                              "S": b_path},
        "order": [f"{ds}:{m}" for ds, m, _ in streams["deployed"]],
    }
    path = os.path.join(HERE, "drift_cusum_test.json")
    with open(path, "w") as f:
        json.dump(out, f, indent=1)
    print("reference (deployed prompt, " + ", ".join(
        "%s: n=%d, mu=%.4f, sigma=%.4f" % (ds, r["n"], r["mu"], r["sigma"]) for ds, r in ref.items()) + ")")
    print(f"k = {K} sigma, h = {H} sigma  ->  " + "; ".join(
        f"{ds}: delta = {K * r['sigma']:.4f}, lambda = {H * r['sigma']:.4f} BERTScore" for ds, r in ref.items()))
    print(f"A in control: {len(a_path)} meetings, max S = {max(a_path):.2f}, alarm: {a_alarm}")
    print(f"B replayed change at meeting {change_at + 1}: mean {out['B_replayed_change']['mean_before']} -> "
          f"{out['B_replayed_change']['mean_after']}; alarm at meeting "
          f"{b_alarm + 1 if b_alarm is not None else None}, delay {out['B_replayed_change']['delay_meetings']} meetings")
    print(f"wrote {os.path.relpath(path, REPO)}")
    if b_alarm is not None:
        print(f"ALARM: summary quality (BERTScore) dropped; CUSUM S = {b_path[b_alarm]:.1f} > h = {H:g} at meeting "
              f"{b_alarm + 1}, {out['B_replayed_change']['delay_meetings']} meetings after the change")
        if act:
            fall_back(f"drift alarm (test-split replay): BERTScore CUSUM {b_path[b_alarm]:.1f} > {H:g} at meeting "
                      f"{b_alarm + 1}")


# ================= production: how much of the summary people corrected =================

def sentences(summary):
    """The summary as points, as the meeting page shows them (same rule as 1_ingestion/ui/live_notes.sentences;
    copied so this runs with the standard library only, on the server)."""
    out = []
    for para in re.split(r"\n\s*\n|\n", summary or ""):
        para = " ".join(para.split())
        for s in re.split(r"(?<=[.!?])\s+(?=[A-Z0-9\"'(])", para):
            s = s.strip()
            if not s:
                continue
            if out and len(s.split()) < 4:
                out[-1] += " " + s
            else:
                out.append(s)
    return out


def ask_votes(folder):
    """Ask-panel feedback in one meeting (sessions/<id>/ask.jsonl, 1_ingestion/ui/askfeedback.py): answers given,
    and each person's latest vote per answer. Reported next to the edit rate; not part of the CUSUM yet."""
    p, answers, latest = os.path.join(folder, "ask.jsonl"), 0, {}
    if os.path.isfile(p):
        for line in open(p):
            try:
                r = json.loads(line)
            except ValueError:
                continue
            if r.get("op") == "answer":
                answers += 1
            elif r.get("op") == "feedback":
                latest[(r.get("id"), r.get("who"))] = r.get("vote")
    vals = list(latest.values())
    return answers, vals.count("up"), vals.count("down")


def prod(sessions, act=False):
    rows, ask = [], {"answers": 0, "up": 0, "down": 0}
    for name in sorted(os.listdir(sessions)):
        if name.startswith("bot_") and os.path.isdir(os.path.join(sessions, name)):
            a, up, down = ask_votes(os.path.join(sessions, name))
            ask["answers"] += a
            ask["up"] += up
            ask["down"] += down
    for name in sorted(os.listdir(sessions)):
        d = os.path.join(sessions, name)
        notes_path, edits_path = os.path.join(d, "notes.json"), os.path.join(d, "edits.jsonl")
        if not name.startswith("bot_") or not os.path.isfile(notes_path):
            continue   # no live notes (no LLM output to judge)
        with open(notes_path) as f:
            notes = json.load(f)
        points = len(sentences(notes.get("summary", "")))
        touched, approved = set(), False
        if os.path.isfile(edits_path):
            for line in open(edits_path):
                e = json.loads(line)
                if e.get("kind") == "summary" and e.get("op") in ("update", "delete") and e.get("field") in ("text", "deleted"):
                    touched.add(e.get("item"))
                if e.get("kind") == "minutes" and e.get("op") == "approve":
                    approved = True
        rows.append({"meeting": name, "updated_ms": notes.get("updated_ms"), "summary_points": points,
                     "points_edited_or_deleted": len(touched), "approved": approved,
                     "edit_rate": round(len(touched) / points, 3) if points else None})
    rows.sort(key=lambda r: r["updated_ms"] or 0)
    rates = [r["edit_rate"] for r in rows if r["edit_rate"] is not None]
    ask["down_share"] = round(ask["down"] / (ask["up"] + ask["down"]), 3) if ask["up"] + ask["down"] else None
    out = {"signal": "share of summary points people edited or deleted, per meeting", "meetings": len(rows),
           "min_n": MIN_N, "rows": rows, "ask_feedback": ask}
    if len(rates) >= MIN_N:
        ref = rates[:MIN_N]
        mu, sigma = st.mean(ref), max(st.stdev(ref), 0.01)
        path, alarm = cusum(rates, mu, sigma, lower=False)
        out.update(mu=round(mu, 4), sigma=round(sigma, 4), S=path, alarm_at=alarm)
        if alarm is not None and act:
            print(json.dumps(out, indent=1))
            fall_back(f"drift alarm (live app): summary edit rate CUSUM {path[alarm]:.1f} > {H:g} at meeting "
                      f"{alarm + 1} of {len(rates)}", local_bridge=True)
            return
    else:
        out["status"] = f"{len(rates)} meetings with live notes: under {MIN_N}, so no baseline yet (rates only)"
    print(json.dumps(out, indent=1))


if __name__ == "__main__":
    act = "--act" in sys.argv
    args = [a for a in sys.argv[1:] if a != "--act"]
    if args[:1] == ["test"]:
        test_split(act)
    elif len(args) >= 2 and args[0] == "prod":
        prod(args[1], act)
    else:
        sys.exit(__doc__)
