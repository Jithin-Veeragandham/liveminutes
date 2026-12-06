"""Choose how sure a source chip must be (ui/live_notes.py SUMMARY_SOURCE, ACTION_SOURCE), on the synthetic meetings.

    .venv/bin/python 1_ingestion/tools/tune_source_chips.py                 # the grid on dev, and the pick
    .venv/bin/python 1_ingestion/tools/tune_source_chips.py --check test    # today's settings on the held-out test split

The synthetic meetings (5_data/synthetic) say which transcript segments each action item and Q&A fact came from.
Each meeting is replayed through live_notes.rebuild, the code the meeting page runs: one update per 30 s of meeting,
the action items as the LLM's items (each from the update its evidence was said in) and the facts as its summary.
Then every item is one of:
  no chip   best_lines found no line sure enough;
  correct   it has a chip, and every chip is one of the item's evidence lines;
  wrong     at least one chip is another line.

The grid: min_shared (shared words) x min_cover (share of the item's word weight). Objective: correct - 2 x wrong,
so a chip on the wrong line counts twice as bad as no chip, among the settings that give at least --min-chip of the
items a chip (default 0.9). Choose on dev; look at test once, after choosing (--check test).
History (docs/UI.md "Source chips"): summary points use this script's dev pick (2 words, 15%). Action items keep the
first search's choice (2 words, 20%), made on the train and dev splits together with an earlier replay, which also set
the weights (PREFER, OWNER) and one chip per item. This script doesn't reproduce it: on train,dev with --min-chip 0
it picks 2 words and 30%, and on dev 1 word and 30%. Neither was applied.
"""
import argparse
import itertools
import json
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent.parent
sys.path.insert(0, str(HERE.parent))
from ui import live_notes  # noqa: E402
from ui.meeting import merge_rows  # noqa: E402

T0 = 1_700_000_000_000          # wall clock of the first line (ms): 2023-11-14
SYNTHETIC = ROOT / "5_data/synthetic/data"
SHARED = (1, 2, 3, 4)
COVER = (0.05, 0.10, 0.15, 0.20, 0.25, 0.30, 0.35, 0.40)


class GoldMeeting:
    """What live_notes.rebuild reads from a meeting, for one synthetic meeting."""

    def __init__(self, rows, names):
        self.sid, self.folder, self.s, self._rows, self.names = "gold", Path("/nonexistent"), None, rows, names

    def rows(self):
        return list(self._rows)

    def started_ms(self):
        return T0

    def consented(self):
        return self.names

    def lines(self):
        return [{"id": f"t{s}", "speaker": w, "start": round((s - T0) / 1000, 1), "text": t}
                for s, e, w, t, _ in merge_rows(self._rows)]


def meetings(splits):
    series = json.loads((SYNTHETIC / "splits/synthetic_splits.json").read_text())["series"]
    for path in sorted((SYNTHETIC / "raw/meetings").glob("SY*.json")):
        d = json.loads(path.read_text())
        if series[d["series_id"]]["split"] in splits:
            yield d


def gold_items(splits):
    """[("actions" | "summary", got line ids, gold line ids)] for every item with evidence, with today's settings."""
    out = []
    for d in meetings(splits):
        names = {p["label"]: p["name"] for p in d["participants"]}
        seg = {x["id"]: x for x in d["segments"]}
        rows = [(T0 + int(x["start"] * 1000), T0 + int(x["end"] * 1000), names.get(x["speaker"], x["speaker"]), x["text"])
                for x in d["segments"]]
        line_of = {start: f"t{line[0]}" for line in merge_rows(rows) for start in line[4]}
        gold, acts, facts = {}, [], []
        for a in d["action_items"]:
            ev = [e for e in a.get("evidence_segments") or [] if e in seg]
            if ev:
                task = live_notes.sentences(a["description"])[0]
                acts.append((min(seg[e]["start"] for e in ev), task, names.get(a.get("owner"), "")))
                gold[task] = {line_of[T0 + int(seg[e]["start"] * 1000)] for e in ev}
        for q in d["qa_facts"]:
            ev = [e for e in q.get("evidence_segments") or [] if e in seg]
            if ev:
                fact = " ".join(q["fact"].split()).rstrip(".") + "."
                facts.append((max(seg[e]["start"] for e in ev), fact))
                gold[fact] = {line_of[T0 + int(seg[e]["start"] * 1000)] for e in ev}
        m, book = GoldMeeting(rows, list(names.values())), live_notes.Book()
        end, t = max(x["end"] for x in d["segments"]), 30
        while True:
            upto = min(t, end + 1)
            live_notes.rebuild(book, m, {"summary": " ".join(f for ms, f in facts if ms <= upto),
                                         "action_items": [{"task": x, "owner": o, "due": ""}
                                                          for ms, x, o in acts if ms <= upto]},
                               T0 + int(upto * 1000))
            if upto > end:
                break
            t += 30
        for kind, items, key in (("actions", book.actions, "_task"), ("summary", book.summary, "text")):
            for item in items:
                if item[key] in gold:
                    out.append((kind, set(item["source_line_ids"]), gold[item[key]]))
    return out


