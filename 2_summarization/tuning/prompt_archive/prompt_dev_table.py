"""Table of the small paired evals: per dataset, mean ROUGE-1/2/L, BERTScore, words, and meeting-by-meeting wins
against v0 (only meetings every listed variant finished). Synthetic also gets the B slice groups.

    .venv/bin/python 2_summarization/tuning/prompt_archive/prompt_dev_table.py v0 cap band caplight cap_p75
"""
import json
import os
import statistics as st
import sys

REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))))
ROOT = os.path.join(REPO, "2_summarization/tuning/results/prompt_dev")
GROUPS = {"Time": {"PLAN_CHANGE", "SELF_CORRECTION", "INTERLEAVED_TOPICS", "REASSIGNED_OR_DROPPED", "ACTION_REMOVED"},
          "People": {"ABSENT_DISCUSSED", "TASK_TO_ABSENT", "OFFERED_TAKEN_BY_OTHER", "VAGUE_NO_OWNER"},
          "Intent": {"SARCASM_AS_FACT", "UNAGREED_DECISION", "OFF_TOPIC_TANGENT"}}


def scenarios(mid):
    m = json.load(open(os.path.join(REPO, "5_data/synthetic/data/raw/meetings", mid + ".json")))
    return {e["scenario_id"].split("_", 1)[1] for e in m["edge_cases"]}


def main():
    variants = sys.argv[1:]
    for ds in ("ami", "synthetic"):
        data = {}
        for v in variants:
            p = os.path.join(ROOT, v, f"small_{ds}.json")
            if os.path.exists(p):
                data[v] = {m: x for m, x in json.load(open(p)).items() if "bertscore_f1" in x}
        if "v0" not in data:
            continue
        common = sorted(set.intersection(*(set(d) for d in data.values())))
        print(f"\n== {ds}: {len(common)} meetings")
        print(f"{'variant':9} {'R1':>6} {'R2':>6} {'RL':>6} {'BERT':>7} {'words':>6}  R1 wins  BERT wins")
        for v, d in data.items():
            mean = lambda k: st.mean(d[m][k] for m in common)  # noqa: E731
            w1 = sum(d[m]["rouge1"] > data["v0"][m]["rouge1"] for m in common)
            wb = sum(d[m]["bertscore_f1"] > data["v0"][m]["bertscore_f1"] for m in common)
            print(f"{v:9} {mean('rouge1'):6.3f} {mean('rouge2'):6.3f} {mean('rougeL'):6.3f} {mean('bertscore_f1'):7.4f} "
                  f"{mean('words'):6.0f}  {w1:2}/{len(common)}    {wb:2}/{len(common)}")
        if ds == "synthetic":
            print("B slice, ROUGE-1 / BERTScore:")
            sc = {m: scenarios(m) for m in common}
            for v, d in data.items():
                cells = []
                for g, tags in GROUPS.items():
                    ms = [m for m in common if sc[m] & tags]
                    if ms:
                        cells.append(f"{g} {st.mean(d[m]['rouge1'] for m in ms):.3f}/"
                                     f"{st.mean(d[m]['bertscore_f1'] for m in ms):.4f} ({len(ms)})")
                print(f"  {v:9} " + "  ".join(cells))


if __name__ == "__main__":
    main()
