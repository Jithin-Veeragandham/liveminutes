"""The organizer's Stop LiveMinutes button (Bridge.stop, POST /live/<id>/api/stop): the bot leaves, the session ends
the same way as when the meeting ends, nothing is transcribed or summarized after that, and people can approve the
minutes (not before) and edit them until they lock.

Run from the repo root:  .venv/bin/python -m pytest 1_ingestion/tests/test_stop.py
"""

import asyncio
import json

import pytest
from aiohttp import web

import audio
import bridge
import live_view
import notes
import ui
from tests.test_llm_ui import FIRST, SECOND, T0, ScriptedLLM, snap, update
from tests.test_ui import SID, Bridge, approve_all, clean, consented_meeting, edit, join  # noqa: F401  (clean: autouse)
from ui import access, adapters, demo, hub, live_notes
from ui.meeting import Meeting, read_meta

ORG = {"X-CSRF-Token": access.ORGANIZER_TOKEN}


@pytest.fixture
async def env(aiohttp_client):
    live_notes._books.clear()
    b = Bridge()
    b.notes = notes.LiveNotes(provider=ScriptedLLM([FIRST, SECOND, SECOND]))
    app = web.Application()
    live_view.add_routes(app, b)
    ui.setup(app, b)
    client = await aiohttp_client(app)
    await asyncio.sleep(0)
    s, code = await consented_meeting(b)
    s.lines += [(T0 + 20_000, T0 + 24_000, "Ann Lee", "Bob, can you send the beta notes to the testers tomorrow?"),
                (T0 + 25_000, T0 + 27_000, "Bob Stone", "Sure, I'll send the beta notes.")]
    yield b, client, s, code
    s.close()
    adapters.BRIDGE = None


async def stop(client, sid=SID, headers=ORG):
    return await client.post(f"/live/{sid}/api/stop", json={}, headers=headers)


async def test_stop_makes_the_bot_leave_and_ends_the_session(env):
    b, client, s, _ = env
    r = await stop(client)
    d = await r.json()
    assert r.status == 200 and d["stopped"] and d["bot_left"] and d["attendee_status"] == 200
    assert b.calls[-1] == "leave" and s.stopped and s.finished and s.state == "ended" and not s.recording
    m = Meeting(b, SID)
    assert m.status()[0] == "ended" and not m.live
    assert access.read_record(SID)["ended_ms"] and read_meta(SID)["ended_ms"]   # the edit window started, as at the end
    session = (await snap(client))["session"]
    assert session["status"] == "ended" and session["window_end_ms"] == access.expires_ms(SID, False)
    rows = [json.loads(x) for x in (s.dir / "consent.jsonl").read_text().splitlines()]
    assert any(r["event"] == "stopped" for r in rows)
    # pressing it again: it isn't running any more
    r = await stop(client)
    assert r.status == 410 and (await r.json())["state"] == "ended"
    assert b.calls.count("leave") == 1
    # Attendee still reports "ended" when the bot is out: handled once only (the end time doesn't move)
    ended = access.read_record(SID)["ended_ms"]
    await asyncio.sleep(0.01)
    await b.on_bot_state(s, {"old_state": "leaving", "new_state": "ended"})
    assert access.read_record(SID)["ended_ms"] == ended and read_meta(SID)["ended_ms"] == ended


async def test_stop_is_organizer_only(env):
    b, client, s, code = env
    csrf = await join(client, code, "Ann Lee")
    r = await client.post(f"/m/{SID}/api/stop", json={}, headers={"X-CSRF-Token": csrf})
    assert r.status in (404, 405)
    r = await stop(client, headers={"Cf-Connecting-Ip": "203.0.113.9", "Host": "abc.trycloudflare.com", **ORG})
    assert r.status == 404
    r = await stop(client, headers={"Sec-Fetch-Mode": "cors"})          # a browser without the organizer token
    assert r.status == 403
    assert "leave" not in b.calls and not s.stopped


async def test_no_transcript_line_after_stop(env):
    b, client, s, _ = env
    s.speakers["u1"] = audio.Speaker("u1")
    uploads = []

    async def slow_upload(wav, prompt):     # Groq answers after the organizer pressed Stop
        uploads.append(wav)
        await asyncio.sleep(0.2)
        return 200, json.dumps({"segments": [{"text": "said just before Stop", "no_speech_prob": 0.01}]}), {}
    b.upload = slow_upload

    def piece(ms):
        p = audio.Piece("u1", ms)
        p.pcm += bytes(16000 * 2)
        p.speech_end_ms = ms + 1000
        return p
    before = list(s.lines)
    task = asyncio.create_task(b.transcribe(s, piece(T0 + 30_000)))
    await asyncio.sleep(0.05)
    assert uploads                                                      # it is being transcribed now
    assert (await stop(client)).status == 200
    await task
    await b.transcribe(s, piece(T0 + 40_000))                            # a piece after Stop: never sent
    assert len(uploads) == 1 and s.lines == before
    assert all(line["text"] != "said just before Stop" for line in Meeting(b, SID).lines())


