"""API tests for the UI (ui/): access codes, the name cookie, permissions, the edit log, the guard,
XSS escaping, export, adapters and Demo mode. No meeting, no Attendee, no Groq.

Run from the repo root:  .venv/bin/python -m pytest 1_ingestion/tests
"""

import asyncio
import json
import time

import aiohttp
import pytest
from aiohttp import web
from datetime import date

import settings
from tests.test_consent import FakeBridge
from ui import access, adapters, askfeedback, demo, editlog, export, hub
from ui.meeting import Meeting
import bridge as bridge_module
import live_view
import ui

SID = "bot_ui_test"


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


class Bridge(FakeBridge):
    def __init__(self):
        super().__init__()
        self.live_url = "http://localhost:8776"


async def consented_meeting(b, sid=SID, names=("Ann Lee", "Bob Stone")):
    """A meeting where everyone said yes, with two transcript lines. Returns (session, code)."""
    s = b.session(sid)
    for n, name in enumerate(names, 1):
        await b.on_join_leave(s, {"participant_uuid": f"u{n}", "participant_name": name, "event_type": "join"})
    await b.on_bot_state(s, {"new_state": "joined_recording"})
    for n, name in enumerate(names, 1):
        await b.on_chat(s, {"text": "yes", "sender_uuid": f"u{n}", "sender_name": name})
    t0 = 1_700_000_000_000
    s.t0_ms = t0
    s.lines += [(t0 + 1000, t0 + 3000, names[0], "Hello everyone"), (t0 + 9000, t0 + 12000, names[1], "Hi Ann")]
    return s, access.CODES.get(sid)


@pytest.fixture
async def env(aiohttp_client):
    b = Bridge()
    app = web.Application()
    live_view.add_routes(app, b)
    ui.setup(app, b)
    async def ok(request):
        return web.Response(text="ok")
    app.router.add_post("/webhook", ok)  # like bridge.main()
    app.router.add_get("/health", ok)
    client = await aiohttp_client(app)
    s, code = await consented_meeting(b)
    yield b, client, s, code
    s.close()


async def join(client, code, name=None, sid=SID):
    """Enter the code (and pick a name). Returns the CSRF token."""
    r = await client.post(f"/m/{sid}/api/code", json={"code": code})
    assert r.status == 200, await r.text()
    csrf = (await r.json())["csrf"]
    if name:
        r = await client.post(f"/m/{sid}/api/name", json={"name": name}, headers={"X-CSRF-Token": csrf})
        assert r.status == 200, await r.text()
        csrf = (await r.json())["csrf"]
    return csrf


# ================= access codes =================

def test_code_alphabet_and_format():
    for _ in range(200):
        code = access.new_code()
        assert len(code) == 6 and not set(code) & set("0O1IL")
    assert access.pretty("K7QM4X") == "K7Q-M4X"
    assert access.normalize_code(" k7q-m4x ") == "K7QM4X"


async def test_share_message_once_after_consent_and_code_stored_hashed(monkeypatch):
    monkeypatch.setattr(settings, "PUBLIC_BASE_URL", "https://notes.example.org")
    b = Bridge()
    s, code = await consented_meeting(b)
    shares = [m for m in b.chat if "/m/bot_ui_test" in m]
    assert len(shares) == 1 and access.pretty(code) in shares[0] and "\n" not in shares[0]
    assert shares[0].startswith("Thanks, everyone agreed. Recording started. Live notes for everyone: https://notes.example.org/m/")
    stored = (settings.SESSIONS_DIR / SID / "access.json").read_text()
    assert code not in stored and access.pretty(code) not in stored
    # a late joiner pauses and resumes recording, but no second link is posted
    await b.on_join_leave(s, {"participant_uuid": "u3", "participant_name": "Cy", "event_type": "join"})
    await b.on_chat(s, {"text": "yes", "sender_uuid": "u3", "sender_name": "Cy"})
    assert len([m for m in b.chat if "/m/bot_ui_test" in m]) == 1
    s.close()


async def test_not_shared_before_consent(aiohttp_client):
    b = Bridge()
    app = web.Application()
    ui.setup(app, b)
    client = await aiohttp_client(app)
    s = b.session("bot_waiting")
    await b.on_join_leave(s, {"participant_uuid": "u1", "participant_name": "Ann", "event_type": "join"})
    await b.on_bot_state(s, {"new_state": "joined_recording"})
    d = await (await client.get("/m/bot_waiting/api/me")).json()
    assert d["state"] == "not_shared"
    s.close()


async def test_right_and_wrong_code(env):
    _, client, _, code = env
    assert (await (await client.get(f"/m/{SID}/api/me")).json())["state"] == "need_code"
    wrong = await client.post(f"/m/{SID}/api/code", json={"code": "AAAAAA"})
    assert wrong.status == 401 and (await wrong.json())["state"] == "wrong_code"
    r = await client.post(f"/m/{SID}/api/code", json={"code": access.pretty(code).lower()})
    assert r.status == 200
    cookie = r.headers["Set-Cookie"]
    assert "HttpOnly" in cookie and "SameSite=Lax" in cookie and f"Path=/m/{SID}" in cookie
    me = await (await client.get(f"/m/{SID}/api/me")).json()
    assert me["state"] == "need_name" and me["people"] == ["Ann Lee", "Bob Stone"]


async def test_code_tries_are_rate_limited(env):
    _, client, _, code = env
    statuses = [(await client.post(f"/m/{SID}/api/code", json={"code": "AAAAAA"})).status for _ in range(7)]
    assert statuses[:6] == [401] * 6 and statuses[6] == 429
    r = await client.post(f"/m/{SID}/api/code", json={"code": code})  # even the right code waits now
    assert r.status == 429 and int(r.headers["Retry-After"]) > 0


async def test_code_expires_after_the_meeting(env):
    b, client, s, code = env
    csrf = await join(client, code, "Ann Lee")
    s.state = "ended"
    access.mark_ended(SID, access.now_ms() - int((settings.VIEW_ACCESS_DAYS + 1) * 86_400_000))
    me = await (await client.get(f"/m/{SID}/api/me")).json()
    assert me["state"] == "expired"
    assert (await client.get(f"/m/{SID}/api/snapshot")).status == 410
    r = await client.post(f"/m/{SID}/api/code", json={"code": code})
    assert r.status == 410
    edit = await client.post(f"/m/{SID}/api/edit", json={"item": "s1", "base_version": 1, "changes": {"text": "x"}},
                             headers={"X-CSRF-Token": csrf})
    assert edit.status == 410


async def test_still_open_within_the_access_window(env):
    b, client, s, code = env
    await join(client, code, "Ann Lee")
    s.state = "ended"
    access.mark_ended(SID, access.now_ms() - 86_400_000)  # ended yesterday
    assert (await client.get(f"/m/{SID}/api/snapshot")).status == 200


