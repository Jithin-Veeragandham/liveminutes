"""The minutes' approval: every attendee approves, the close (everyone / automatic / organizer), the lock, the
knowledge-base hooks, the freeze against later LLM updates, and "changed after approval" (ui/editlog.py, ui/routes.py,
docs/INTEGRATION.md section 4). API level: no browser, no Attendee, no LLM.

Run from the repo root:  .venv/bin/python -m pytest 1_ingestion/tests/test_approval.py
"""

import asyncio
import json

import pytest
from aiohttp import web

import live_view
import settings
import ui
from tests.test_ui import Bridge, consented_meeting, join
from ui import access, adapters, demo, editlog, routes

SID = "bot_approval_test"
PEOPLE = ("Ann Lee", "Bob Stone", "Cy Park", "Dee Moss")
DAY = 86_400_000


@pytest.fixture(autouse=True)
def clean(tmp_path, monkeypatch):
    monkeypatch.setattr(settings, "SESSIONS_DIR", tmp_path)
    monkeypatch.setattr(settings, "PUBLIC_BASE_URL", "")
    monkeypatch.setattr(settings, "UI_SECRET", "test-secret")
    for limiter in access.ALL_LIMITERS:
        limiter.reset()
    access.CODES.clear()
    editlog._LOGS.clear()
    demo.RUNS.clear()
    yield


@pytest.fixture
def hooks(monkeypatch):
    """Every knowledge-base hook call, in order: ("approved", sid, record) or ("unapproved", sid)."""
    calls = []
    monkeypatch.setattr(adapters, "minutes_approved", lambda sid, record: calls.append(("approved", sid, record)))
    monkeypatch.setattr(adapters, "minutes_unapproved", lambda sid: calls.append(("unapproved", sid)))
    return calls


@pytest.fixture
async def meeting(aiohttp_client):
    """A running meeting with four attendees who said yes, and two transcript lines."""
    b = Bridge()
    app = web.Application()
    live_view.add_routes(app, b)
    ui.setup(app, b)
    client = await aiohttp_client(app)
    s, code = await consented_meeting(b, SID, PEOPLE)
    yield b, client, s, code
    s.close()


def as_(name=None):
    """Headers for the organizer page, recording as `name` (an attendee) or as "Organizer"."""
    h = {"X-CSRF-Token": access.ORGANIZER_TOKEN}
    if name:
        h["X-LM-Name"] = name
    return h


async def post(client, action, body, name=None):
    return await client.post(f"/live/{SID}/api/{action}", json=body, headers=as_(name))


async def snap(client):
    return await (await client.get(f"/live/{SID}/api/snapshot")).json()


async def minutes(client):
    return (await snap(client))["session"]["minutes"]


async def approve(client, name, version=None):
    body = {} if version is None else {"content_version": version}
    return await post(client, "approve", body, name)


async def settle():
    await asyncio.sleep(0.2)   # hooks run in the background (a thread for sync ones)


def lines_of(path_sid=SID):
    return [json.loads(x) for x in (settings.SESSIONS_DIR / path_sid / "edits.jsonl").read_text().splitlines()]


def set_clock(monkeypatch, ms):
    monkeypatch.setattr(access, "now_ms", lambda: ms)
    monkeypatch.setattr(editlog, "now_ms", lambda: ms)


async def end_meeting(b, s):
    """The meeting ends as Attendee reports it (bot.state_change -> ended), and its last notes update is done."""
    s.state = "ended"
    await b.on_bot_state(s, {"old_state": "joined_recording", "new_state": "ended"})
    if s.final_notes is not None:
        await s.final_notes


def fake_summary(monkeypatch, items):
    monkeypatch.setattr(adapters, "summary_source",
                        lambda m: {"items": [dict(i) for i in items], "sample": False, "label": None, "note": ""})


# ================= approving, one by one =================

async def test_partial_approvals_show_who_approved_and_who_is_waiting(meeting, hooks):
    b, client, s, _ = meeting
    await end_meeting(b, s)
    m = await minutes(client)
    assert m["attendees"] == list(PEOPLE) and m["approvals"] == [] and m["waiting"] == list(PEOPLE)
    assert (await approve(client, "Ann Lee", m["content_version"])).status == 200
    assert (await approve(client, "Cy Park", m["content_version"])).status == 200
    m = await minutes(client)
    assert [a["name"] for a in m["approvals"]] == ["Ann Lee", "Cy Park"]
    assert m["waiting"] == ["Bob Stone", "Dee Moss"]
    assert m["closed"] is None and m["approved"] is None and not m["locked"] and not m["changed_since"]
    await settle()
    assert hooks == []                                            # nothing goes to the knowledge base yet


