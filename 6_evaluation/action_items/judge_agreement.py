"""Does the LLM judge (judge.py) agree with the hand labels and with the dev matches at least 80% of the time?

    .venv/bin/python 6_evaluation/action_items/judge_agreement.py

Two sets, both with the gold split into one item per task (data.split_tasks):
  1. Hand labels: the 15 Gemini items Aatmaj labelled (manual_check_AMI.md; AMI eval, used here only for this
     check). Agreement: the judge's answer is the label's. "real task missing from the gold" and "not a real task":
     no gold task. "duplicate of a gold task": the gold task it duplicates (the closest one, as the file says).
  2. Dev pairs: every prediction of the rules and zero-shot dev runs (AMI dev, synthetic dev) in a meeting with gold
     tasks. Agreement: the judge matching (judge + one to one) gives the same result as the cosine matching (0.70,
     one to one): the same gold item, or no match. These are the matching's own decisions, not hand labels.
Rule, fixed before the first judge call: use the judge only if it agrees on at least 80% of the hand labels AND on
at least 80% of both sets together. Writes results/judge_agreement.json (every item, with the judge's reason).
"""
import json
import os
import re
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
REPO = os.path.dirname(os.path.dirname(HERE))
sys.path.insert(0, HERE)
sys.path.insert(0, os.path.join(REPO, "3_action_items"))
import data  # noqa: E402
import judge as judge_mod  # noqa: E402
import manual_check  # noqa: E402
import metrics  # noqa: E402
import score  # noqa: E402
import settings  # noqa: E402

RULE = 0.80
DEV_RUNS = ["20261120T175843Z_rules_ami_dev", "20261120T175847Z_zeroshot_ami_dev",
            "20261120T175849Z_rules_synthetic_dev", "20261120T175850Z_zeroshot_synthetic_dev"]
HAND_RUNS = {42: "20261206T181950Z_llm_seed42_ami_eval", 43: "20261206T181954Z_llm_seed43_ami_eval",
             44: "20261206T181956Z_llm_seed44_ami_eval", 45: "20261206T181957Z_llm_seed45_ami_eval",
             46: "20261206T181959Z_llm_seed46_ami_eval"}
OUT = os.path.join(settings.RESULTS_DIR, "judge_agreement.json")
MAX_NEW_CALLS = 600   # about 420 are needed; a stop, not a target


def hand_items():
    """(meeting, seed, item text, label, quoted closest gold) from the table of manual_check_AMI.md."""
    rows = []
    for line in open(manual_check.OUT, encoding="utf-8"):
        cells = [c.strip() for c in line.strip().strip("|").split("|")]
        if len(cells) == 7 and cells[0].isdigit():
            closest = re.match(r'"(.*)" \(\d\.\d+\)$', cells[4])
            rows.append((cells[1], int(cells[2]), cells[3], cells[6], closest.group(1) if closest else None))
    assert len(rows) == 15 and all(manual_check.CHECKED[(m, s)] == label for m, s, _, label, _ in rows)
    return rows


def hand_check(judge):
    meetings = {m.id: m for m in data.load("ami", "eval")[0]}
    preds = {s: score.load_predictions(os.path.join(settings.PREDICTIONS_DIR, r + ".json")) for s, r in HAND_RUNS.items()}
    out = []
    for mid, seed, text, label, closest in hand_items():
        assert text in [p["text"] for p in preds[seed][mid]], (mid, seed, text)
        gold = [g.match_text for g in meetings[mid].gold]
        want = None
        if label == "duplicate of a gold task":
            want = next(j for j, g in enumerate(meetings[mid].gold) if g.text == closest)
        got = judge.verdict(gold, text)
        reply = judge.ask(judge_mod.user_prompt(gold, text)) if gold else {"reason": "no gold tasks: no call"}
        out.append({"meeting": mid, "seed": seed, "item": text, "label": label,
                    "want": meetings[mid].gold[want].text if want is not None else None,
                    "judge": meetings[mid].gold[got].text if got is not None else None,
                    "reason": reply.get("reason"), "agree": got == want, "needs_call": bool(gold)})
    return out