async def test_access_stops_when_consent_is_withdrawn(env):
    b, client, s, code = env
    await join(client, code, "Ann Lee")
    assert (await client.get(f"/m/{SID}/api/snapshot")).status == 200
    await b.on_chat(s, {"text": "no", "sender_uuid": "u2", "sender_name": "Bob Stone"})
    assert not (settings.SESSIONS_DIR / SID / "access.json").exists()  # wiped with the session
    me = await (await client.get(f"/m/{SID}/api/me")).json()
    assert me["state"] == "declined"
    assert (await client.get(f"/m/{SID}/api/snapshot")).status == 410


async def test_new_code_signs_everyone_out(env):
    b, client, s, code = env
    await join(client, code, "Ann Lee")
    r = await client.post(f"/live/{SID}/api/rotate-code", json={})
    new = (await r.json())["code"]
    assert new != access.pretty(code)
    assert (await (await client.get(f"/m/{SID}/api/me")).json())["state"] == "need_code"
    assert (await client.post(f"/m/{SID}/api/code", json={"code": code})).status == 401
    assert (await client.post(f"/m/{SID}/api/code", json={"code": new})).status == 200


# ================= the name cookie =================

async def test_pick_name_from_the_consented_list(env):
    _, client, _, code = env
    csrf = await join(client, code)
    bad = await client.post(f"/m/{SID}/api/name", json={"name": "Mallory"}, headers={"X-CSRF-Token": csrf})
    assert bad.status == 400
    no_token = await client.post(f"/m/{SID}/api/name", json={"name": "Ann Lee"})
    assert no_token.status == 403
    ok = await client.post(f"/m/{SID}/api/name", json={"name": "Ann Lee"}, headers={"X-CSRF-Token": csrf})
    assert ok.status == 200
    me = await (await client.get(f"/m/{SID}/api/me")).json()
    assert me["state"] == "ok" and me["name"] == "Ann Lee" and me["can_edit"]


def test_cookie_signature_and_meeting_are_checked():
    value, payload = access.make_cookie(SID, 1, name="Ann Lee")
    assert access.read_cookie(SID, value)["n"] == "Ann Lee"
    assert access.read_cookie("bot_other", value) is None          # another meeting's cookie
    data, sig = value.rsplit(".", 1)
    forged = json.loads(__import__("base64").urlsafe_b64decode(data + "=="))
    forged["n"] = "Bob Stone"
    forged_data = __import__("base64").urlsafe_b64encode(json.dumps(forged).encode()).decode().rstrip("=")
    assert access.read_cookie(SID, f"{forged_data}.{sig}") is None  # name changed: signature fails
    assert access.read_cookie(SID, "garbage") is None


# ================= permissions =================

async def test_no_cookie_means_no_access_and_code_only_means_read_only(env):
    _, client, _, code = env
    assert (await client.get(f"/m/{SID}/api/snapshot")).status == 401
    assert (await client.post(f"/m/{SID}/api/edit", json={"item": "s1"})).status == 401
    csrf = await join(client, code)  # code, but no name yet
    snap = await client.get(f"/m/{SID}/api/snapshot")
    assert snap.status == 200 and (await snap.json())["me"]["can_edit"] is False
    r = await client.post(f"/m/{SID}/api/edit", json={"item": "s1", "base_version": 1, "changes": {"text": "x"}},
                          headers={"X-CSRF-Token": csrf})
    assert r.status == 403 and (await r.json())["state"] == "need_name"


async def test_writes_need_the_csrf_token(env):
    _, client, _, code = env
    await join(client, code, "Ann Lee")
    r = await client.post(f"/m/{SID}/api/edit", json={"item": "s1", "base_version": 1, "changes": {"text": "x"}})
    assert r.status == 403 and (await r.json())["state"] == "csrf"
    r = await client.post(f"/live/{SID}/api/edit", json={"item": "s1", "base_version": 1, "changes": {"text": "x"}},
                          headers={"Origin": str(client.make_url("")).rstrip("/")})
    assert r.status == 403  # organizer page writes need the organizer token too


async def test_tunnel_requests_only_reach_participant_pages(env):
    _, client, _, _ = env
    tunnel = {"Cf-Connecting-Ip": "203.0.113.9", "Host": "abc.trycloudflare.com"}
    for path in ("/live", "/live/api/meetings", f"/live/{SID}", f"/live/{SID}/api/snapshot", "/live/api/sessions",
                 f"/live/{SID}/logs", "/health"):
        assert (await client.get(path, headers=tunnel)).status == 404, path
    assert (await client.post("/webhook", json={}, headers=tunnel)).status == 404
    assert (await client.post("/live/api/demo", headers=tunnel)).status == 404
    page = await client.get(f"/m/{SID}", headers=tunnel)
    assert page.status == 200 and "Content-Security-Policy" in page.headers
    assert (await client.get("/static/css/app.css", headers=tunnel)).status == 200
    assert (await client.get(f"/m/{SID}/api/me", headers=tunnel)).status == 200


async def test_cross_site_writes_are_refused(env):
    _, client, _, code = env
    evil = {"Origin": "https://evil.example"}
    assert (await client.post(f"/m/{SID}/api/code", json={"code": code}, headers=evil)).status == 403
    assert (await client.post("/live/api/demo", headers=evil)).status == 403
    assert (await client.post("/live/api/demo", headers={"Sec-Fetch-Site": "cross-site"})).status == 403
    # a browser on our own origin still needs the organizer token for organizer writes
    own = {"Origin": str(client.make_url("")).rstrip("/"), "Sec-Fetch-Mode": "cors"}
    assert (await client.post("/live/api/public-url", json={"url": ""}, headers=own)).status == 403


# ================= the edit log =================

async def end_meeting(b, s):
    """The meeting ends as Attendee reports it, and its last notes update is done: the minutes can be approved now
    (they can't while the meeting runs)."""
    s.state = "ended"
    await b.on_bot_state(s, {"old_state": "joined_recording", "new_state": "ended"})
    if s.final_notes is not None:
        await s.final_notes


async def approve_all(client, csrf, sid=SID):
    """Both attendees approve the minutes: Bob through the organizer page (picking his name), then Ann (csrf),
    whose approval completes it. Returns Ann's response."""
    r = await client.post(f"/live/{sid}/api/approve", json={},
                          headers={"X-CSRF-Token": access.ORGANIZER_TOKEN, "X-LM-Name": "Bob Stone"})
    assert r.status == 200, await r.text()
    return await client.post(f"/m/{sid}/api/approve", json={}, headers={"X-CSRF-Token": csrf})


