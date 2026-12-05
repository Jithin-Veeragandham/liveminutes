"""Source chips: each summary point and action item points at the transcript line it came from (ui/live_notes.py,
best_lines), or at nothing when no line is a sure match. Demo items point at their script lines (ui/adapters.py).

Run from the repo root:  .venv/bin/python -m pytest 1_ingestion/tests/test_source_chips.py
"""

import asyncio
import glob
import json
from pathlib import Path

import pytest
from aiohttp import web

import live_view
import notes
import ui
from tests.test_llm_ui import T0, ScriptedLLM, snap, update
from tests.test_ui import Bridge, clean, consented_meeting  # noqa: F401  (clean: autouse fixture)
from ui import adapters, demo, hub, live_notes
from ui.meeting import Meeting, merge_rows

ROOT = Path(__file__).resolve().parents[2]

# A meeting where we know which line each item came from. Ann and Bob take turns, so every line is its own line.
SAID = [
    (20_000, "Ann Lee", "Let's start with the beta. How did the testers find the new search?"),
    (26_000, "Bob Stone", "The testers loved the faster search, but the export to PDF crashes on long reports."),
    (33_000, "Ann Lee", "Okay. Bob, can you fix the PDF export crash before Friday's release?"),
    (39_000, "Bob Stone", "Sure, I'll fix the export crash this week."),
    # --- second update ---
    (46_000, "Ann Lee", "We also need to send the beta notes to the testers."),
    (52_000, "Bob Stone", "I'll send them tomorrow morning."),
    (60_000, "Ann Lee", "And the budget for the launch party is two thousand euros, we agreed on that."),
    (67_000, "Bob Stone", "Fine with me. I'll book the venue near the office."),
]
L = {n: f"t{T0 + ms}" for n, (ms, _, _) in enumerate(SAID, 1)}   # L[3]: the id of the 3rd line above

FIRST = {"summary": "Testers loved the faster search. The PDF export crashes on long reports.",
         "action_items": [{"task": "Fix the PDF export crash before the release", "owner": "Bob", "due": "Friday"}]}
SECOND = {"summary": "Testers loved the faster search. The PDF export crashes on long reports. "
                     "The team agreed on a budget of two thousand euros for the launch party.",
          "action_items": [{"task": "Fix the PDF export crash before the release", "owner": "Bob", "due": "Friday"},
                           {"task": "Send the beta notes to the testers", "owner": "Bob", "due": "tomorrow"},
                           {"task": "Book the venue for the launch party", "owner": "Bob", "due": ""},
                           {"task": "Follow up on the open questions", "owner": "", "due": ""}]}
THIRD = {**SECOND, "action_items": [  # the LLM rewords the first action item
    {"task": "Fix the PDF export crash on long reports before Friday's release", "owner": "Bob Stone", "due": "Friday"}]
    + SECOND["action_items"][1:]}


def said(upto, frm=1):
    return [(T0 + ms, T0 + ms + 4000, who, text) for ms, who, text in SAID[frm - 1:upto]]


@pytest.fixture
async def chips_env(aiohttp_client):
    live_notes._books.clear()
    b = Bridge()
    b.notes = notes.LiveNotes(provider=ScriptedLLM([FIRST, SECOND, THIRD]))
    app = web.Application()
    live_view.add_routes(app, b)
    ui.setup(app, b)
    client = await aiohttp_client(app)
    await asyncio.sleep(0)
    s, code = await consented_meeting(b)
    yield b, client, s, code
    s.close()
    adapters.BRIDGE = None


def chips(d):
    return ({i["text"]: i["source_line_ids"] for i in d["summary"]["items"]},
            {i["text"].split(" (owner said")[0]: i["source_line_ids"] for i in d["actions"]["items"]})


async def test_each_item_points_at_the_line_it_came_from(chips_env):
    b, client, s, _ = chips_env
    await update(b, s, said(4))
    points, acts = chips(await snap(client))
    assert points == {"Testers loved the faster search.": [L[2]], "The PDF export crashes on long reports.": [L[2]]}
    assert acts == {"Fix the PDF export crash before the release": [L[3]]}         # asked, not "I'll fix the export"
    await update(b, s, said(8, 5))
    d = await snap(client)
    points, acts = chips(d)
    assert points["The team agreed on a budget of two thousand euros for the launch party."] == [L[7]]
    assert acts["Send the beta notes to the testers"] == [L[5]]                   # not the first line ("beta", "testers")
    assert acts["Book the venue for the launch party"] == [L[8]]                 # said by the owner (not L7's "launch party")
    assert acts["Follow up on the open questions"] == []                         # nobody said that: no chip
    assert acts["Fix the PDF export crash before the release"] == [L[3]]         # unchanged: keeps its line
    ids = {line["id"] for line in d["lines"]}
    assert all(set(v) <= ids for v in list(points.values()) + list(acts.values()))   # every chip is a real line


