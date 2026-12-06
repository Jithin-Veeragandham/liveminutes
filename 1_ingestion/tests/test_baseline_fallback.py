"""The action-item fallback (Week 7 card): with the notes engine rolled back to the baseline, action items come from
the rules baseline (3_action_items/baselines/rules.py), each with the lines the rules found it in as its source
chips and its owner marked unclear; people assign owners with the normal edit, which the edit log records, and
approving still works. Back on the LLM, items are normal again. Demo meetings follow the baseline too.

Run from the repo root:  .venv/bin/python -m pytest 1_ingestion/tests/test_baseline_fallback.py
"""

import asyncio
import json

import pytest
from aiohttp import web

import live_view
import notes
import notes_baseline
import settings
import ui
from tests.test_llm_ui import FIRST, SID, T0, ScriptedLLM, by_text, snap, update
from tests.test_ui import Bridge, approve_all, clean, consented_meeting, edit, end_meeting, join  # noqa: F401  (clean: autouse)
from ui import adapters, demo, live_notes

ASK = f"t{T0 + 20_000}"      # Ann Lee: "Bob, can you send the beta notes to the testers tomorrow?"
YES = f"t{T0 + 25_000}"      # Bob Stone: "Sure, I'll send the beta notes."


@pytest.fixture
async def baseline_env(aiohttp_client):
    """A consented meeting (Ann Lee, Bob Stone) with the notes engine rolled back to the baseline."""
    live_notes._books.clear()
    (settings.SESSIONS_DIR / ".notes_engine").unlink(missing_ok=True)
    b = Bridge()
    b.notes = notes.LiveNotes(provider=ScriptedLLM([FIRST]), engine="baseline")
    assert b.notes.enabled and b.notes.engine == "baseline", b.notes.reason
    app = web.Application()
    live_view.add_routes(app, b)
    ui.setup(app, b)
    client = await aiohttp_client(app)
    await asyncio.sleep(0)
    s, code = await consented_meeting(b)
    s.lines += [(T0 + 20_000, T0 + 24_000, "Ann Lee", "Bob, can you send the beta notes to the testers tomorrow?"),
                (T0 + 25_000, T0 + 27_000, "Bob Stone", "Sure, I'll send the beta notes."),
                (T0 + 40_000, T0 + 44_000, "Ann Lee", "We agreed to ship the beta on Friday, right?")]
    yield b, client, s, code
    s.close()
    adapters.BRIDGE = None
    (settings.SESSIONS_DIR / ".notes_engine").unlink(missing_ok=True)


# ================= the engine =================

def test_rules_items_keep_their_lines_and_leave_the_owner_unclear():
    mod, _ = notes.load_summarizer()
    lines = [mod.Line("Priya", 5.0, "Okay so today we need to decide the budget for the remote control."),
             mod.Line("Sam", 20.0, "I will send the budget spreadsheet to everyone by Friday so we can all review it.")]
    items = notes_baseline.BaselineSummarizer(mod, lines).notes().action_items
    assert all(i.owner == "" and i.owner_unclear for i in items)
    [a] = [i for i in items if "spreadsheet" in i.task.lower()]
    assert a.owner_hint == "Sam"                                        # the rules' guess is only a hint
    assert a.evidence == [{"start": 20.0, "speaker": "Sam", "text": lines[1].text}]
    plain = notes_baseline.plain(notes_baseline.BaselineSummarizer(mod, lines).notes(), mod).to_dict()
    assert {"task": a.task, "owner": "Sam", "due": a.due} in plain["action_items"]
    assert all(set(i) == {"task", "owner", "due"} for i in plain["action_items"])


# ================= the meeting page =================

async def test_baseline_items_show_their_lines_and_owner_unclear(baseline_env):
    b, client, s, _ = baseline_env
    await update(b, s)
    assert b.notes.llm_provider.calls == 0                                  # no LLM call
    d = await snap(client)
    assert d["actions"]["sample"] is False and d["actions"]["label"] is None
    [item] = d["actions"]["items"]
    assert item["text"] == "Send the beta notes to the testers tomorrow"
    assert item["owner"] == "" and item["owner_unclear"] is True and item["owner_hint"] == "Bob Stone"
    assert item["source_line_ids"] == [ASK, YES]                       # the rules' own lines, not a guess
    assert item["status"] == "pending"
    saved = json.loads((s.dir / "notes.json").read_text())
    assert saved["engine"] == "baseline" and saved["action_items"][0]["owner_unclear"] is True