async def edit(client, csrf, item, base, sid=SID, **changes):
    return await client.post(f"/m/{sid}/api/edit", json={"item": item, "base_version": base, "changes": changes},
                             headers={"X-CSRF-Token": csrf})


async def test_edits_are_appended_with_versions(env):
    _, client, _, code = env
    csrf = await join(client, code, "Ann Lee")
    r = await edit(client, csrf, "s1", 1, text="Agreed to ship on Friday")
    assert r.status == 200
    item = (await r.json())["item"]
    assert item["version"] == 2 and item["edited_by"] == "Ann Lee" and item["text"] == "Agreed to ship on Friday"
    path = settings.SESSIONS_DIR / SID / "edits.jsonl"
    first = path.read_text()
    row = json.loads(first)
    assert {k: row[k] for k in ("who", "item", "field", "after", "version", "op")} == {
        "who": "Ann Lee", "item": "s1", "field": "text", "after": "Agreed to ship on Friday", "version": 2, "op": "update"}
    assert row["before"].startswith("Sample:") and row["ms"] > 0
    await edit(client, csrf, "a1", 1, owner="Bob Stone", due="2026-12-01")
    text = path.read_text()
    assert text.startswith(first)                       # append only: the first line is untouched
    rows = [json.loads(line) for line in text.splitlines()]
    assert len(rows) == 3 and rows[1]["change"] == rows[2]["change"]  # one save, two fields, one change id
    assert (await edit(client, csrf, "s1", 2, text="Agreed to ship on Friday")).status == 200  # no-op
    assert len(path.read_text().splitlines()) == 3


async def test_second_save_on_the_same_version_conflicts(env):
    _, client, _, code = env
    ann = await join(client, code, "Ann Lee")
    assert (await edit(client, ann, "a1", 1, text="Ann's version")).status == 200
    async with aiohttp.ClientSession(cookie_jar=aiohttp.CookieJar(unsafe=True)) as other:  # a second browser
        r = await other.post(client.make_url(f"/m/{SID}/api/code"), json={"code": code})
        bob = (await r.json())["csrf"]
        r = await other.post(client.make_url(f"/m/{SID}/api/name"), json={"name": "Bob Stone"},
                             headers={"X-CSRF-Token": bob})
        bob = (await r.json())["csrf"]
        r = await other.post(client.make_url(f"/m/{SID}/api/edit"),
                             json={"item": "a1", "base_version": 1, "changes": {"text": "Bob's version"}},
                             headers={"X-CSRF-Token": bob})
        assert r.status == 409
        d = await r.json()
        assert d["state"] == "conflict" and d["item"]["text"] == "Ann's version" and d["item"]["version"] == 2
        assert d["last_change"]["who"] == "Ann Lee"


async def test_undo_writes_a_new_entry(env):
    _, client, _, code = env
    csrf = await join(client, code, "Ann Lee")
    original = (await (await client.get(f"/m/{SID}/api/snapshot")).json())["summary"]["items"][0]["text"]
    change = (await (await edit(client, csrf, "s1", 1, text="Typo here")).json())["change"]
    r = await client.post(f"/m/{SID}/api/undo", json={"item": "s1", "change": change}, headers={"X-CSRF-Token": csrf})
    item = (await r.json())["item"]
    assert r.status == 200 and item["text"] == original and item["version"] == 3
    rows = [json.loads(x) for x in (settings.SESSIONS_DIR / SID / "edits.jsonl").read_text().splitlines()]
    assert [r["op"] for r in rows] == ["update", "undo"] and rows[1]["undo_of"] == change
    hist = await (await client.get(f"/m/{SID}/api/history?item=s1")).json()
    assert [c["op"] for c in hist["changes"]] == ["undo", "update"]
    # an older change can't be undone once something newer happened
    r = await client.post(f"/m/{SID}/api/undo", json={"item": "s1", "change": change}, headers={"X-CSRF-Token": csrf})
    assert r.status == 409 and (await r.json())["reason"] == "newer"


async def test_add_delete_and_restore_an_action_item(env):
    _, client, _, code = env
    csrf = await join(client, code, "Bob Stone")
    r = await client.post(f"/m/{SID}/api/create", json={"kind": "action", "fields": {"text": "Book the room", "owner": "Ann Lee"}},
                          headers={"X-CSRF-Token": csrf})
    new = (await r.json())["item"]
    assert new["origin"] == "added" and new["created_by"] == "Bob Stone" and new["status"] == "pending"
    r = await client.post(f"/m/{SID}/api/delete", json={"item": new["id"], "base_version": 1}, headers={"X-CSRF-Token": csrf})
    change = (await r.json())["change"]
    ids = [a["id"] for a in (await (await client.get(f"/m/{SID}/api/snapshot")).json())["actions"]["items"]]
    assert new["id"] not in ids
    await client.post(f"/m/{SID}/api/undo", json={"item": new["id"], "change": change}, headers={"X-CSRF-Token": csrf})
    ids = [a["id"] for a in (await (await client.get(f"/m/{SID}/api/snapshot")).json())["actions"]["items"]]
    assert new["id"] in ids


async def test_approve_items_and_minutes(env):
    b, client, s, code = env
    await end_meeting(b, s)                      # the minutes are approved after the meeting
    csrf = await join(client, code, "Ann Lee")
    item = (await (await edit(client, csrf, "a1", 1, status="approved")).json())["item"]
    assert item["approved_by"] == "Ann Lee"
    r = await client.post(f"/m/{SID}/api/approve", json={}, headers={"X-CSRF-Token": csrf})
    minutes = (await r.json())["minutes"]
    assert [a["name"] for a in minutes["approvals"]] == ["Ann Lee"] and minutes["waiting"] == ["Bob Stone"]
    assert minutes["changed_since"] is False and minutes["approved"] is None and not minutes["locked"]
    await asyncio.sleep(0.01)
    await edit(client, csrf, "s2", 1, text="Changed after approval")   # a real edit before the minutes lock
    minutes = (await (await client.get(f"/m/{SID}/api/snapshot")).json())["session"]["minutes"]
    assert minutes["changed_since"] is True and minutes["approvals"] == []
    assert [c["name"] for c in minutes["cleared"]] == ["Ann Lee"] and minutes["cleared"][0]["by"] == "Ann Lee"
    await end_meeting(b, s)
    minutes = (await (await approve_all(client, csrf)).json())["minutes"]
    assert minutes["approved"]["how"] == "everyone" and minutes["approved"]["approved_by"] == ["Bob Stone", "Ann Lee"]
    assert minutes["locked"] and minutes["changed_since"] is False
    r = await edit(client, csrf, "s2", 2, text="Too late")
    assert r.status == 409 and (await r.json())["state"] == "locked"