async def test_the_last_approval_closes_locks_and_fires_the_hook_once_with_the_list(meeting, hooks):
    b, client, s, _ = meeting
    await end_meeting(b, s)                                  # approving after the meeting
    for name in ("Bob Stone", "Ann Lee", "Dee Moss"):
        assert (await approve(client, name)).status == 200
    assert not (await minutes(client))["locked"]
    r = await approve(client, "Cy Park")
    m = (await r.json())["minutes"]
    assert m["closed"]["how"] == "everyone" and m["locked"]
    assert m["closed"]["approved_by"] == ["Bob Stone", "Ann Lee", "Dee Moss", "Cy Park"]   # in the order they approved
    assert m["closed"]["missing"] == [] and m["approved"] == m["closed"]
    await settle()
    assert len(hooks) == 1
    kind, sid, record = hooks[0]
    assert (kind, sid) == ("approved", SID)
    assert record["approved_by"] == ["Bob Stone", "Ann Lee", "Dee Moss", "Cy Park"] and record["closed"] == "everyone"
    assert record["approval"]["attendees"] == list(PEOPLE) and record["approval"]["missing"] == []
    assert [a["name"] for a in record["approval"]["approvals"]] == record["approved_by"]
    assert {"meeting_id", "title", "platform", "demo", "sample", "started_ms", "ended_ms", "attendees", "transcript",
            "summary", "actions", "approved_by", "approved_ms", "closed", "approval", "minutes_version"} <= set(record)
    assert record["transcript"][0]["text"] == "Hello everyone"
    assert ui.approved_minutes(SID)["approved_by"] == record["approved_by"]
    assert [x["meeting_id"] for x in ui.all_approved_minutes()] == [SID]
    # approving again, or more page builds, never fire it again
    assert (await approve(client, "Cy Park")).status == 200
    for _ in range(3):
        await snap(client)
    await settle()
    assert len(hooks) == 1
    assert sum(1 for e in lines_of() if e["op"] == "close") == 1


async def test_approving_twice_adds_nothing(meeting):
    b, client, s, _ = meeting
    await end_meeting(b, s)
    first = await (await approve(client, "Ann Lee")).json()
    second = await (await approve(client, "Ann Lee")).json()
    assert first["change"] and second["change"] is None
    assert [e["op"] for e in lines_of()] == ["signoff"]
    assert [a["name"] for a in second["minutes"]["approvals"]] == ["Ann Lee"]


async def test_two_people_approving_at_the_same_moment_both_count(meeting):
    b, client, s, _ = meeting
    await end_meeting(b, s)
    version = (await minutes(client))["content_version"]
    a, b = await asyncio.gather(approve(client, "Ann Lee", version), approve(client, "Bob Stone", version))
    assert (a.status, b.status) == (200, 200)                     # no conflict for two approvals
    assert sorted(x["name"] for x in (await minutes(client))["approvals"]) == ["Ann Lee", "Bob Stone"]


async def test_the_last_two_approving_together_close_exactly_once(meeting, hooks):
    b, client, s, _ = meeting
    await end_meeting(b, s)                                  # approving after the meeting
    await approve(client, "Ann Lee")
    await approve(client, "Bob Stone")
    version = (await minutes(client))["content_version"]
    r1, r2 = await asyncio.gather(approve(client, "Cy Park", version), approve(client, "Dee Moss", version))
    assert (r1.status, r2.status) == (200, 200)
    m = await minutes(client)
    assert m["closed"]["how"] == "everyone" and len(m["closed"]["approved_by"]) == 4
    await settle()
    assert [h[0] for h in hooks] == ["approved"]
    assert sum(1 for e in lines_of() if e["op"] == "close") == 1


