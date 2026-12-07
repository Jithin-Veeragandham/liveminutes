"""Build the knowledge-base question-answer datasets (AMI and synthetic) in 5_data/qa/.

    .venv/bin/python 5_data/qa/build_qa.py                # write ami/*.jsonl and synthetic/*.jsonl
    .venv/bin/python 5_data/qa/build_qa.py --inputs DIR   # write the question-writing inputs (batches) to DIR

Each row is one question with its answer and where in the meeting the answer is (the gold evidence):
  AMI        answer = a sentence of AMI's human summary; evidence = the dialogue acts AMI links it to
             (extractive/<m>.summlink.xml). Same queries as the retrieval benchmark (6_evaluation/qa/ami_qa.py).
  synthetic  answer = a labelled fact of the meeting ("qa_facts"); evidence = the fact's evidence_segments.
             Tagged with the Storyboard B slice groups (Time / People / Intent) it touches.
The answers and evidence come from the corpora's own labels. The question wording (questions/*.json) was
written by Claude from the answer alone, as a teammate would ask it later; it is not human-reviewed.
Splits: AMI dev / eval (ami_scenario_split.json); synthetic dev / test (synthetic_splits.json). Train is left out:
nothing in the knowledge base is trained.
"""
import argparse
import json
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
REPO = os.path.dirname(os.path.dirname(HERE))
SYN = os.path.join(REPO, "5_data", "synthetic", "data")
QUESTIONS = os.path.join(HERE, "questions")

# Storyboard B slice (RELEASE_PLAN.md, deploy/gate): edge-case scenarios grouped as Time / People / Intent.
B_GROUPS = {
    "Time": {"PLAN_CHANGE", "SELF_CORRECTION", "INTERLEAVED_TOPICS", "REASSIGNED_OR_DROPPED", "ACTION_REMOVED"},
    "People": {"ABSENT_DISCUSSED", "TASK_TO_ABSENT", "OFFERED_TAKEN_BY_OTHER", "VAGUE_NO_OWNER"},
    "Intent": {"SARCASM_AS_FACT", "UNAGREED_DECISION", "OFF_TOPIC_TANGENT"},
}
# Fact types that are a B slice case by themselves (the scenario that produced them).
B_FACT_TYPES = {"plan_change": "Time", "action_item_removed": "Time", "absence": "People",
                "unagreed_proposal": "Intent"}
SYN_SPLITS = ("dev", "test")
AMI_SPLITS = ("dev", "eval")


def b_groups(scenario):
    """'F3_UNAGREED_DECISION' -> 'Intent' (or None)."""
    name = scenario.split("_", 1)[1]
    return next((g for g, names in B_GROUPS.items() if name in names), None)


# ---------------------------------------------------------------- synthetic
def synthetic_meetings(split):
    splits = json.load(open(os.path.join(SYN, "splits", "synthetic_splits.json")))
    for mid in splits["splits"][split]:
        yield json.load(open(os.path.join(SYN, "raw", "meetings", f"{mid}.json")))


def synthetic_rows(split, questions):
    rows = []
    for m in synthetic_meetings(split):
        seg = {s["id"]: s for s in m["segments"]}
        name = {p["label"]: p["name"] for p in m["participants"]}
        for f in m["qa_facts"]:
            ev = set(f["evidence_segments"])
            cases = [e for e in m["edge_cases"] if ev & set(e["segments"])]
            groups = {b_groups(e["scenario_id"]) for e in cases} | {B_FACT_TYPES.get(f["type"])}
            groups.discard(None)
            spans = sorted((seg[s]["start"], seg[s]["end"]) for s in f["evidence_segments"] if s in seg)
            rows.append({
                "id": f["id"], "dataset": "synthetic", "split": split, "meeting_id": m["meeting_id"],
                "series_id": m["series_id"], "stage": m["stage"],
                "question": questions.get(f["id"]), "answer": f["fact"], "answer_type": f["type"],
                "agreed": f["agreed"], "refers_to_meeting": f["refers_to_meeting"],
                "evidence_segments": f["evidence_segments"],
                "evidence": [f"[{seg[s]['start']:.1f}] {name.get(seg[s]['speaker'], seg[s]['speaker'])}: {seg[s]['text']}"
                             for s in f["evidence_segments"] if s in seg],
                "evidence_start": spans[0][0] if spans else None, "evidence_end": max(e for _, e in spans) if spans else None,
                "b_slice": sorted(groups), "edge_cases": sorted({e["scenario_id"] for e in cases}),
            })
    return rows


