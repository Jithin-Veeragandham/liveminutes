"""Source chips: each summary point and action item points at the transcript line it came from (ui/live_notes.py,
best_lines), or at nothing when no line is a sure match. Demo items point at their script lines (ui/adapters.py).

Run from the repo root:  .venv/bin/python -m pytest 1_ingestion/tests/test_source_chips.py
"""

import asyncio
import json

import pytest
from aiohttp import web

import live_view
import notes
import ui
from tests.test_llm_ui import T0, ScriptedLLM, snap, update
from tests.test_ui import Bridge, clean, consented_meeting  # noqa: F401  (clean: autouse fixture)
from ui import adapters, demo, hub, live_notes
from ui.meeting import Meeting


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

def test_chips_on_the_synthetic_meetings_gold_evidence():
    """The held-out split; the thresholds were chosen on dev (summary points) and train + dev (action items) with
    tools/tune_source_chips.py. Before this matcher: action items 6% no chip, 54% only right chips, 40% a wrong
    one; summary points 3%, 31% and 66%."""
    from tools.tune_source_chips import gold_chip_scores
    scores = gold_chip_scores(["test"])
    acts, points = scores["actions"], scores["summary"]
    assert acts["n"] > 100 and points["n"] > 300
    assert acts["right"] >= 0.85 and acts["wrong"] <= 0.08 and acts["none"] <= 0.10, acts
    assert points["right"] >= 0.78 and points["wrong"] <= 0.18 and points["none"] <= 0.10, points


async def test_summary_points_are_matched_again_when_saved_by_matcher_2(chips_env):
    """Matcher 3 only changed the summary points' threshold: a book saved by matcher 2 matches its summary points
    again, and its action items keep their lines."""
    b, client, s, _ = chips_env
    await update(b, s, said(4))
    await update(b, s, said(8, 5))
    await snap(client)
    book = live_notes._books[s.bot_id]
    for item in book.summary + book.actions:
        item["source_line_ids"] = [L[1]]
    book.matcher = 2
    live_notes.save(book, Meeting(b, s.bot_id))
    live_notes._books.clear()                     # a bridge restart: read back from llm_items.json
    points, acts = chips(await snap(client))
    assert points["Testers loved the faster search."] == [L[2]]               # matched again
    assert acts["Send the beta notes to the testers"] == [L[1]]               # kept as saved
    assert json.loads((s.dir / live_notes.STATE_FILE).read_text())["matcher"] == live_notes.MATCHER
