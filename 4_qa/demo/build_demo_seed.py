"""Build the demo set the knowledge base can preload: the 20 synthetic TEST meetings as approved-minutes records.

    .venv/bin/python 4_qa/demo/build_demo_seed.py        # writes 4_qa/demo/synthetic_demo.json

Why these: the synthetic meetings are invented (no real people), and 5_data/qa/synthetic/test.jsonl has 409
questions about exactly these meetings with their known answers, so a demo question can be checked.
Each record has the shape the app produces when minutes are approved (docs/INTEGRATION.md section 4):
transcript (with line ids), the meeting's decisions as approved summary items, and its live action items (with
owners). Instead of a fixed date each meeting has `days_ago`; the bridge turns it into a date when it loads the set,
so "last week" and "last time" keep working whenever the demo runs (each team's 4 meetings are 2 days apart,
the most recent team ends yesterday).
"""
import json
import os
import re

HERE = os.path.dirname(os.path.abspath(__file__))
REPO = os.path.dirname(os.path.dirname(HERE))
SYN = os.path.join(REPO, "5_data", "synthetic", "data")
OUT = os.path.join(HERE, "synthetic_demo.json")
SPACE = "Demo: synthetic"


def record(m, days_ago):
    name = {p["label"]: p["name"] for p in m["participants"]}
    seg = {s["id"]: s for s in m["segments"]}
    product = re.sub(r"^(a|an|the) ", "", m["provenance"]["product"])
    actions = []
    for a in m["action_items"]:
        if a["status"] == "dropped":
            continue
        lines = sorted({h["segment"] for h in a.get("history", []) if h.get("segment") in seg})
        actions.append({"id": a["id"], "text": a["description"], "owner": name.get(a["owner"], "") if a["owner"] else "",
                        "due": "", "status": "pending", "source_line_ids": lines, "version": 1})
    return {
        "meeting_id": "seed-" + m["meeting_id"], "space": SPACE, "days_ago": days_ago,
        "title": f"{product[0].upper()}{product[1:]}: {m['stage']} meeting",
        "duration_s": m["duration_sec"], "demo": False, "sample": False,
        "attendees": [p["name"] for p in m["participants"] if p["status"] == "present"],
        "approval": {"mode": "demo dataset"},
        "summary": [{"id": f"d{n}", "text": t, "type": "decision", "source_line_ids": [], "version": 1}
                    for n, t in enumerate(m["summary"].get("decisions", []), 1)],
        "actions": actions,
        "transcript": [{"id": s["id"], "speaker": name.get(s["speaker"], s["speaker"]), "start": s["start"],
                        "end": s["end"], "text": s["text"]} for s in m["segments"]],
    }


def main():
    splits = json.load(open(os.path.join(SYN, "splits", "synthetic_splits.json")))
    meetings = splits["splits"]["test"]
    series = sorted({m[:-1] for m in meetings})
    out = []
    for mid in meetings:
        m = json.load(open(os.path.join(SYN, "raw", "meetings", f"{mid}.json")))
        # newest series last: its "d" meeting was yesterday; each series a week before the next
        days_ago = 1 + 7 * (len(series) - 1 - series.index(mid[:-1])) + 2 * (3 - "abcd".index(mid[-1]))
        out.append(record(m, days_ago))
    json.dump({"space": SPACE, "version": 1, "source": "5_data/synthetic (test split)", "meetings": out},
              open(OUT, "w"), ensure_ascii=False, separators=(",", ":"))
    print(f"wrote {os.path.relpath(OUT, REPO)}: {len(out)} meetings, {os.path.getsize(OUT) // 1024} KB")


if __name__ == "__main__":
    main()