# ---------------------------------------------------------------- AMI
def ami_setup():
    sys.path.insert(0, os.path.join(REPO, "6_evaluation", "qa"))
    import run as R  # noqa: E402  (sets up the AMI and 4_qa import paths)
    R.fetch_data.fetch()
    return R


def ami_rows(R, split, questions):
    meetings = R.ami_split.load_split()[split]
    zip_path = os.path.join(R.ami_settings.RAW_DIR, R.fetch_data.load_manifest()["file"])
    dates = R.ami_qa.series_dates(meetings)
    acts = {}
    rows = []
    for q in R.ami_qa.load_queries(meetings, zip_path):
        if q.meeting_id not in acts:
            m = R.ami_qa.load_meeting(q.meeting_id, dates[q.meeting_id])
            acts[q.meeting_id] = {u.uid: u for u in m.utterances}
        found = [acts[q.meeting_id][u] for u in q.gold_uids if u in acts[q.meeting_id]]
        if not found:      # links to dialogue acts with no word times: not answerable, the benchmark skips them too
            continue
        found.sort(key=lambda u: u.start)
        rows.append({
            "id": q.query_id, "dataset": "ami", "split": split, "meeting_id": q.meeting_id,
            "series_id": q.meeting_id[:-1], "section": q.section,
            "question": questions.get(q.query_id), "answer": q.text,
            "evidence_dialogue_acts": q.gold_uids,
            "evidence": [f"[{u.start:.1f}] {u.speaker}: {u.text}" for u in found],
            "evidence_start": found[0].start, "evidence_end": found[-1].start,
            "b_slice": [],
        })
    return rows


# ---------------------------------------------------------------- write
def load_questions(name):
    path = os.path.join(QUESTIONS, f"{name}.json")
    return json.load(open(path)) if os.path.exists(path) else {}


def write(rows, path):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w") as f:
        for r in rows:
            f.write(json.dumps(r, ensure_ascii=False) + "\n")
    missing = sum(1 for r in rows if not r["question"])
    print(f"{os.path.relpath(path, REPO)}: {len(rows)} rows" + (f", {missing} without a question" if missing else ""))


def write_inputs(out_dir, R, batch_meetings=5):
    """Batches for the question writer: per meeting, the context and the answers (no transcript)."""
    os.makedirs(out_dir, exist_ok=True)
    batches = []
    for split in SYN_SPLITS:
        meetings = list(synthetic_meetings(split))
        for m in meetings:
            people = [f"{p['name']} ({p['role']}{', absent' if p['status'] != 'present' else ''})"
                      for p in m["participants"]]
            batches.append({"dataset": "synthetic", "meeting_id": m["meeting_id"],
                            "context": f"{m['provenance']['product']}; {m['stage']} meeting; people: {', '.join(people)}",
                            "answers": [{"id": f["id"], "type": f["type"], "answer": f["fact"],
                                         "refers_to_earlier_meeting": f["refers_to_meeting"] is not None}
                                        for f in m["qa_facts"]]})
    for split in AMI_SPLITS:
        by_meeting = {}
        for r in ami_rows(R, split, {}):
            by_meeting.setdefault(r["meeting_id"], []).append({"id": r["id"], "type": r["section"], "answer": r["answer"]})
        for mid, answers in by_meeting.items():
            batches.append({"dataset": "ami", "meeting_id": mid,
                            "context": "a TV remote control design project (AMI corpus); roles: Project Manager, "
                                       "Marketing Expert, User Interface designer, Industrial Designer; "
                                       f"meeting {'abcd'.index(mid[-1]) + 1} of 4",
                            "answers": answers})
    groups = {}
    for b in batches:
        groups.setdefault(b["dataset"], []).append(b)
    n = 0
    for dataset, items in groups.items():
        for i in range(0, len(items), batch_meetings):
            n += 1
            json.dump(items[i:i + batch_meetings], open(os.path.join(out_dir, f"{dataset}_{n:03d}.json"), "w"), indent=1)
    print(f"{n} batches in {out_dir}")


def main():
    p = argparse.ArgumentParser()
    p.add_argument("--inputs", help="write the question-writing batches to this folder instead")
    a = p.parse_args()
    R = ami_setup()
    if a.inputs:
        return write_inputs(a.inputs, R)
    sq, aq = load_questions("synthetic"), load_questions("ami")
    for split in SYN_SPLITS:
        write(synthetic_rows(split, sq), os.path.join(HERE, "synthetic", f"{split}.jsonl"))
    for split in AMI_SPLITS:
        write(ami_rows(R, split, aq), os.path.join(HERE, "ami", f"{split}.jsonl"))


if __name__ == "__main__":
    main()