async def test_approving_what_you_have_not_seen_is_refused(meeting):
    b, client, s, _ = meeting
    await end_meeting(b, s)
    seen = (await minutes(client))["content_version"]
    r = await post(client, "edit", {"item": "s1", "base_version": 1, "changes": {"text": "Bob's wording"}}, "Bob Stone")
    assert r.status == 200
    r = await approve(client, "Ann Lee", seen)                    # Ann's page still had the old wording
    assert r.status == 409 and (await r.json())["state"] == "minutes_changed"
    assert (await minutes(client))["approvals"] == []
    r = await approve(client, "Ann Lee", (await minutes(client))["content_version"])
    assert r.status == 200


async def test_each_person_withdraws_only_their_own_approval(meeting):
    b, client, s, _ = meeting
    await end_meeting(b, s)
    await approve(client, "Ann Lee")
    r = await post(client, "approve", {"withdraw": True, "name": "Ann Lee"}, "Bob Stone")   # not Bob's to take back
    assert r.status == 200 and (await r.json())["change"] is None
    assert [a["name"] for a in (await minutes(client))["approvals"]] == ["Ann Lee"]
    r = await post(client, "approve", {"withdraw": True}, "Ann Lee")
    assert r.status == 200 and (await r.json())["change"]
    assert (await minutes(client))["approvals"] == []
    ops = [(e["op"], e["who"], bool(e["after"])) for e in lines_of()]
    assert ops == [("signoff", "Ann Lee", True), ("signoff", "Ann Lee", False)]       # appended, nothing rewritten


async def test_withdrawing_after_everyone_approved_reopens_and_unapproves(meeting, hooks):
    b, client, s, _ = meeting
    await end_meeting(b, s)                                  # approving after the meeting
    for name in PEOPLE:
        await approve(client, name)
    await settle()
    r = await post(client, "approve", {"withdraw": True}, "Bob Stone")
    m = (await r.json())["minutes"]
    assert m["closed"] is None and not m["locked"] and m["waiting"] == ["Bob Stone"]
    await settle()
    assert [h[0] for h in hooks] == ["approved", "unapproved"] and hooks[1] == ("unapproved", SID)
    assert ui.approved_minutes(SID) is None
    # editable again; then everyone approves again: a new close, the hook fires once more
    r = await post(client, "edit", {"item": "s1", "base_version": 1, "changes": {"text": "Reworded"}}, "Ann Lee")
    assert r.status == 200
    for name in PEOPLE:
        await approve(client, name)
    await settle()
    assert [h[0] for h in hooks] == ["approved", "unapproved", "approved"]
    assert hooks[-1][2]["summary"][0]["text"] == "Reworded"


async def test_only_attendees_approve_and_only_the_organizer_closes(meeting):
    b, client, s, code = meeting
    await end_meeting(b, s)
    r = await approve(client, None)                               # "Organizer" isn't an attendee
    assert r.status == 403 and (await r.json())["state"] == "not_attendee"
    csrf = await join(client, code, "Ann Lee", sid=SID)
    r = await client.post(f"/m/{SID}/api/approve", json={"close": True}, headers={"X-CSRF-Token": csrf})
    assert r.status == 403 and (await r.json())["state"] == "organizer_only"
    r = await client.post(f"/m/{SID}/api/approve", json={}, headers={"X-CSRF-Token": csrf})   # a participant approves
    assert r.status == 200 and [a["name"] for a in (await r.json())["minutes"]["approvals"]] == ["Ann Lee"]


# ================= "changed after approval" =================

async def test_an_edit_clears_earlier_approvals_with_a_note(meeting):
    b, client, s, _ = meeting
    await end_meeting(b, s)
    await approve(client, "Ann Lee")
    await approve(client, "Cy Park")
    r = await post(client, "edit", {"item": "a1", "base_version": 1, "changes": {"owner": "Bob Stone"}}, "Bob Stone")
    assert r.status == 200
    m = await minutes(client)
    assert m["approvals"] == [] and m["changed_since"]
    assert [(c["name"], c["by"]) for c in m["cleared"]] == [("Ann Lee", "Bob Stone"), ("Cy Park", "Bob Stone")]
    await approve(client, "Ann Lee")                              # Ann approves again
    m = await minutes(client)
    assert [c["name"] for c in m["cleared"]] == ["Cy Park"] and m["changed_since"]
    await approve(client, "Cy Park")
    m = await minutes(client)
    assert m["cleared"] == [] and not m["changed_since"]
    # an edit before anyone approved sets nothing
    r = await post(client, "approve", {"withdraw": True}, "Ann Lee")
    r = await post(client, "approve", {"withdraw": True}, "Cy Park")
    await post(client, "edit", {"item": "s1", "base_version": 1, "changes": {"text": "x y z"}}, "Dee Moss")
    assert not (await minutes(client))["changed_since"]