async def test_one_last_notes_update_then_none(env):
    b, client, s, _ = env
    await update(b, s)
    assert b.notes.provider.calls == 1
    s.lines.append((T0 + 50_000, T0 + 53_000, "Ann Lee", "I'll draft the launch email."))   # said before Stop
    assert (await stop(client)).status == 200
    for _ in range(50):
        if b.notes.provider.calls == 2:
            break
        await asyncio.sleep(0.02)
    assert b.notes.provider.calls == 2                                   # the last update, like at the end
    before = await snap(client)
    await update(b, s, [(T0 + 70_000, T0 + 72_000, "Bob Stone", "Something after Stop")])
    assert b.notes.provider.calls == 2                                   # no update after that
    assert (await snap(client))["summary"] == before["summary"]


async def test_editing_and_approving_still_work_after_stop(env, monkeypatch):
    b, client, s, code = env
    calls = []
    monkeypatch.setattr(adapters, "minutes_approved", lambda sid, record: calls.append(record))
    assert (await stop(client)).status == 200
    await s.final_notes                                 # the last notes update: approving waits for it
    csrf = await join(client, code, "Ann Lee")
    items = (await snap(client))["summary"]["items"]
    first = items[0]
    r = await edit(client, csrf, first["id"], first["version"], text="Fixed after Stop")
    assert r.status == 200
    minutes = (await (await approve_all(client, csrf)).json())["minutes"]
    assert minutes["approved"]["how"] == "everyone" and minutes["locked"]
    await asyncio.sleep(0.3)
    assert len(calls) == 1 and calls[0]["approved_by"] == ["Bob Stone", "Ann Lee"]
    r = await edit(client, csrf, first["id"], first["version"] + 1, text="Too late")
    assert r.status == 409 and (await r.json())["state"] == "locked"


async def test_approving_is_refused_until_stop(env):
    b, client, s, code = env
    csrf = await join(client, code, "Ann Lee")
    assert (await snap(client))["session"]["approve_wait"] == "live"
    r = await client.post(f"/m/{SID}/api/approve", json={}, headers={"X-CSRF-Token": csrf})
    assert r.status == 409 and (await r.json())["state"] == "meeting_live"
    r = await client.post(f"/live/{SID}/api/approve", json={"close": True}, headers=ORG)      # nor Force approve
    assert r.status == 409 and (await r.json())["state"] == "meeting_live"
    assert (await stop(client)).status == 200
    await s.final_notes                                 # the last notes update (with the lines said before Stop)
    assert (await snap(client))["session"]["approve_wait"] is None
    r = await client.post(f"/m/{SID}/api/approve", json={}, headers={"X-CSRF-Token": csrf})
    assert r.status == 200 and [a["name"] for a in (await r.json())["minutes"]["approvals"]] == ["Ann Lee"]


async def test_stopping_a_demo_stops_its_script(aiohttp_client):
    b = Bridge()
    app = web.Application()
    live_view.add_routes(app, b)
    ui.setup(app, b)
    client = await aiohttp_client(app)
    d = await (await client.post("/live/api/demo?speed=20&wait=1")).json()
    sid = d["id"]
    run = demo.RUNS[sid]
    m = Meeting(b, sid)
    for _ in range(200):                                                 # until the meeting is recording and talking
        if len(m.lines()) >= 3:
            break
        await asyncio.sleep(0.05)
    assert len(m.lines()) >= 3 and m.live
    r = await stop(client, sid)
    assert r.status == 200 and (await r.json())["stopped"]
    s = b.sessions[sid]
    assert s.finished and run.done and run.task.done() and Meeting(b, sid).status()[0] == "ended"
    lines, summary = len(Meeting(b, sid).lines()), list(run.summary)
    await asyncio.sleep(1.0)                                             # the script would have gone on by now
    assert len(Meeting(b, sid).lines()) == lines and list(run.summary) == summary
    assert access.read_record(sid)["ended_ms"]
    hub.forget(sid)