@pytest.mark.parametrize("changes,why", [
    ({"due": "next friday"}, "Due date"), ({"status": "maybe"}, "Status"), ({"text": "x" * 301}, "too long"),
    ({"text": "   "}, "empty"), ({"color": "red"}, "can't be edited")])
async def test_bad_edits_are_refused(env, changes, why):
    _, client, _, code = env
    csrf = await join(client, code, "Ann Lee")
    r = await client.post(f"/m/{SID}/api/edit", json={"item": "a1", "base_version": 1, "changes": changes},
                          headers={"X-CSRF-Token": csrf})
    assert r.status == 400 and why in (await r.json())["error"]


async def test_whole_log_for_the_organizer_filterable_by_person(env):
    _, client, _, code = env
    csrf = await join(client, code, "Ann Lee")
    await edit(client, csrf, "s1", 1, text="One")
    await client.post(f"/live/{SID}/api/edit", json={"item": "s2", "base_version": 1, "changes": {"text": "Two"}},
                      headers={"X-CSRF-Token": access.ORGANIZER_TOKEN, "X-LM-Name": "Bob Stone"})
    log = await (await client.get(f"/live/{SID}/api/editlog")).json()
    assert log["people"] == ["Ann Lee", "Bob Stone"] and len(log["changes"]) == 2
    only = await (await client.get(f"/live/{SID}/api/editlog?who=Bob+Stone")).json()
    assert [c["who"] for c in only["changes"]] == ["Bob Stone"] and only["changes"][0]["role"] == "organizer"
    assert (await client.get(f"/m/{SID}/api/editlog")).status in (404, 405)  # organizer only


# ================= XSS, export, contract =================

XSS = '<img src=x onerror="alert(1)"> **bold** | pipe'


async def test_user_text_is_escaped_in_export_and_kept_as_data_in_json(env):
    b, client, s, code = env
    s.lines.append((s.t0_ms + 20_000, s.t0_ms + 22_000, "Ann Lee", XSS))
    csrf = await join(client, code, "Ann Lee")
    await edit(client, csrf, "a1", 1, text=XSS, owner="<b>Bob</b>")
    snap = await client.get(f"/m/{SID}/api/snapshot")
    assert snap.content_type == "application/json"
    assert any(line["text"] == XSS for line in (await snap.json())["lines"])  # raw data; the page uses textContent
    md = await (await client.get(f"/m/{SID}/api/export.md")).text()
    assert "<img" not in md and "<b>" not in md and "&lt;img" in md and "\\| pipe" in md and "\\*\\*bold" in md
    html = await (await client.get(f"/m/{SID}")).text()
    assert XSS not in html and "Ann Lee" not in html  # the page has no meeting data in it; the app reads JSON


async def test_pages_have_a_strict_csp(env):
    _, client, _, _ = env
    for path in (f"/m/{SID}", "/live", f"/live/{SID}"):
        r = await client.get(path)
        csp = r.headers["Content-Security-Policy"]
        assert "script-src 'self' 'nonce-" in csp and "frame-ancestors 'none'" in csp and "unsafe-inline" not in csp
        assert r.headers["X-Content-Type-Options"] == "nosniff"


async def test_export_markdown_minutes(env):
    b, client, s, code = env
    csrf = await join(client, code, "Ann Lee")
    await edit(client, csrf, "a1", 1, owner="Bob Stone", due="2026-12-01")
    await end_meeting(b, s)
    await approve_all(client, csrf)
    r = await client.get(f"/m/{SID}/api/export.md?tz=300")
    md = await r.text()
    assert r.content_type == "text/markdown" and "attachment" in r.headers["Content-Disposition"]
    assert md.startswith("# Untitled meeting")
    for part in ("**Attendees:** Ann Lee, Bob Stone", "## Summary", "## Decisions", "## Action items",
                 f"| Bob Stone | {date(2026, 12, 1).strftime('%a, %b %d').replace(' 0', ' ')} | Pending |",
                 "**Status:** Approved by everyone (Bob Stone, Ann Lee)", "## Edit history",
                 "4 changes by Ann Lee, Bob Stone", "sample data"):
        assert part in md, part


def test_adapter_shapes_match_the_contract():
    class M:  # the bits of a Meeting the adapters use
        sid, demo = "bot_x", False

        def line_id_for(self, ms):
            return None
    for source in (adapters.summary_source(M()), adapters.actions_source(M())):
        assert set(source) >= {"items", "sample", "label", "note"}
    for item in adapters.summary_source(M())["items"]:
        assert {"id", "text", "source_line_ids", "version"} <= set(item) and isinstance(item["source_line_ids"], list)
    for item in adapters.actions_source(M())["items"]:
        assert {"id", "text", "owner", "due", "status", "source_line_ids", "version"} <= set(item)
        assert item["status"] in editlog.STATUSES["action"]
    answer = adapters.ask_source("What did we decide about the launch date?")
    assert answer["question"].startswith("What") and answer["source_meetings"]
    assert {"id", "title", "date"} <= set(answer["source_meetings"][0])
    assert adapters.ask_source("zebra?")["source_meetings"] == []


async def test_snapshot_lines_match_the_contract(env):
    _, client, _, code = env
    await join(client, code)
    lines = (await (await client.get(f"/m/{SID}/api/snapshot")).json())["lines"]
    assert [l["speaker"] for l in lines] == ["Ann Lee", "Bob Stone"]
    assert {"id", "speaker", "start", "end", "text"} <= set(lines[0]) and lines[0]["start"] == 1.0
    assert lines[0]["id"] == "t1700000001000"


def test_meeting_read_back_from_disk_after_a_restart(tmp_path):
    b = Bridge()

    async def run():
        s, code = await consented_meeting(b, "bot_disk")
        for n, (start, end, who, text) in enumerate(s.lines, 1):
            s.piece_log.write(json.dumps({"n": n, "speaker": who, "start_ms": start, "speech_end_ms": end,
                                          "text": text, "status": 200}) + "\n")
        s.piece_log.flush()
        ui.meeting_ended(s)
        s.close()
        return [l["id"] for l in Meeting(b, "bot_disk").lines()]
    live_ids = asyncio.run(run())
    m = Meeting(Bridge(), "bot_disk")  # a new bridge: nothing in memory
    assert [l["id"] for l in m.lines()] == live_ids
    assert m.consented() == ["Ann Lee", "Bob Stone"] and m.status()[0] == "ended"


# ================= organizer pages and Demo mode =================