def gold_chip_scores(splits=("test",)):
    """{"actions" | "summary": {"n", "none", "right", "wrong"}} (shares of n) with today's settings."""
    out = {}
    items = gold_items(set(splits))
    for kind in ("actions", "summary"):
        got = [(g, w) for k, g, w in items if k == kind]
        n = len(got)
        right = sum(bool(g) and g <= w for g, w in got)
        wrong = sum(bool(g - w) for g, w in got)
        out[kind] = {"n": n, "none": (n - right - wrong) / n, "right": right / n, "wrong": wrong / n}
    return out


def grid(splits):
    """{kind: {(min_shared, min_cover): scores}}. The two kinds have separate settings, so one replay scores both."""
    saved = live_notes.SUMMARY_SOURCE, live_notes.ACTION_SOURCE
    out = {"actions": {}, "summary": {}}
    try:
        for ms, mc in itertools.product(SHARED, COVER):
            live_notes.SUMMARY_SOURCE = live_notes.ACTION_SOURCE = {"min_shared": ms, "min_cover": mc}
            for kind, s in gold_chip_scores(splits).items():
                out[kind][(ms, mc)] = s
    finally:
        live_notes.SUMMARY_SOURCE, live_notes.ACTION_SOURCE = saved
    return out


def pick(table, min_chip):
    ok = {k: s for k, s in table.items() if 1 - s["none"] >= min_chip}
    return max(ok, key=lambda k: (ok[k]["right"] - 2 * ok[k]["wrong"], k[0], k[1])) if ok else None


def main():
    p = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    p.add_argument("--split", default="dev", help="split(s) to tune on, comma separated (default dev)")
    p.add_argument("--min-chip", type=float, default=0.9, help="least share of items with a chip (default 0.9)")
    p.add_argument("--check", metavar="SPLIT", help="only score today's settings on this split (e.g. test)")
    a = p.parse_args()
    now = {"summary": live_notes.SUMMARY_SOURCE, "actions": live_notes.ACTION_SOURCE}
    if a.check:
        for kind, s in gold_chip_scores(a.check.split(",")).items():
            print(f"{kind:8s} {now[kind]}  n={s['n']}  no chip {s['none']:.1%}  correct {s['right']:.1%}  "
                  f"wrong {s['wrong']:.1%}")
        return
    for kind, table in grid(a.split.split(",")).items():
        best = pick(table, a.min_chip)
        print(f"\n{kind} on {a.split}: (min_shared, min_cover)  no chip  correct  wrong  correct-2*wrong")
        for k, s in table.items():
            mark = ("  <- pick" if k == best else "") + ("  <- now" if k == tuple(now[kind].values()) else "")
            print(f"  {k[0]}  {k[1]:.2f}   {s['none']:6.1%}  {s['right']:6.1%}  {s['wrong']:6.1%}  "
                  f"{s['right'] - 2 * s['wrong']:+.3f}{mark}")
        print(f"  pick (at least {a.min_chip:.0%} with a chip): {best}")


if __name__ == "__main__":
    main()
