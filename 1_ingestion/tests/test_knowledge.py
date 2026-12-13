"""The knowledge base inside the meeting app (ui/knowledge.py + 4_qa/service.py), driven through the real API:
approvals by every attendee, withdrawals, the organizer's override, deletion, and questions in the Ask panel.

Keyword-only (embed.NoEmbedder): no model download, so these run anywhere the UI tests run.
"""
import asyncio
import json

import pytest

import settings
from tests.test_ui import SID, approve_all, clean, end_meeting, env, join  # noqa: F401  (clean, env: fixtures)
from ui import access, adapters, knowledge

ORG_BOB = {"X-CSRF-Token": access.ORGANIZER_TOKEN, "X-LM-Name": "Bob Stone"}
TALK = [("Ann Lee", "Let's settle the launch date for Orbit today."),
        ("Bob Stone", "The offline sync bug is still open, so December 2 is too risky."),
        ("Ann Lee", "Then we move the launch to Tuesday, December 9. Agreed?"),
        ("Bob Stone", "Agreed. I'll tell the support team about the new launch date."),
        ("Ann Lee", "For pricing, the starter plan stays at 59 dollars a month.")]


@pytest.fixture
async def kb(env, monkeypatch):  # noqa: F811
    """The env meeting with a real-looking transcript and (non-sample) minutes, and the knowledge base on."""
    b, client, s, code = env
    t0 = s.t0_ms
    s.lines += [(t0 + 20_000 * n, t0 + 20_000 * n + 9000, who, text) for n, (who, text) in enumerate(TALK, 1)]
    monkeypatch.setattr(adapters, "summary_source", lambda m: {"items": [
        {"id": "s1", "text": "Launch moves to Tuesday, December 9", "type": "decision", "source_line_ids": [], "version": 1}],
        "sample": False, "label": None, "note": ""})
    monkeypatch.setattr(adapters, "actions_source", lambda m: {"items": [
        {"id": "a1", "text": "Tell the support team about the new launch date", "owner": "Bob Stone", "due": "",
         "status": "pending", "source_line_ids": [], "version": 1}], "sample": False, "label": None, "note": ""})
    monkeypatch.setattr(knowledge, "ENABLED", True)
    knowledge.stop()
    knowledge.service_module()     # puts 4_qa's folders on sys.path
    from embed import NoEmbedder
    await knowledge.start(embedder=NoEmbedder(384))
    await end_meeting(b, s)                 # minutes can be approved only after the meeting
    yield b, client, s, code
    knowledge.stop()


async def settle():
    """Hooks run in background threads: give them a moment."""
    for _ in range(50):
        await asyncio.sleep(0.05)
        if not [t for t in asyncio.all_tasks() if "call_hook" in repr(t.get_coro())]:
            return


async def ask(client, csrf, question):
    r = await client.post(f"/m/{SID}/api/ask", json={"question": question}, headers={"X-CSRF-Token": csrf})
    assert r.status == 200, await r.text()
    return await r.json()


async def test_nothing_is_answered_before_everyone_approves(kb):
    _, client, _, code = kb
    csrf = await join(client, code, "Ann Lee")
    await client.post(f"/m/{SID}/api/approve", json={}, headers={"X-CSRF-Token": csrf})    # Ann only: 1 of 2
    await settle()
    assert knowledge._kb.size() == 0
    out = await ask(client, csrf, "When is the Orbit launch?")
    assert out["sample"] is False and out["source_meetings"] == []


async def test_approved_minutes_are_answered_with_confidence_and_traceable_citations(kb):
    _, client, _, code = kb
    csrf = await join(client, code, "Ann Lee")
    await approve_all(client, csrf)                                   # Bob, then Ann: everyone approved
    await settle()
    assert knowledge._kb.size() == 1
    out = await ask(client, csrf, "What date did we move the launch to?")
    first = out["source_meetings"][0]
    assert out["sample"] is False and "[1]" in out["answer"] and first["id"] == SID and first["n"] == 1
    assert "December 9" in first["snippet"] and first["at"] and first["chunk_id"].startswith(SID + "#")
    snap = await (await client.get(f"/m/{SID}/api/snapshot")).json()
    assert set(first["line_ids"]) <= {l["id"] for l in snap["lines"]} and first["line_ids"]    # traceable to lines
    assert out["confidence"]["label"] in {"high", "medium", "low"} and 0 <= out["confidence"]["score"] <= 1
    assert out["confidence"]["explanation"] and "launch" in first["why"]
    assert adapters.ask_info()["sample"] is False