async def test_organizer_pages_are_the_only_ui(env):
    _, client, _, _ = env
    home = await (await client.get("/live")).text()
    assert 'id="root"' in home and "home.js" in home
    page = await (await client.get(f"/live/{SID}")).text()
    assert '"role": "organizer"' in page
    # the old pages (home.html, live.html) are gone: ?classic=1 gets the same new page
    assert 'id="root"' in await (await client.get(f"/live/{SID}?classic=1")).text()
    assert (await client.get(f"/live/{SID}/data")).status == 200  # the JSON endpoints still answer
    assert isinstance(await (await client.get("/live/api/sessions")).json(), list)


async def test_sse_stream_sends_snapshot_then_changes(env):
    _, client, _, code = env
    csrf = await join(client, code, "Ann Lee")
    r = await client.get(f"/m/{SID}/api/stream")
    assert r.headers["Content-Type"].startswith("text/event-stream")
    events = []

    async def read():
        event = None
        async for raw in r.content:
            line = raw.decode().rstrip("\n")
            if line.startswith("event: "):
                event = line[7:]
            elif line.startswith("data: ") and event:
                events.append((event, json.loads(line[6:])))
                if event == "summary":
                    return
    reader = asyncio.ensure_future(read())
    await asyncio.sleep(0.3)
    assert events[0][0] == "snapshot"
    t0 = time.monotonic()
    await edit(client, csrf, "s1", 1, text="Live edit")
    await asyncio.wait_for(reader, 3)
    assert events[-1][1]["items"][0]["text"] == "Live edit" and time.monotonic() - t0 < 2
    r.close()


async def test_demo_runs_the_real_consent_flow(aiohttp_client):
    b = Bridge()
    app = web.Application()
    live_view.add_routes(app, b)
    ui.setup(app, b)
    client = await aiohttp_client(app)
    r = await client.post("/live/api/demo?speed=60&wait=1")
    d = await r.json()
    sid = d["id"]
    assert r.status == 200 and sid.startswith("demo_") and len(d["code"]) == 7 and d["participant_url"].endswith(f"/m/{sid}")
    run = demo.RUNS[sid]
    await asyncio.wait_for(run.task, 15)
    s = b.sessions[sid]
    assert "In this meeting:\n• Maya Chen\n• Daniel Okafor\n• Priya Raman" in b.chat[0]
    shares = [m for m in b.chat if "Live notes for everyone:" in m]
    assert len(shares) == 1 and d["code"] in shares[0] and shares[0].startswith("Thanks, everyone agreed. Recording started.")
    assert "Paused: waiting for Leo Martins to reply yes." in b.chat
    assert "Thanks, everyone agreed. Recording resumed." in b.chat
    assert run.dropped == 1                                   # said while Leo hadn't answered yet: not kept
    m = Meeting(b, sid)
    assert m.status()[0] == "ended" and len(m.lines()) > 25
    summary = adapters.summary_source(m)["items"]
    s4 = next(i for i in summary if i["id"] == "s4")
    assert s4["type"] == "decision" and s4["version"] == 2 and "December 9" in s4["text"] and s4["source_line_ids"]
    actions = adapters.actions_source(m)["items"]
    assert [a["owner"] for a in actions] == ["Daniel Okafor", "Priya Raman"] and all(a["due"] for a in actions)
    assert all(lid in {l["id"] for l in m.lines()} for a in actions for lid in a["source_line_ids"])
    assert access.read_record(sid)["ended_ms"]               # the access window started
    assert s.demo
    hub.forget(sid)


def test_real_bridge_never_calls_attendee_for_demo_sessions():
    real = bridge_module.Bridge(http=None, consent_required=True)  # http=None: any real call would crash
    s = real.session("demo_check")
    s.demo = True
    try:
        assert asyncio.run(real.attendee(s, "send_chat_message", {"message": "hi"})) == 200
    finally:
        s.close()


# ================= live updates through proxies, and what a tunnel can reach =================
# Cloudflare quick tunnels don't pass Server-Sent Events on, so the page renders from GET /snapshot
# and falls back to the long poll (/poll). These check the pieces of that.

async def test_poll_answers_at_once_then_waits_and_sends_only_new_lines(env):
    b, client, s, code = env
    csrf = await join(client, code, "Ann Lee")
    first = await (await client.get(f"/m/{SID}/api/poll")).json()
    assert [e[0] for e in first["events"]] == ["snapshot"] and first["v"]
    last_id = first["events"][0][1]["lines"][-1]["id"]
    waiting = asyncio.ensure_future(client.get(f"/m/{SID}/api/poll?v={first['v']}&after={last_id}"))
    await asyncio.sleep(0.4)
    assert not waiting.done()                                      # nothing new: the request is held
    t0 = time.monotonic()
    s.lines.append((s.t0_ms + 30_000, s.t0_ms + 32_000, "Bob Stone", "A brand new line"))
    s.touch()
    d = await (await waiting).json()
    assert time.monotonic() - t0 < 2 and d["v"] != first["v"]
    lines = dict(d["events"])["lines"]["upsert"]
    assert [l["text"] for l in lines] == ["Hi Ann", "A brand new line"]  # the last line again (it may grow) + the new one
    assert {"session", "people", "summary", "actions", "presence", "me"} <= dict(d["events"]).keys()
    # an edit wakes a waiting poll too
    waiting = asyncio.ensure_future(client.get(f"/m/{SID}/api/poll?v={d['v']}&after={lines[-1]['id']}"))
    await asyncio.sleep(0.3)
    await edit(client, csrf, "s1", 1, text="Edited while someone polls")
    d2 = dict((await (await waiting).json())["events"])
    assert d2["summary"]["items"][0]["text"] == "Edited while someone polls"


async def test_poll_resyncs_and_stops_when_access_ends(env):
    b, client, s, code = env
    await join(client, code, "Ann Lee")
    first = await (await client.get(f"/m/{SID}/api/poll")).json()
    d = await (await client.get(f"/m/{SID}/api/poll?v=stale&after=t_unknown")).json()
    assert [e[0] for e in d["events"]] == ["snapshot"]            # an unknown line id: full snapshot
    await b.on_chat(s, {"text": "no", "sender_uuid": "u2", "sender_name": "Bob Stone"})
    r = await client.get(f"/m/{SID}/api/poll?v={first['v']}")
    assert r.status == 410 and (await r.json())["state"] == "declined"
    assert (await client.get("/m/bot_nope/api/poll")).status == 404


async def test_pollers_count_as_viewing(env):
    _, client, _, code = env
    await join(client, code, "Bob Stone")
    await client.get(f"/m/{SID}/api/poll")
    snap = await (await client.get(f"/live/{SID}/api/snapshot")).json()
    assert "Bob Stone" in snap["presence"]["online"]