async def test_a_reworded_action_item_is_matched_again_and_others_keep_their_line(chips_env):
    b, client, s, _ = chips_env
    for more in (said(4), said(8, 5)):
        await update(b, s, more)
        await snap(client)                       # someone has the page open: every update is seen
    book = live_notes._books[s.bot_id]
    fix, send = book.actions[0], book.actions[1]
    assert fix["source_line_ids"] == [L[3]] and send["source_line_ids"] == [L[5]]
    fix["source_line_ids"], send["source_line_ids"] = [L[1]], [L[6]]     # say an earlier match had been off
    await update(b, s, [(T0 + 80_000, T0 + 83_000, "Ann Lee", "Anything else? No? Then thanks, everyone.")])
    acts = {i["id"]: i for i in (await snap(client))["actions"]["items"]}
    assert acts["llm-a1"]["text"] == "Fix the PDF export crash on long reports before Friday's release"
    assert acts["llm-a1"]["version"] == 2 and acts["llm-a1"]["source_line_ids"] == [L[3]]   # reworded: matched again
    assert acts["llm-a2"]["version"] == 1 and acts["llm-a2"]["source_line_ids"] == [L[6]]   # unchanged: kept as it was


def test_light_stems_and_rare_words():
    lines = [{"id": "t1", "start": 1, "speaker": "Ann", "text": "We need to talk about the meeting next week."},
             {"id": "t2", "start": 2, "speaker": "Bob", "text": "The tester shipped the build to everyone."},
             {"id": "t3", "start": 3, "speaker": "Ann", "text": "Let's meet next week about the meeting room."}]
    assert live_notes.best_lines("Ship the builds to the testers", lines, min_shared=2) == ["t2"]   # ship/shipped, ...
    assert live_notes.stem("testers") == live_notes.stem("tester") == live_notes.stem("testing")
    assert live_notes.stem("agreed") == live_notes.stem("agree") and live_notes.stem("planning") == live_notes.stem("plan")
    # two common words are not enough when the item's own words are elsewhere: no chip
    assert live_notes.action_lines("Book a meeting room for the offsite next week", lines[:1]) == []


def test_the_update_an_action_came_with_counts_most():
    lines = [{"id": "t1", "start": 1, "speaker": "Ann", "text": "Can someone update the pricing page?"},
             {"id": "t2", "start": 2, "speaker": "Bob", "text": "Later: I will update the pricing page tonight."}]
    assert live_notes.action_lines("Update the pricing page", lines) == ["t1"]           # a tie: the earlier one
    assert live_notes.action_lines("Update the pricing page", lines, prefer=["t2"]) == ["t2"]
    assert live_notes.action_lines("Update the pricing page", lines, owner="Bob Stone") == ["t2"]


async def test_an_item_without_a_line_gets_one_when_it_is_said(chips_env):
    b, client, s, _ = chips_env
    b.notes.provider.script = [
        {"summary": "", "action_items": [{"task": "Order the new standing desks", "owner": "Ann", "due": ""}]},
        {"summary": "", "action_items": [{"task": "Order the new standing desks", "owner": "Ann", "due": ""}]}]
    await update(b, s, said(2))
    assert (await snap(client))["actions"]["items"][0]["source_line_ids"] == []      # not said (yet): no chip
    await update(b, s, [(T0 + 90_000, T0 + 94_000, "Ann Lee", "I'll order the new standing desks today.")])
    assert (await snap(client))["actions"]["items"][0]["source_line_ids"] == [f"t{T0 + 90_000}"]


