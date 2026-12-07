"""The End button, the per-meeting Gemini key (free / paid), and the cloud login proxy's organizer header.

Run (from 1_ingestion/):  python -m pytest tests/test_cloud_features.py
"""
import json

import pytest
from aiohttp import web

import live_view
import notes
import settings
import ui
from tests.test_notes import FakeLLM
from tests.test_share import SID, Bridge, two_people_agree


@pytest.fixture
async def app(aiohttp_client):
    b = Bridge()
    application = web.Application()
    live_view.add_routes(application, b)
    ui.setup(application, b)
    return b, await aiohttp_client(application)


# ================= End =================

async def test_end_makes_the_bot_leave(app):
    b, client = app
    s = await two_people_agree(b)
    r = await client.post(f"/live/{SID}/api/end", json={})
    assert r.status == 200 and (await r.json())["ended"]
    assert b.calls[-1] == "leave"
    s.close()


async def test_end_refuses_a_meeting_that_is_not_running(app):
    b, client = app
    r = await client.post("/live/bot_nothing_here/api/end", json={})
    assert r.status in (404, 410)
    assert "leave" not in b.calls


async def test_end_is_organizer_only_through_a_tunnel(app):
    b, client = app
    s = await two_people_agree(b)
    r = await client.post(f"/live/{SID}/api/end", json={},
                          headers={"Cf-Connecting-Ip": "203.0.113.9", "Host": "abc.trycloudflare.com"})
    assert r.status == 404 and "leave" not in b.calls
    s.close()


# ================= the cloud login proxy =================

async def test_signed_in_organizer_header_opens_organizer_routes(app, monkeypatch):
    b, client = app
    s = await two_people_agree(b)
    proxied = {"X-Forwarded-For": "203.0.113.9", "Host": "1-2-3-4.sslip.io"}
    monkeypatch.setattr(settings, "ORGANIZER_PROXY_SECRET", "s3cret-value")
    assert (await client.get("/live/api/ui-config", headers=proxied)).status == 404              # no header
    bad = dict(proxied, **{"X-LM-Organizer-Secret": "wrong"})
    assert (await client.get("/live/api/ui-config", headers=bad)).status == 404                  # wrong secret
    good = dict(proxied, **{"X-LM-Organizer-Secret": "s3cret-value"})
    r = await client.get("/live/api/ui-config", headers=good)
    assert r.status == 200 and "gemini_keys" in await r.json()
    monkeypatch.setattr(settings, "ORGANIZER_PROXY_SECRET", "")                                  # a laptop: never
    assert (await client.get("/live/api/ui-config", headers=good)).status == 404
    s.close()


# ================= Gemini key per meeting =================

def test_each_meeting_uses_the_key_picked_when_the_bot_was_sent(monkeypatch):
    monkeypatch.setattr(settings, "GEMINI_KEYS", {"free": "free-key", "paid": "paid-key"})
    monkeypatch.setattr(settings, "GEMINI_KEY_DEFAULT", "free")
    made = []

    def fake_make_provider(cfg):
        made.append(cfg.get("api_key"))
        p = FakeLLM()
        p.key = cfg.get("api_key")
        return p
    import llm.providers
    monkeypatch.setattr(llm.providers, "make_provider", fake_make_provider)
    ln = notes.LiveNotes(engine="llm")
    ln.cfg["provider"] = "gemini"
    ln.providers.clear()          # made at start with this machine's .env provider; the test wants Gemini
    b = Bridge()
    paid, plain = b.session("bot_paid"), b.session("bot_plain")
    (paid.dir / "meta.json").write_text(json.dumps({"gemini_key": "paid"}))
    assert ln.state(paid).provider.key == "paid-key"
    assert ln.state(plain).provider.key == "free-key"          # nothing picked: the default
    ln.set_engine("baseline")
    ln.set_engine("llm")
    assert paid.notes.provider.key == "paid-key"               # kept across an engine switch
    for s in (paid, plain):
        s.events.close()
        s.piece_log.close()


def test_a_key_that_is_not_set_up_falls_back_to_the_default(monkeypatch):
    monkeypatch.setattr(settings, "GEMINI_KEYS", {"free": "free-key", "paid": ""})
    monkeypatch.setattr(settings, "GEMINI_KEY_DEFAULT", "paid")
    ln = notes.LiveNotes(provider=FakeLLM(), engine="llm")
    assert ln.gemini_keys() == ["free"] and ln.default_key() == "free"
    b = Bridge()
    s = b.session("bot_unset")
    (s.dir / "meta.json").write_text(json.dumps({"gemini_key": "paid"}))
    assert ln.key_of(s) == "free"
    s.events.close()
    s.piece_log.close()