async def test_stream_is_proxy_friendly_and_pings(env, monkeypatch):
    from ui import routes
    monkeypatch.setattr(routes, "STREAM_HEARTBEAT_S", 0.3)
    _, client, _, code = env
    await join(client, code, "Ann Lee")
    r = await client.get(f"/m/{SID}/api/stream")
    assert r.headers["Cache-Control"] == "no-cache, no-transform" and r.headers["X-Accel-Buffering"] == "no"
    assert r.headers["Content-Encoding"] == "identity" and r.headers["Content-Type"].startswith("text/event-stream")
    seen = b""
    async def read():
        nonlocal seen
        async for chunk in r.content.iter_any():
            seen += chunk
            if b"event: ping" in seen:
                return
    await asyncio.wait_for(read(), 5)
    assert seen.startswith(b":" + b" " * 2048) and b"event: snapshot" in seen
    r.close()


async def test_bare_tunnel_address_shows_a_friendly_page(env):
    _, client, _, _ = env
    tunnel = {"Cf-Connecting-Ip": "203.0.113.9", "Host": "abc.trycloudflare.com"}
    r = await client.get("/", headers=tunnel)
    text = await r.text()
    assert r.status == 200 and "Open the link from your meeting chat" in text and "Content-Security-Policy" in r.headers
    local = await client.get("/", allow_redirects=False)
    assert local.status == 302 and local.headers["Location"] == "/live"  # on this computer: the organizer home


async def test_every_route_but_the_participant_ones_is_blocked_through_a_tunnel(aiohttp_client):
    """Builds the app like bridge.main() and tries EVERY registered route through a tunnel."""
    b = Bridge()
    app = web.Application()

    async def ok(request):
        return web.Response(text="ok")
    app.router.add_get("/attendee-websocket", ok)   # bridge.main(): the audio websocket
    app.router.add_post("/webhook", ok)
    app.router.add_get("/health", ok)
    live_view.add_routes(app, b)
    ui.setup(app, b)
    client = await aiohttp_client(app)
    s, code = await consented_meeting(b)
    tunnel = {"Cf-Connecting-Ip": "203.0.113.9", "Host": "abc.trycloudflare.com"}
    reached, blocked = [], []
    for route in app.router.routes():
        info = route.resource.get_info() if route.resource else {}
        path = info.get("path") or info.get("formatter")
        if path is None:                       # the static files
            path = info.get("prefix", "/static") + "/css/app.css"
        path = path.replace("{sid}", SID).replace("{bot_id}", SID)
        if route.method not in ("GET", "POST") or path in ("/", ):
            continue
        r = await client.request(route.method, path, headers=tunnel, json={} if route.method == "POST" else None)
        (blocked if r.status == 404 else reached).append(f"{route.method} {path}")
    assert reached and blocked
    for r in reached:
        assert r.split(" ", 1)[1].startswith(("/m/", "/static/", "/favicon.ico")), f"reachable through a tunnel: {r}"
    for must in ("GET /live", "GET /live/api/sessions", "POST /live/api/send", "GET /live/api/meetings",
                 "POST /live/api/demo", "POST /live/api/public-url", f"GET /live/{SID}/logs", f"GET /live/{SID}/data",
                 f"GET /live/{SID}/api/editlog", f"GET /live/{SID}/api/snapshot", f"POST /live/{SID}/api/edit",
                 f"POST /live/{SID}/api/rotate-code", "POST /webhook", "GET /health", "GET /attendee-websocket"):
        assert must in blocked, must
    s.close()


# ================= edits are protected from later LLM runs; approval hooks for the knowledge base =================

def fake_summary(monkeypatch, items):
    """Make summary_source return `items` (a list the test changes, like a summarizer rerunning)."""
    monkeypatch.setattr(adapters, "summary_source",
                        lambda m: {"items": [dict(i) for i in items], "sample": False, "label": None, "note": ""})


async def snapshot_items(client):
    return {i["id"]: i for i in (await (await client.get(f"/live/{SID}/api/snapshot")).json())["summary"]["items"]}


async def test_an_llm_rerun_never_overwrites_what_a_person_edited_or_approved(env, monkeypatch):
    _, client, _, code = env
    gen = [{"id": "s1", "text": "Ship Friday", "type": "point", "source_line_ids": [], "version": 1},
           {"id": "s2", "text": "Budget is tight", "type": "point", "source_line_ids": [], "version": 1},
           {"id": "s3", "text": "Nobody touches this", "type": "point", "source_line_ids": [], "version": 1}]
    fake_summary(monkeypatch, gen)
    csrf = await join(client, code, "Ann Lee")
    assert (await edit(client, csrf, "s1", 1, status="approved")).status == 200      # approved, text untouched
    assert (await edit(client, csrf, "s2", 1, text="Budget is fine after all")).status == 200
    # the summarizer runs again: rewrites every item, changes s2's type, then drops s2 altogether
    gen[0].update(text="Ship Monday", version=2)
    gen[1].update(text="LLM rewrite", type="decision", version=2)
    gen[2].update(text="Summarizer's newer wording", version=2)
    items = await snapshot_items(client)
    assert items["s1"]["text"] == "Ship Friday" and items["s1"]["status"] == "approved"   # approved: frozen whole
    assert items["s2"]["text"] == "Budget is fine after all" and items["s2"]["type"] == "point"
    assert items["s3"]["text"] == "Summarizer's newer wording"                      # untouched: follows the LLM
    del gen[1]
    items = await snapshot_items(client)
    assert items["s2"]["text"] == "Budget is fine after all"                         # still there
    rows = [json.loads(x) for x in (settings.SESSIONS_DIR / SID / "edits.jsonl").read_text().splitlines()]
    assert rows[0]["base"] == {"id": "s1", "text": "Ship Friday", "type": "point", "status": "draft",
                               "source_line_ids": [], "version": 1}               # what the freeze is based on


async def test_approving_freezes_the_minutes_against_later_llm_updates(env, monkeypatch):
    b, client, s, code = env
    await end_meeting(b, s)
    gen = [{"id": "s1", "text": "Approved wording", "type": "point", "source_line_ids": [], "version": 1}]
    fake_summary(monkeypatch, gen)
    csrf = await join(client, code, "Ann Lee")
    await client.post(f"/m/{SID}/api/approve", json={}, headers={"X-CSRF-Token": csrf})   # one approval freezes them
    gen[0].update(text="Later LLM wording", version=2)
    gen.append({"id": "s9", "text": "A point the LLM added after approval", "type": "point", "source_line_ids": [], "version": 1})
    snap = await (await client.get(f"/live/{SID}/api/snapshot")).json()
    assert [i["text"] for i in snap["summary"]["items"]] == ["Approved wording"]       # nothing changed
    m = snap["session"]["minutes"]
    assert not m["changed_since"] and [a["name"] for a in m["approvals"]] == ["Ann Lee"]  # no flag, approval stands
    # Ann withdraws: the minutes stay as they were when first approved (the LLM can't change them any more)
    r = await client.post(f"/m/{SID}/api/approve", json={"withdraw": True}, headers={"X-CSRF-Token": csrf})
    assert (await r.json())["minutes"]["approvals"] == []
    assert [i["text"] for i in (await snapshot_items(client)).values()] == ["Approved wording"]