async def test_items_saved_by_the_older_matcher_are_matched_again(chips_env):
    b, client, s, _ = chips_env
    await update(b, s, said(4))
    await update(b, s, said(8, 5))
    await snap(client)
    book = live_notes._books[s.bot_id]
    for item in book.summary + book.actions:      # as an older version left them: lines that aren't the source
        item["source_line_ids"] = [L[1]]
    book.matcher = 1
    live_notes.save(book, Meeting(b, s.bot_id))
    live_notes._books.clear()                     # a bridge restart: read back from llm_items.json
    points, acts = chips(await snap(client))
    assert points["Testers loved the faster search."] == [L[2]]
    assert acts["Send the beta notes to the testers"] == [L[5]] and acts["Follow up on the open questions"] == []
    assert json.loads((s.dir / live_notes.STATE_FILE).read_text())["matcher"] == live_notes.MATCHER


async def test_demo_chips_point_at_the_script_lines(aiohttp_client):
    b = Bridge()
    app = web.Application()
    live_view.add_routes(app, b)
    ui.setup(app, b)
    client = await aiohttp_client(app)
    sid = (await (await client.post("/live/api/demo?speed=60&wait=1")).json())["id"]
    await asyncio.wait_for(demo.RUNS[sid].task, 15)
    script = json.loads(demo.SCRIPT.read_text())
    text_of = {ev["key"]: ev["text"] for ev in script["events"] if "say" in ev}
    sources = {}
    for ev in script["events"]:
        item = ev.get("summary") or ev.get("action")
        if item:
            sources[item["id"]] = item.get("source", [])        # the last version of each item wins
    d = await (await client.get(f"/live/{sid}/api/snapshot")).json()
    lines = {line["id"]: line["text"] for line in d["lines"]}
    kept = demo.RUNS[sid].keys
    for item in d["summary"]["items"] + d["actions"]["items"]:
        want = [k for k in sources[item["id"]] if k in kept]
        assert item["source_line_ids"], item["id"]
        assert all(lid in lines for lid in item["source_line_ids"])            # every chip is a real line
        for key in want:                                                         # each source line is behind a chip
            assert any(text_of[key] in lines[lid] for lid in item["source_line_ids"]), (item["id"], key)
        for lid in item["source_line_ids"]:                                      # and no chip is another line
            assert any(text_of[k] in lines[lid] for k in want), (item["id"], lines[lid])
    hub.forget(sid)


# ================= the synthetic meetings' gold evidence lines (held-out test split) =================

class GoldMeeting:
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


def gold_chip_scores(split="test"):
    """Feed the gold action items and Q&A facts to live_notes.rebuild as the LLM's notes, one update per 30 s of
    meeting (each item from the update its evidence was said in), and score the chips at the end."""
    series = json.loads((ROOT / "5_data/synthetic/data/splits/synthetic_splits.json").read_text())["series"]
    tot = {"actions": [0, 0, 0], "summary": [0, 0, 0]}    # items, all chips right (and at least one), some chip wrong
    for path in sorted(glob.glob(str(ROOT / "5_data/synthetic/data/raw/meetings/SY*.json"))):
        d = json.loads(Path(path).read_text())
        if series[d["series_id"]]["split"] != split:
            continue
        names = {p["label"]: p["name"] for p in d["participants"]}
        seg = {x["id"]: x for x in d["segments"]}
        rows = [(T0 + int(x["start"] * 1000), T0 + int(x["end"] * 1000), names.get(x["speaker"], x["speaker"]), x["text"])
                for x in d["segments"]]
        line_of = {start: f"t{line[0]}" for line in merge_rows(rows) for start in line[4]}
        gold = {}
        acts, facts = [], []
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
                want = gold.get(item[key])
                if want is None:
                    continue
                got = set(item["source_line_ids"])
                tot[kind][0] += 1
                tot[kind][1] += bool(got) and got <= want
                tot[kind][2] += bool(got - want)
    return {k: {"n": n, "right": right / n, "wrong": wrong / n} for k, (n, right, wrong) in tot.items()}


def test_chips_on_the_synthetic_meetings_gold_evidence():
    """The held-out split (the thresholds were tuned on train and dev). Before this matcher: 54% of action items
    had only right chips and 40% had a wrong one; summary points 31% and 66%."""
    scores = gold_chip_scores("test")
    acts, points = scores["actions"], scores["summary"]
    assert acts["n"] > 100 and points["n"] > 300
    assert acts["right"] >= 0.85 and acts["wrong"] <= 0.08, acts
    assert points["right"] >= 0.72 and points["wrong"] <= 0.15, points