def dev_check(judge, embed):
    out = []
    for run_id in DEV_RUNS:
        system, source = run_id.split("_")[1], run_id.split("_")[2]
        meetings = data.load(source, "dev")[0]
        preds = score.load_predictions(os.path.join(settings.PREDICTIONS_DIR, run_id + ".json"))
        judge.prefetch([([g.match_text for g in m.gold], p["text"]) for m in meetings for p in preds.get(m.id, [])])
        for m in meetings:
            items = preds.get(m.id, [])
            if not m.gold or not items:
                continue
            cos = {i: j for i, j, _ in metrics.score_meeting(m, items, embed, settings.MATCHING["threshold"]).pairs}
            jud = {i: j for i, j, _ in metrics.score_meeting(m, items, embed, None, judge).pairs}
            gold = [g.match_text for g in m.gold]
            for i, p in enumerate(items):
                raw = judge.verdict(gold, p["text"])
                out.append({"run": run_id, "system": system, "data": source, "meeting": m.id, "item": p["text"],
                            "cosine": m.gold[cos[i]].text if i in cos else None,
                            "judge": m.gold[jud[i]].text if i in jud else None,
                            "judge_raw": m.gold[raw].text if raw is not None else None,
                            "reason": judge.ask(judge_mod.user_prompt(gold, p["text"])).get("reason"),
                            "agree": cos.get(i) == jud.get(i)})
    return out


def share(rows):
    return {"agree": sum(r["agree"] for r in rows), "n": len(rows),
            "rate": round(sum(r["agree"] for r in rows) / len(rows), 4) if rows else None}


def main():
    judge = judge_mod.Judge(max_new_calls=MAX_NEW_CALLS)
    embed = metrics.Embedder(settings.MATCHING, settings.CACHE_DIR, "cpu")
    hand = hand_check(judge)
    dev = dev_check(judge, embed)
    summary = {"hand_labels": share(hand), "hand_labels_needing_a_call": share([r for r in hand if r["needs_call"]]),
               "dev_pairs": share(dev), "both": share(hand + dev),
               "dev_by_run": {r: share([d for d in dev if d["run"] == r]) for r in DEV_RUNS},
               "dev_cosine_matched": share([d for d in dev if d["cosine"]]),
               "dev_cosine_unmatched": share([d for d in dev if not d["cosine"]])}
    use = summary["hand_labels"]["rate"] >= RULE and summary["both"]["rate"] >= RULE
    summary["rule"] = f"hand labels >= {RULE:.0%} and both sets >= {RULE:.0%}"
    summary["use_judge"] = use
    summary["judge"] = judge_mod.config()
    summary["usage_this_run"] = {**judge.usage, "usd": round(judge.cost(), 4)}
    with open(OUT, "w") as f:
        json.dump({"summary": summary, "hand_labels": hand, "dev_pairs": dev}, f, indent=1)
    for k in ("hand_labels", "hand_labels_needing_a_call", "dev_pairs", "dev_cosine_matched", "dev_cosine_unmatched",
              "both"):
        s = summary[k]
        print(f"{k:28} {s['agree']}/{s['n']} = {s['rate']:.1%}")
    for r, s in summary["dev_by_run"].items():
        print(f"  {r:42} {s['agree']}/{s['n']} = {s['rate']:.1%}")
    print(f"rule: {summary['rule']} -> {'USE the judge' if use else 'keep the cosine matching'}")
    print(f"judge calls {judge.usage['calls']} new, {judge.usage['cache_hits']} cached; "
          f"tokens in {judge.usage['input_tokens']}, out {judge.usage['output_tokens']}; ${judge.cost():.3f}")
    print(f"wrote {os.path.relpath(OUT, REPO)}")


if __name__ == "__main__":
    main()