async def test_approval_hook_gets_the_record_and_withdrawing_or_deletion_unapproves(env, monkeypatch):
    b, client, s, code = env
    calls = []
    monkeypatch.setattr(adapters, "minutes_approved", lambda sid, record: calls.append(("approved", sid, record)))
    monkeypatch.setattr(adapters, "minutes_unapproved", lambda sid: calls.append(("unapproved", sid)))
    csrf = await join(client, code, "Ann Lee")
    await edit(client, csrf, "a1", 1, owner="Bob Stone")
    await end_meeting(b, s)
    assert (await approve_all(client, csrf)).status == 200
    await asyncio.sleep(0.3)
    assert len(calls) == 1
    kind, sid, record = calls[-1]
    assert (kind, sid) == ("approved", SID)
    assert {"meeting_id", "title", "platform", "demo", "sample", "started_ms", "ended_ms", "attendees", "transcript",
            "summary", "actions", "approved_by", "approved_ms", "closed", "approval", "minutes_version"} <= set(record)
    assert record["approved_by"] == ["Bob Stone", "Ann Lee"] and record["closed"] == "everyone"
    assert record["attendees"] == ["Ann Lee", "Bob Stone"]
    assert record["actions"][0]["owner"] == "Bob Stone" and record["transcript"][0]["text"] == "Hello everyone"
    assert ui.approved_minutes(SID)["approved_ms"] == record["approved_ms"]
    assert [r["meeting_id"] for r in ui.all_approved_minutes()] == [SID]
    # Ann withdraws her own approval: not approved any more
    await client.post(f"/m/{SID}/api/approve", json={"withdraw": True}, headers={"X-CSRF-Token": csrf})
    await asyncio.sleep(0.3)
    assert calls[-1] == ("unapproved", SID) and ui.approved_minutes(SID) is None
    await client.post(f"/m/{SID}/api/approve", json={}, headers={"X-CSRF-Token": csrf})   # and approves again
    await asyncio.sleep(0.3)
    assert calls[-1][0] == "approved" and calls[-1][2]["approved_by"] == ["Bob Stone", "Ann Lee"]
    await b.on_chat(s, {"text": "no", "sender_uuid": "u2", "sender_name": "Bob Stone"})  # deleted: forget it
    await asyncio.sleep(0.3)
    assert calls[-1] == ("unapproved", SID) and ui.approved_minutes(SID) is None


async def test_a_slow_or_async_ask_source_does_not_block_the_bridge(env, monkeypatch):
    _, client, _, code = env
    csrf = await join(client, code, "Ann Lee")

    def slow(question, meeting, scope=None):  # e.g. an LLM call
        time.sleep(0.8)
        return {"question": question, "answer": "slow", "source_meetings": [], "sample": False}
    monkeypatch.setattr(adapters, "ask_source", slow)
    asking = asyncio.ensure_future(client.post(f"/m/{SID}/api/ask", json={"question": "hi"}, headers={"X-CSRF-Token": csrf}))
    await asyncio.sleep(0.1)
    t0 = time.monotonic()
    assert (await client.get(f"/m/{SID}/api/snapshot")).status == 200
    assert time.monotonic() - t0 < 0.4                                   # the page still answers meanwhile
    assert (await (await asking).json())["answer"] == "slow"

    async def fast(question, meeting, scope=None):
        return {"question": question, "answer": "async", "source_meetings": [], "sample": False}
    monkeypatch.setattr(adapters, "ask_source", fast)
    r = await client.post(f"/m/{SID}/api/ask", json={"question": "hi"}, headers={"X-CSRF-Token": csrf})
    assert (await r.json())["answer"] == "async"


async def test_answers_are_kept_and_people_can_vote_on_them(env, monkeypatch):
    """Each Ask answer is kept in sessions/<id>/ask.jsonl with an id; thumbs up / down (+ a comment) go in the same
    append-only file, and a person's latest vote counts (ui/askfeedback.py)."""
    _, client, _, code = env
    csrf = await join(client, code, "Ann Lee")
    hdr = {"X-CSRF-Token": csrf}

    def answer(question, meeting, scope=None):
        return {"question": question, "answer": "We chose oak.", "sample": False,
                "source_meetings": [{"id": "bot_other", "title": "Design review"}],
                "confidence": {"score": 0.81, "label": "high", "explanation": ""}, "answered_by": "extractive"}
    monkeypatch.setattr(adapters, "ask_source", answer)
    r = await (await client.post(f"/m/{SID}/api/ask", json={"question": "Oak or pine?"}, headers=hdr)).json()
    aid = r["answer_id"]
    assert aid and r["answer"] == "We chose oak."
    [kept] = askfeedback.rows(SID)
    assert kept["op"] == "answer" and kept["id"] == aid and kept["who"] == "Ann Lee" and kept["question"] == "Oak or pine?"
    assert kept["sources"] == ["bot_other"] and kept["confidence"] == 0.81

    async def vote(v, comment="", answer_id=aid):
        return await client.post(f"/m/{SID}/api/ask-feedback", json={"answer_id": answer_id, "vote": v, "comment": comment},
                                 headers=hdr)
    assert (await (await vote("up")).json()) == {"ok": True, "vote": "up", "comment": ""}
    assert askfeedback.summary(SID) == {"answers": 1, "up": 1, "down": 0, "down_share": 0.0}
    r = await vote("down", "  It was   pine, not oak. ")
    assert (await r.json())["comment"] == "It was pine, not oak."
    assert askfeedback.summary(SID) == {"answers": 1, "up": 0, "down": 1, "down_share": 1.0}   # the latest vote counts
    assert [x["op"] for x in askfeedback.rows(SID)] == ["answer", "feedback", "feedback"]        # nothing overwritten
    assert (await vote("none")).status == 200 and askfeedback.summary(SID)["down"] == 0          # taken back
    assert (await vote("meh")).status == 400
    assert (await vote("up", answer_id="nope")).status == 404
    r = await client.post(f"/m/{SID}/api/ask-feedback", json={"answer_id": aid, "vote": "up"}, headers={"X-CSRF-Token": "x"})
    assert r.status == 403