async def test_people_assign_the_owner_the_log_records_it_and_approval_works(baseline_env):
    b, client, s, code = baseline_env
    await update(b, s)
    csrf = await join(client, code, "Ann Lee")
    item = (await snap(client))["actions"]["items"][0]
    r = await edit(client, csrf, item["id"], item["version"], owner="Bob Stone")
    assert r.status == 200, await r.text()
    rows = [json.loads(l) for l in (settings.SESSIONS_DIR / SID / "edits.jsonl").read_text().splitlines()]
    owner = [e for e in rows if e.get("field") == "owner"]
    assert [(e["who"], e["before"], e["after"]) for e in owner] == [("Ann Lee", "", "Bob Stone")]
    await update(b, s, [(T0 + 60_000, T0 + 63_000, "Ann Lee", "Thanks everyone, see you on Friday.")])
    got = (await snap(client))["actions"]["items"][0]
    assert got["owner"] == "Bob Stone"                                  # kept over later baseline updates
    await end_meeting(b, s)
    r = await approve_all(client, csrf)
    assert r.status == 200, await r.text()
    d = await snap(client)
    assert d["session"]["minutes"]["closed"]["how"] == "everyone"
    assert d["actions"]["items"][0]["owner"] == "Bob Stone"


async def test_export_says_owner_unclear(baseline_env):
    b, client, s, _ = baseline_env
    await update(b, s)
    r = await client.get(f"/live/{SID}/api/export.md")
    assert r.status == 200, await r.text()
    md = await r.text()
    assert "| 1 | Send the beta notes to the testers tomorrow | Owner unclear |" in md


async def test_switching_back_to_the_llm_restores_normal_items(baseline_env):
    b, client, s, _ = baseline_env
    await update(b, s)
    b.notes.set_engine("llm")
    await update(b, s, [(T0 + 60_000, T0 + 63_000, "Ann Lee", "I'll book the review room.")])
    sent = b.notes.provider.prompts[-1]
    assert '"owner": "Bob Stone"' in sent                               # the LLM reads the rules' guess as the owner,
    assert "owner_unclear" not in sent and "evidence" not in sent       # in the shape it was measured with
    items = by_text((await snap(client))["actions"]["items"])
    send = items["Send the beta notes to the testers"]                  # FIRST, the scripted LLM's notes
    assert send["owner"] == "Bob Stone" and "owner_unclear" not in send
    assert all("owner_unclear" not in i for i in items.values())


# ================= Demo meetings =================

async def test_a_demo_meeting_shows_the_baseline_and_back_on_the_llm_its_script(baseline_env):
    b, client, _, _ = baseline_env
    run = demo.start(b, speed=60)
    await asyncio.wait_for(run.task, 30)
    s = b.sessions[run.sid]
    if s.final_notes is not None:                                       # the Demo ended: its last notes update
        await s.final_notes
    assert s.notes is not None and s.notes.notes is not None and s.notes.part >= 1
    assert b.notes.llm_provider.calls == 0
    d = await snap(client, run.sid)
    assert d["actions"]["label"] == "Demo" and d["actions"]["note"] == adapters.BASELINE_DEMO_NOTE
    items = d["actions"]["items"]
    assert items and all(i["owner"] == "" and i["owner_unclear"] for i in items)
    line_ids = {l["id"] for l in d["lines"]}
    assert all(i["source_line_ids"] and set(i["source_line_ids"]) <= line_ids for i in items)
    b.notes.set_engine("llm")
    d = await snap(client, run.sid)
    script = d["actions"]["items"]
    assert d["actions"]["note"] != adapters.BASELINE_DEMO_NOTE
    assert script and all("owner_unclear" not in i for i in script) and any(i["owner"] for i in script)