async def test_llm_updates_after_an_approval_change_nothing_and_set_no_flag(meeting, monkeypatch):
    b, client, s, _ = meeting
    await end_meeting(b, s)
    gen = [{"id": "s1", "text": "Ship Friday", "type": "point", "source_line_ids": [], "version": 1},
           {"id": "s2", "text": "Budget is tight", "type": "point", "source_line_ids": [], "version": 1}]
    fake_summary(monkeypatch, gen)
    before = await snap(client)
    await approve(client, "Ann Lee", before["session"]["minutes"]["content_version"])
    # the LLM rewrites s1, drops s2 and adds s3, then rewrites again
    gen[0].update(text="Ship Monday", version=2)
    del gen[1]
    gen.append({"id": "s3", "text": "A point said after Ann approved", "type": "point", "source_line_ids": [], "version": 1})
    after = await snap(client)
    assert [(i["id"], i["text"]) for i in after["summary"]["items"]] == [("s1", "Ship Friday"), ("s2", "Budget is tight")]
    m = after["session"]["minutes"]
    assert not m["changed_since"] and m["cleared"] == [] and [a["name"] for a in m["approvals"]] == ["Ann Lee"]
    assert m["content_version"] == before["session"]["minutes"]["content_version"]
    assert m["frozen_ms"]
    # a hidden LLM item can't be edited (nobody sees it)
    r = await post(client, "edit", {"item": "s3", "base_version": 1, "changes": {"text": "x"}}, "Bob Stone")
    assert r.status == 404
    # withdrawing doesn't unfreeze: the minutes stopped following the live notes at the first approval
    await post(client, "approve", {"withdraw": True}, "Ann Lee")
    assert [i["text"] for i in (await snap(client))["summary"]["items"]] == ["Ship Friday", "Budget is tight"]


# ================= closing: automatically, by the organizer =================

async def test_auto_close_when_the_edit_window_ends(meeting, hooks, monkeypatch):
    b, client, s, _ = meeting
    await end_meeting(b, s)
    await approve(client, "Ann Lee")
    await approve(client, "Bob Stone")
    await approve(client, "Dee Moss")
    end = (await snap(client))["session"]["window_end_ms"]
    assert end and end - access.now_ms() > settings.VIEW_ACCESS_DAYS * DAY - 60_000   # 7 days from the end
    set_clock(monkeypatch, end - 1000)                            # a second before: still open
    assert not (await minutes(client))["locked"]
    set_clock(monkeypatch, end + 1000)
    m = await minutes(client)
    assert m["closed"]["how"] == "auto" and m["locked"]
    assert m["closed"]["approved_by"] == ["Ann Lee", "Bob Stone", "Dee Moss"] and m["closed"]["missing"] == ["Cy Park"]
    await settle()
    assert len(hooks) == 1 and hooks[0][2]["approved_by"] == ["Ann Lee", "Bob Stone", "Dee Moss"]
    assert hooks[0][2]["closed"] == "auto"
    # final: no withdrawing, no more approvals, no edits; and it never closes twice
    r = await post(client, "approve", {"withdraw": True}, "Ann Lee")
    assert r.status == 409 and (await r.json())["state"] == "locked"
    r = await approve(client, "Cy Park")
    assert r.status == 409 and (await r.json())["state"] == "locked"
    assert routes.close_if_due(routes.Meeting(b, SID)) == []
    await settle()
    assert len(hooks) == 1


async def test_auto_close_with_nobody_is_not_approved_and_fires_nothing(meeting, hooks, monkeypatch):
    b, client, s, _ = meeting
    await end_meeting(b, s)
    set_clock(monkeypatch, (await snap(client))["session"]["window_end_ms"] + 1)
    m = await minutes(client)
    assert m["closed"]["how"] == "auto" and m["closed"]["approved_by"] == [] and m["locked"] and m["approved"] is None
    await settle()
    assert hooks == [] and ui.approved_minutes(SID) is None
    close = [e for e in lines_of() if e["op"] == "close"]
    assert len(close) == 1 and "record" not in close[0]
    r = await post(client, "edit", {"item": "s1", "base_version": 1, "changes": {"text": "late"}}, "Ann Lee")
    assert r.status == 409 and (await r.json())["state"] == "locked"