async def test_pause_stops_recording_until_someone_resumes(env):
    """Pause (an attendee or the organizer): the gate closes, Attendee pauses, the chat says who; nothing is kept
    while paused, even when everyone has said yes. Resume reopens it; both are in consent.jsonl."""
    b, client, s, code = env
    csrf = await join(client, code, "Ann Lee")
    hdr = {"X-CSRF-Token": csrf}
    assert s.recording
    r = await client.post(f"/m/{SID}/api/pause", json={"paused": True}, headers=hdr)
    assert await r.json() == {"paused": True, "paused_by": "Ann Lee", "status": "paused"}
    assert not s.recording and b.calls[-1] == "pause_recording"
    assert b.chat[-1].startswith("Paused by Ann Lee: nothing is recorded")
    snap = await (await client.get(f"/m/{SID}/api/snapshot")).json()
    assert snap["session"]["status"] == "paused" and snap["session"]["paused_by"] == "Ann Lee"
    await b.evaluate(s)                     # the consent gate (e.g. someone rejoins and says yes) doesn't reopen it
    assert not s.recording
    assert (await (await client.post(f"/m/{SID}/api/pause", json={"paused": True}, headers=hdr)).json())["paused_by"] == "Ann Lee"
    r = await client.post(f"/live/{SID}/api/pause", json={"paused": False}, headers={"X-CSRF-Token": access.ORGANIZER_TOKEN})
    assert await r.json() == {"paused": False, "paused_by": None, "status": "recording"}
    assert s.recording and b.calls[-1] == "resume_recording" and b.chat[-1] == "Resumed by the organizer. Recording again."
    events = [json.loads(l)["event"] for l in (settings.SESSIONS_DIR / SID / "consent.jsonl").read_text().splitlines()]
    after = events[max(i for i, e in enumerate(events) if e == "paused"):]
    assert after.index("unpaused") < after.index("resumed")            # paused, then resumed by hand, then recording
    assert (await client.post(f"/m/{SID}/api/pause", json={"paused": True})).status == 403   # no CSRF token
    await b.stop(s)
    assert (await client.post(f"/m/{SID}/api/pause", json={"paused": True}, headers=hdr)).status == 410


async def test_background_adapter_starts_with_the_bridge(aiohttp_client, monkeypatch):
    started = asyncio.Event()

    async def background(bridge):
        started.set()
        await asyncio.sleep(3600)
    monkeypatch.setattr(adapters, "background", background, raising=False)
    app = web.Application()
    ui.setup(app, Bridge())
    await aiohttp_client(app)
    await asyncio.wait_for(started.wait(), 2)


async def test_minutes_are_approved_once_every_attendee_approves(env):
    b, client, s, code = env
    await end_meeting(b, s)
    csrf = await join(client, code, "Ann Lee")
    minutes = (await (await client.post(f"/m/{SID}/api/approve", json={}, headers={"X-CSRF-Token": csrf})).json())["minutes"]
    assert minutes["approved"] is None and [x["name"] for x in minutes["approvals"]] == ["Ann Lee"]
    assert minutes["waiting"] == ["Bob Stone"]
    org = {"X-CSRF-Token": access.ORGANIZER_TOKEN, "X-LM-Name": "Bob Stone"}
    # Bob withdraws before approving: nothing to take back
    minutes = (await (await client.post(f"/live/{SID}/api/approve", json={"withdraw": True}, headers=org)).json())["minutes"]
    assert [x["name"] for x in minutes["approvals"]] == ["Ann Lee"]
    # an edit after Ann's approval: she has to approve again
    await asyncio.sleep(0.01)
    await edit(client, csrf, "s2", 1, text="Changed")
    snap = await (await client.get(f"/m/{SID}/api/snapshot")).json()
    assert snap["session"]["minutes"]["approvals"] == [] and snap["session"]["minutes"]["changed_since"]
    await client.post(f"/live/{SID}/api/approve", json={}, headers=org)
    minutes = (await (await client.post(f"/m/{SID}/api/approve", json={}, headers={"X-CSRF-Token": csrf})).json())["minutes"]
    assert minutes["approved"]["how"] == "everyone" and minutes["approved"]["approved_by"] == ["Bob Stone", "Ann Lee"]
    assert minutes["locked"] and not minutes["changed_since"]


async def test_only_attendees_approve_and_only_the_organizer_forces(env):
    _, client, _, code = env
    r = await client.post(f"/live/{SID}/api/approve", json={}, headers={"X-CSRF-Token": access.ORGANIZER_TOKEN})
    assert r.status == 403 and (await r.json())["state"] == "not_attendee"     # "Organizer" isn't an attendee
    csrf = await join(client, code, "Ann Lee")
    r = await client.post(f"/m/{SID}/api/approve", json={"force": True}, headers={"X-CSRF-Token": csrf})
    assert r.status == 403 and (await r.json())["state"] == "organizer_only"


async def test_organizer_closing_the_approval_is_recorded(env, monkeypatch, caplog):
    b, client, s, code = env
    await end_meeting(b, s)
    calls = []
    monkeypatch.setattr(adapters, "minutes_approved", lambda sid, record: calls.append(record))
    csrf = await join(client, code, "Ann Lee")
    await client.post(f"/m/{SID}/api/approve", json={}, headers={"X-CSRF-Token": csrf})
    r = await client.post(f"/live/{SID}/api/approve", json={"close": True, "reason": "Bob left early, agreed by email"},
                          headers={"X-CSRF-Token": access.ORGANIZER_TOKEN})
    approved = (await r.json())["minutes"]["approved"]
    assert approved["how"] == "organizer" and approved["by"] == "Organizer"
    assert approved["approved_by"] == ["Ann Lee"] and approved["missing"] == ["Bob Stone"]   # Bob is not recorded
    assert approved["reason"] == "Bob left early, agreed by email"
    await asyncio.sleep(0.3)
    assert len(calls) == 1 and calls[-1]["approved_by"] == ["Ann Lee"] and calls[-1]["closed"] == "organizer"
    assert calls[-1]["approval"]["missing"] == ["Bob Stone"]
    log = await (await client.get(f"/live/{SID}/api/editlog")).json()      # in the edit log (audit trail)
    assert log["changes"][0]["op"] == "close" and log["changes"][0]["fields"][0]["after"]["how"] == "organizer"
    assert any("approval closed by the organizer" in m for m in caplog.messages)   # and in the bridge's log
    md = await (await client.get(f"/m/{SID}/api/export.md")).text()
    assert "Closed by the organizer (Organizer)" in md and "approved by 1 of 2 (Ann Lee)" in md
    assert "Not approved by Bob Stone" in md
    # "force" is still accepted (older pages), and does the same
    r = await client.post(f"/live/{SID}/api/approve", json={"force": True}, headers={"X-CSRF-Token": access.ORGANIZER_TOKEN})
    assert r.status == 200 and (await r.json())["change"] is None                         # already closed