async def test_withdrawing_one_approval_takes_the_meeting_out(kb):
    _, client, _, code = kb
    csrf = await join(client, code, "Ann Lee")
    await approve_all(client, csrf)
    await settle()
    await client.post(f"/live/{SID}/api/approve", json={"withdraw": True}, headers=ORG_BOB)   # Bob withdraws
    await settle()
    assert knowledge._kb.size() == 0
    assert (await ask(client, csrf, "What date did we move the launch to?"))["source_meetings"] == []


async def test_simultaneous_last_approvals_keep_both_and_index_once(kb):
    """Ann and Bob press Approve at the same moment: neither sign-off overwrites the other, and the knowledge
    base ends with exactly the approval in effect."""
    _, client, _, code = kb
    csrf = await join(client, code, "Ann Lee")
    await asyncio.gather(client.post(f"/m/{SID}/api/approve", json={}, headers={"X-CSRF-Token": csrf}),
                         client.post(f"/live/{SID}/api/approve", json={}, headers=ORG_BOB))
    await settle()
    snap = await (await client.get(f"/m/{SID}/api/snapshot")).json()
    minutes = snap["session"]["minutes"]
    assert minutes["approved"]["how"] == "everyone"
    assert sorted(minutes["approved"]["approved_by"]) == ["Ann Lee", "Bob Stone"]
    import ui
    assert knowledge._kb.indexed == {SID: ui.approved_minutes(SID)["approved_ms"]}


async def test_an_edit_after_approval_needs_everyone_again_and_the_new_wording_replaces_the_old(kb):
    """Closed minutes are locked: Bob withdraws (the approval reopens, the meeting leaves the knowledge base), Ann
    edits, both approve again, and the new wording replaces the old."""
    _, client, _, code = kb
    csrf = await join(client, code, "Ann Lee")
    await approve_all(client, csrf)
    await settle()
    first = dict(knowledge._kb.indexed)
    await client.post(f"/live/{SID}/api/approve", json={"withdraw": True}, headers=ORG_BOB)
    await settle()
    assert knowledge._kb.size() == 0
    await asyncio.sleep(0.01)
    r = await client.post(f"/m/{SID}/api/edit", json={"item": "a1", "base_version": 1,
                          "changes": {"text": "Tell support and sales about the new launch date"}}, headers={"X-CSRF-Token": csrf})
    assert r.status == 200
    await approve_all(client, csrf)                                    # both approve the edited minutes
    await settle()
    assert knowledge._kb.indexed[SID] > first[SID]
    assert any("sales" in i["text"] for i in knowledge._kb.items[SID])


async def test_organizer_close_is_indexed_and_marked(kb):
    """Force approve closes with whoever approved (Ann): indexed, recorded as closed by the organizer."""
    _, client, _, code = kb
    csrf = await join(client, code, "Ann Lee")
    await client.post(f"/m/{SID}/api/approve", json={}, headers={"X-CSRF-Token": csrf})
    r = await client.post(f"/live/{SID}/api/approve", json={"close": True, "reason": "Bob agreed by email"},
                          headers={"X-CSRF-Token": access.ORGANIZER_TOKEN})
    assert r.status == 200
    await settle()
    assert knowledge._kb.size() == 1
    assert knowledge._kb.store.meetings()[0].source["approval"] == "organizer"


async def test_closing_with_nobodys_approval_stores_nothing(kb):
    _, client, _, code = kb
    r = await client.post(f"/live/{SID}/api/approve", json={"close": True}, headers={"X-CSRF-Token": access.ORGANIZER_TOKEN})
    assert r.status == 200
    await settle()
    assert knowledge._kb.size() == 0


async def test_a_meeting_deleted_after_someone_says_no_is_forgotten(kb):
    b, client, s, code = kb
    csrf = await join(client, code, "Ann Lee")
    await approve_all(client, csrf)
    await settle()
    s.wipe()                       # what bridge.decline() does when someone says no ...
    import ui
    ui.meeting_deleted(s)          # ... and then tells the UI
    await settle()
    assert knowledge._kb.size() == 0