async def test_auto_close_runs_for_meetings_nobody_opens(meeting, hooks, monkeypatch):
    b, client, s, _ = meeting
    await end_meeting(b, s)
    await approve(client, "Ann Lee")
    end = access.expires_ms(SID, False)
    set_clock(monkeypatch, end + 1)
    rows = routes.close_if_due(routes.Meeting(b, SID))           # what the every-minute loop does
    assert rows and rows[0]["after"]["how"] == "auto" and rows[0]["after"]["approved_by"] == ["Ann Lee"]
    await settle()
    assert len(hooks) == 1


async def test_editing_does_not_move_the_edit_window(meeting, monkeypatch):
    b, client, s, _ = meeting
    await end_meeting(b, s)
    end = access.expires_ms(SID, False)
    await asyncio.sleep(0.01)
    await post(client, "edit", {"item": "s1", "base_version": 1, "changes": {"text": "later edit"}}, "Ann Lee")
    (settings.SESSIONS_DIR / SID / "access.json").unlink()        # even without the access record (a restart)
    assert access.expires_ms(SID, False) == end


async def test_organizer_closes_with_whoever_approved(meeting, hooks, caplog):
    b, client, s, _ = meeting
    await end_meeting(b, s)
    await approve(client, "Ann Lee")
    version = (await minutes(client))["content_version"]
    r = await post(client, "approve", {"close": True, "reason": "Agreed by email", "content_version": version})
    m = (await r.json())["minutes"]
    assert m["closed"]["how"] == "organizer" and m["closed"]["by"] == "Organizer" and m["locked"]
    assert m["closed"]["approved_by"] == ["Ann Lee"]                         # nobody else is recorded as approving
    assert m["closed"]["missing"] == ["Bob Stone", "Cy Park", "Dee Moss"] and m["closed"]["reason"] == "Agreed by email"
    await settle()
    assert len(hooks) == 1 and hooks[0][2]["approved_by"] == ["Ann Lee"] and hooks[0][2]["closed"] == "organizer"
    assert any("approval closed by the organizer" in x for x in caplog.messages)
    # closing again does nothing; nobody can approve or edit now
    r = await post(client, "approve", {"close": True})
    assert r.status == 200 and (await r.json())["change"] is None
    r = await approve(client, "Bob Stone")
    assert r.status == 409 and (await r.json())["state"] == "locked"
    await settle()
    assert len(hooks) == 1
    md = await (await client.get(f"/live/{SID}/api/export.md")).text()
    assert "Closed by the organizer (Organizer)" in md and "approved by 1 of 4 (Ann Lee)" in md
    assert "Not approved by Bob Stone, Cy Park, Dee Moss." in md and "Reason: Agreed by email" in md


async def test_organizer_close_with_nobody_is_not_approved_and_fires_nothing(meeting, hooks):
    b, client, s, _ = meeting
    await end_meeting(b, s)
    r = await post(client, "approve", {"close": True})
    m = (await r.json())["minutes"]
    assert m["closed"]["how"] == "organizer" and m["closed"]["approved_by"] == [] and m["approved"] is None
    await settle()
    assert hooks == []


async def test_withdrawing_after_an_organizer_close_reopens(meeting, hooks):
    b, client, s, _ = meeting
    await end_meeting(b, s)
    await approve(client, "Ann Lee")
    await post(client, "approve", {"close": True})
    r = await post(client, "approve", {"withdraw": True}, "Ann Lee")
    assert r.status == 200 and (await r.json())["minutes"]["closed"] is None
    await settle()
    assert [h[0] for h in hooks] == ["approved", "unapproved"]
    ops = [e["op"] for e in lines_of()]
    assert ops == ["signoff", "close", "reopen", "signoff"]
    reopen, off = lines_of()[2:]
    assert reopen["change"] == off["change"] and off["seq"] == reopen["seq"] + 1