# ================= how often the notes update (Send bot: 30 s default, 120 s recommended) =================

def test_each_meeting_updates_at_the_interval_picked_when_the_bot_was_sent():
    ln = notes.LiveNotes(provider=FakeLLM(), engine="llm")
    b = Bridge()
    slow, plain, odd = b.session("bot_slow"), b.session("bot_default"), b.session("bot_odd")
    (slow.dir / "meta.json").write_text(json.dumps({"notes_interval_s": 120}))
    (odd.dir / "meta.json").write_text(json.dumps({"notes_interval_s": 45}))      # not a choice: the default
    assert [ln.state(x).interval_s for x in (slow, plain, odd)] == [120, 30, 30]
    for x in (slow, plain, odd):
        x.events.close()
        x.piece_log.close()


async def test_first_update_is_one_picked_interval_after_the_first_audio():
    ln = notes.LiveNotes(provider=FakeLLM(), engine="llm")
    b = Bridge()
    s = b.session("bot_slow2")
    (s.dir / "meta.json").write_text(json.dumps({"notes_interval_s": 120}))
    s.t0_ms = notes.now_ms()
    await ln.maybe_update(s)
    assert s.notes.next_due_ms == s.t0_ms + 120_000
    s.events.close()
    s.piece_log.close()


async def test_send_offers_the_intervals_and_refuses_others(app, monkeypatch):
    _, client = app
    c = await (await client.get("/live/api/ui-config")).json()
    assert c["notes_intervals"] == [30, 120] and c["notes_interval_default"] == 30
    assert c["notes_interval_recommended"] == 120
    monkeypatch.setattr(settings, "ATTENDEE_API_KEY", "test-key")
    r = await client.post("/live/api/send", json={"link": "https://meet.google.com/abc-defg-hij", "notes_interval_s": 45})
    assert r.status == 400 and "30 or 120" in (await r.json())["error"]


# ================= account (who is signed in) =================

async def test_account_is_shown_only_with_the_proxy_secret(app, monkeypatch):
    b, client = app
    monkeypatch.setattr(settings, "ORGANIZER_PROXY_SECRET", "s3cret-value")
    signed_in = {"X-Forwarded-For": "203.0.113.9", "Host": "liveminutes.example",
                 "X-LM-Organizer-Secret": "s3cret-value", "X-Auth-Request-Email": "pat@example.com"}
    acc = (await (await client.get("/live/api/ui-config", headers=signed_in)).json())["account"]
    assert acc == {"email": "pat@example.com", "sign_out": "/oauth2/sign_out?rd=%2Fsigned-out"}
    local = await (await client.get("/live/api/ui-config", headers={"X-Auth-Request-Email": "pat@example.com"})).json()
    assert local["account"] is None          # a laptop: the email header alone means nothing


# ================= which model writes the notes (the chip on the meeting page) =================

def test_a_finished_meeting_shows_the_model_that_wrote_it_not_the_current_one(tmp_path):
    from types import SimpleNamespace
    from ui import live_notes
    (tmp_path / "notes.json").write_text(json.dumps({"model": "gemini:gemini-3.5-flash-lite", "engine": "llm",
                                                     "summary": "We shipped.", "history": []}))
    finished = SimpleNamespace(demo=False, s=None, folder=tmp_path, live=False)
    job = SimpleNamespace(enabled=True, engine="baseline", model="baseline:TextRank + rules", reason="")
    out = live_notes.status(finished, job, organizer=False)
    assert out["model"] == "gemini-3.5-flash-lite" and out["engine"] == "llm"   # not the baseline running now


async def test_a_switch_to_the_baseline_logs_who_and_why_for_the_email_alert(app, caplog):
    b, client = app
    b.notes = notes.LiveNotes(provider=FakeLLM(), engine="llm")
    try:
        r = await client.post("/live/api/notes-engine",
                              json={"engine": "baseline", "reason": "drift alarm (test-split replay): CUSUM 5.9 > 5"})
        assert r.status == 200 and (await r.json())["engine"] == "baseline"
        line = [m for m in caplog.messages if m.startswith("live notes engine: baseline")][-1]
        # deploy/terraform/monitoring.tf emails on this line: it must say "reason:" (and so who switched and why)
        assert "switched by this server" in line and "reason: drift alarm (test-split replay): CUSUM 5.9 > 5" in line
    finally:
        b.notes.set_engine("llm")
        (settings.SESSIONS_DIR / ".notes_engine").unlink(missing_ok=True)