async def test_hooks_that_fire_while_starting_are_not_lost(env, monkeypatch):  # noqa: F811
    _, client, s, code = env
    monkeypatch.setattr(knowledge, "ENABLED", True)
    knowledge.stop()
    assert knowledge.sync("bot_x") == "pending" and "bot_x" in knowledge._pending
    knowledge.service_module()
    from embed import NoEmbedder
    await knowledge.start(embedder=NoEmbedder(384))
    assert knowledge._pending == set() and knowledge.ready()
    knowledge.stop()


def test_disabled_knowledge_base_keeps_the_sample_answers(monkeypatch):
    monkeypatch.setattr(knowledge, "ENABLED", False)
    knowledge.stop()
    assert knowledge.sync("bot_x") == "off"
    assert adapters.ask_source("What did we decide about the launch date?")["sample"] is True
    assert settings  # (keeps the import: settings is patched by the shared fixtures)
    json.dumps(adapters.ask_info())


class FakeLLM:
    name, model = "fake", "fake-1"

    def generate_json(self, system, user, schema, max_tokens):
        assert "Sources:" in user and "[1]" in user        # the top moments, numbered
        return {"answer": "The launch moved to Tuesday, December 9 [1].", "sources": [1], "answerable": True}


async def test_the_answer_llm_answers_in_the_ask_panel_with_its_sources(env, monkeypatch):  # noqa: F811
    """The whole flow through the real API: approve -> indexed -> question -> top moments -> LLM -> answer + citations."""
    b, client, s, code = env
    t0 = s.t0_ms
    s.lines += [(t0 + 20_000 * n, t0 + 20_000 * n + 9000, who, text) for n, (who, text) in enumerate(TALK, 1)]
    for name in ("summary_source", "actions_source"):
        monkeypatch.setattr(adapters, name, lambda m: {"items": [], "sample": False, "label": None, "note": ""})
    monkeypatch.setattr(knowledge, "ENABLED", True)
    knowledge.stop()
    knowledge.service_module()
    from embed import NoEmbedder
    from llm_answer import LLMAnswerer
    await knowledge.start(embedder=NoEmbedder(384), answerer=LLMAnswerer(FakeLLM()))
    await end_meeting(b, s)
    try:
        csrf = await join(client, code, "Ann Lee")
        await approve_all(client, csrf)
        await settle()
        out = await ask(client, csrf, "What date did we move the launch to?")
        assert out["answer"] == "The launch moved to Tuesday, December 9 [1]." and out["answered_by"] == "fake:fake-1"
        assert out["answerable"] is True and [x["n"] for x in out["source_meetings"]] == [1] and out["confidence"]
    finally:
        knowledge.stop()


def test_the_store_is_postgres_when_configured_and_memory_when_unreachable():
    import os
    knowledge.service_module()
    from store import MemoryStore, PgStore
    assert isinstance(knowledge.open_store("", 384), MemoryStore)
    assert isinstance(knowledge.open_store("postgresql://nobody@127.0.0.1:1/none?connect_timeout=2", 384), MemoryStore)
    url = os.environ.get("LIVEMINUTES_TEST_DB_URL")
    if url:                       # a throwaway Postgres with pgvector (tables are dropped)
        PgStore.drop(url)
        try:
            assert isinstance(knowledge.open_store(url, 384), PgStore)
        finally:
            PgStore.drop(url)


async def test_the_demo_meetings_load_and_answer_without_any_approval(env, monkeypatch):  # noqa: F811
    _, client, _, code = env
    monkeypatch.setattr(knowledge, "ENABLED", True)
    monkeypatch.setattr(knowledge, "DEMO", True)
    knowledge.stop()
    knowledge.service_module()
    from embed import NoEmbedder
    await knowledge.start(embedder=NoEmbedder(384))
    try:
        assert len(knowledge._kb.demo_ids) == 20 and knowledge._kb.size() == 0
        assert "20 demo meetings" in adapters.ask_info()["note"]
        question = "What did we decide about receipts at the kiosk?"
        r = await client.post(f"/live/{SID}/api/ask", json={"question": question},      # the organizer: every meeting
                              headers={"X-CSRF-Token": access.ORGANIZER_TOKEN, "X-LM-Name": "Bob Stone"})
        out = await r.json()
        assert out["source_meetings"] and out["source_meetings"][0]["space"] == "Demo: synthetic"
        csrf = await join(client, code, "Ann Lee")                    # a participant: only their own meeting
        out = await ask(client, csrf, question)                       # (THREAT_MODEL.md section 4)
        assert not [s for s in out["source_meetings"] if s.get("space") == "Demo: synthetic"]
    finally:
        knowledge.stop()