async def test_a_wiped_meeting_unapproves(meeting, hooks):
    b, client, s, _ = meeting
    await b.on_chat(s, {"text": "no", "sender_uuid": "u2", "sender_name": "Bob Stone"})   # someone says no
    await settle()
    assert hooks == [("unapproved", SID)] and ui.approved_minutes(SID) is None


async def test_locked_minutes_refuse_every_change(meeting):
    b, client, s, _ = meeting
    await end_meeting(b, s)                                  # approving after the meeting
    r = await post(client, "edit", {"item": "s1", "base_version": 1, "changes": {"text": "before the close"}}, "Ann Lee")
    change = (await r.json())["change"]
    for name in PEOPLE:
        await approve(client, name)
    tries = [
        ("edit", {"item": "s1", "base_version": 2, "changes": {"text": "after"}}),
        ("edit", {"item": "a1", "base_version": 1, "changes": {"status": "done"}}),
        ("edit", {"item": "meeting", "base_version": 1, "changes": {"title": "Renamed"}}),
        ("create", {"kind": "action", "fields": {"text": "A new task"}}),
        ("delete", {"item": "a1", "base_version": 1}),
        ("undo", {"item": "s1", "change": change}),
    ]
    for action, body in tries:
        r = await post(client, action, body, "Ann Lee")
        assert r.status == 409 and (await r.json())["state"] == "locked", action
    assert [e["op"] for e in lines_of()].count("update") == 1     # nothing was written


async def test_older_logs_still_read(meeting):
    """An approval from before every-attendee approval (one person), and the first every-attendee version."""
    b, client, s, _ = meeting
    old = {"seq": 1, "ms": 1_700_000_100_000, "who": "Ann Lee", "role": "participant", "change": "cold1", "op": "approve",
           "kind": "minutes", "item": "minutes", "field": "approved", "before": None,
           "after": {"by": "Ann Lee", "ms": 1_700_000_100_000}, "version": 2,
           "record": {"meeting_id": SID, "approved_by": "Ann Lee", "attendees": list(PEOPLE), "summary": [], "actions": []}}
    (settings.SESSIONS_DIR / SID / "edits.jsonl").write_text(json.dumps(old) + "\n")
    editlog._LOGS.clear()
    m = await minutes(client)
    assert m["closed"]["how"] == "single" and m["closed"]["approved_by"] == ["Ann Lee"] and m["locked"]
    assert ui.approved_minutes(SID)["approved_by"] == ["Ann Lee"]             # always a list now
    forced = {**old, "after": {"by": "Organizer", "ms": 1_700_000_200_000, "mode": "forced", "signed": ["Bob Stone"],
                               "missing": ["Ann Lee", "Cy Park", "Dee Moss"], "reason": "r"}, "change": "cold2", "seq": 2}
    (settings.SESSIONS_DIR / SID / "edits.jsonl").write_text(json.dumps(forced) + "\n")
    editlog._LOGS.clear()
    c = (await minutes(client))["closed"]
    assert c["how"] == "organizer" and c["approved_by"] == ["Bob Stone"] and c["by"] == "Organizer" and c["reason"] == "r"


async def test_home_list_shows_the_approval(meeting):
    b, client, s, _ = meeting
    await end_meeting(b, s)                                  # approving after the meeting
    await approve(client, "Ann Lee")
    row = (await (await client.get("/live/api/meetings")).json())[0]
    assert row["approval"] == {"closed": None, "approvals": 1, "attendees": 4} and row["approved"] is None
    for name in PEOPLE[1:]:
        await approve(client, name)
    row = (await (await client.get("/live/api/meetings")).json())[0]
    assert row["approval"]["closed"]["how"] == "everyone" and row["approved"]["approved_by"] == list(PEOPLE)


async def test_export_tells_the_approval_in_every_state(meeting, monkeypatch):
    b, client, s, _ = meeting
    await end_meeting(b, s)
    md = lambda: client.get(f"/live/{SID}/api/export.md")  # noqa: E731
    text = await (await md()).text()
    assert "**Status:** Draft, not approved yet. Approved by 0 of 4; waiting for Ann Lee, Bob Stone, Cy Park, Dee Moss." in text
    await approve(client, "Ann Lee")
    await post(client, "edit", {"item": "s1", "base_version": 1, "changes": {"text": "x y"}}, "Bob Stone")
    text = await (await md()).text()
    assert "Changed after approval: Bob Stone edited the minutes, so the approval of Ann Lee was cleared." in text
    for name in PEOPLE:
        await approve(client, name)
    text = await (await md()).text()
    assert "**Status:** Approved by everyone (Ann Lee, Bob Stone, Cy Park, Dee Moss)" in text


# ================= not while the meeting runs =================

async def test_approving_while_the_meeting_runs_is_refused(meeting, hooks, monkeypatch):
    """Approving freezes the minutes, so it waits for the end: nothing said later can be left out."""
    b, client, s, _ = meeting
    gen = [{"id": "s1", "text": "Ship Friday", "type": "point", "source_line_ids": [], "version": 1}]
    fake_summary(monkeypatch, gen)
    assert (await snap(client))["session"]["approve_wait"] == "live"
    for name in PEOPLE:
        r = await approve(client, name, (await minutes(client))["content_version"])
        assert r.status == 409 and (await r.json())["state"] == "meeting_live"
        assert (await r.json())["error"] == "You can approve the minutes once the meeting ends."
    r = await post(client, "approve", {"close": True})                     # nor Force approve
    assert r.status == 409 and (await r.json())["state"] == "meeting_live"
    r = await post(client, "approve", {"withdraw": True}, "Ann Lee")       # withdrawing: nothing to take back
    assert r.status == 200 and (await r.json())["change"] is None
    m = await minutes(client)
    assert m["approvals"] == [] and m["frozen_ms"] is None and not m["closed"] and not m["locked"]
    assert not (settings.SESSIONS_DIR / SID / "edits.jsonl").exists() or lines_of() == []   # nothing written
    text = await (await client.get(f"/live/{SID}/api/export.md")).text()
    assert "**Status:** Draft, not approved yet. The minutes can be approved once the meeting ends." in text
    # the live notes keep following the meeting: a point said later shows
    gen.append({"id": "s2", "text": "A point said near the end", "type": "point", "source_line_ids": [], "version": 1})
    await end_meeting(b, s)
    assert (await snap(client))["session"]["approve_wait"] is None
    for name in PEOPLE:
        assert (await approve(client, name)).status == 200
    m = await minutes(client)
    assert m["closed"]["how"] == "everyone" and m["locked"]
    await settle()
    assert len(hooks) == 1 and [i["text"] for i in hooks[0][2]["summary"]] == ["Ship Friday", "A point said near the end"]


async def test_approving_waits_for_the_last_notes_update(meeting, hooks):
    """The meeting ended, but its last LLM update is still running: approving waits for it too."""
    b, client, s, _ = meeting
    await end_meeting(b, s)
    s.final_notes = asyncio.get_running_loop().create_future()               # the last update, still running
    assert (await snap(client))["session"]["approve_wait"] == "final_notes"
    r = await approve(client, "Ann Lee")
    assert r.status == 409 and (await r.json())["state"] == "notes_finishing"
    r = await post(client, "approve", {"close": True})
    assert r.status == 409 and (await r.json())["state"] == "notes_finishing"
    text = await (await client.get(f"/live/{SID}/api/export.md")).text()
    assert "The minutes can be approved once the final notes are written." in text
    s.final_notes.set_result(None)                                           # done
    assert (await snap(client))["session"]["approve_wait"] is None
    assert (await approve(client, "Ann Lee")).status == 200
    r = await post(client, "approve", {"close": True})
    assert r.status == 200 and (await r.json())["minutes"]["closed"]["approved_by"] == ["Ann Lee"]


async def test_someone_who_joins_late_and_says_yes_must_approve_too(meeting, hooks):
    b, client, s, _ = meeting
    await b.on_join_leave(s, {"participant_uuid": "u9", "participant_name": "Eve Late", "event_type": "join"})
    await b.on_chat(s, {"text": "yes", "sender_uuid": "u9", "sender_name": "Eve Late"})
    await end_meeting(b, s)
    for name in PEOPLE:
        await approve(client, name)
    m = await minutes(client)
    assert not m["closed"] and m["waiting"] == ["Eve Late"]              # not everyone: still open
    assert (await approve(client, "Eve Late")).status == 200
    m = await minutes(client)
    assert m["closed"]["how"] == "everyone" and m["closed"]["approved_by"] == [*PEOPLE, "Eve Late"]
    await settle()
    assert len(hooks) == 1
