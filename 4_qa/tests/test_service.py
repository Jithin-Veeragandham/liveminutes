"""The knowledge base as the meeting app drives it (4_qa/service.py): approval-driven updates, citations, confidence.

No model: FakeEmbedder (conftest) or NoEmbedder (keywords only). The approval record is the one the UI passes
(docs/INTEGRATION.md section 4); `truth` plays ui.approved_minutes, the approval in effect now.
"""
import threading
import time
from datetime import datetime

import pytest

from conftest import FakeEmbedder
from embed import NoEmbedder
from service import KnowledgeBase, meeting_from_record
from store import MemoryStore

T0 = 1795043210257   # 2026-11-17, ms


def record(mid, approved_ms, lines, title="Orbit launch sync", summary=(), actions=(), **extra):
    return {"meeting_id": mid, "title": title, "platform": "meet", "demo": False, "sample": False,
            "started_ms": T0, "ended_ms": T0 + 600_000, "attendees": sorted({w for w, _ in lines}),
            "approved_by": "Maya Chen", "approved_ms": approved_ms,
            "approval": {"mode": "everyone", "signed": ["Maya Chen"]}, "minutes_version": 2,
            "summary": list(summary), "actions": list(actions),
            "transcript": [{"id": f"t{mid}{n:03d}", "speaker": who, "start": 20.0 * n, "end": 20.0 * n + 15,
                            "text": text} for n, (who, text) in enumerate(lines)], **extra}


LAUNCH = [("Maya Chen", "Okay, let's start with the launch date for Orbit."),
          ("Daniel Okafor", "The offline sync bug is still open, so December 2 is risky."),
          ("Maya Chen", "Then we move the launch to Tuesday, December 9. Everyone agreed?"),
          ("Priya Raman", "Agreed. I'll move the email campaign to December 9 as well."),
          ("Leo Martins", "I will ask legal about the store listing before Friday.")]
PRICING = [("Sam Rivera", "For pricing, the starter plan goes from 49 to 59 dollars a month."),
           ("Jordan Lee", "Fine with 59 for starter, and the team plan stays at 129."),
           ("Sam Rivera", "Good, so starter is 59 dollars from January.")]


class Truth:
    """ui.approved_minutes stand-in: what the edit log says is approved right now."""
    def __init__(self):
        self.now, self.lock = {}, threading.Lock()

    def set(self, rec):
        with self.lock:
            self.now[rec["meeting_id"]] = rec

    def clear(self, mid):
        with self.lock:
            self.now.pop(mid, None)

    def __call__(self, mid):
        with self.lock:
            return self.now.get(mid)


@pytest.fixture
def kb():
    truth = Truth()
    return truth, KnowledgeBase(truth, FakeEmbedder())


def test_only_approved_minutes_are_indexed(kb):
    truth, k = kb
    assert k.sync("bot_a") == "absent"                       # a hook for a meeting that isn't approved
    truth.set(record("bot_a", T0 + 1, LAUNCH))
    assert k.sync("bot_a") == "indexed" and k.size() == 1
    assert k.sync("bot_a") == "unchanged"                    # the same approval again: nothing to do
    truth.clear("bot_a")                                     # withdrawn / undone / deleted
    assert k.sync("bot_a") == "removed" and k.size() == 0


def test_demo_and_sample_records_are_never_indexed(kb):
    truth, k = kb
    truth.set(record("demo_x", T0 + 1, LAUNCH, demo=True))
    truth.set(record("bot_s", T0 + 1, LAUNCH, sample=True))
    assert k.sync("demo_x") == "absent" and k.sync("bot_s") == "absent" and k.size() == 0


def test_hooks_out_of_order_end_in_the_edit_logs_state(kb):
    """approve -> withdraw fire two hooks; if the approve one runs last it must still not index the meeting."""
    truth, k = kb
    truth.set(record("bot_a", T0 + 1, LAUNCH))
    truth.clear("bot_a")                 # both changes happened before either hook ran
    assert k.sync("bot_a") == "absent"   # the late "approved" hook reads the truth: not approved
    assert k.size() == 0


def test_a_newer_approval_replaces_the_old_version(kb):
    truth, k = kb
    truth.set(record("bot_a", T0 + 1, LAUNCH))
    k.sync("bot_a")
    changed = LAUNCH[:2] + [("Maya Chen", "Then we move the launch to Tuesday, December 16 instead.")]
    truth.set(record("bot_a", T0 + 2, changed))                  # edited, then everyone approved again
    assert k.sync("bot_a") == "indexed"
    text = " ".join(c.text for c in k.store.chunks(["bot_a"]))
    assert "December 16" in text and "December 9" not in text and k.indexed["bot_a"] == T0 + 2


def test_concurrent_hooks_never_leave_a_stale_or_withdrawn_meeting(kb):
    """Many approve / withdraw flips with hooks racing in threads: the index ends equal to the final truth."""
    truth, k = kb
    versions = [record("bot_a", T0 + n, LAUNCH if n % 2 else PRICING) for n in range(1, 9)]
    threads = []
    for n, rec in enumerate(versions):
        truth.set(rec) if n % 3 else truth.clear("bot_a")
        threads.append(threading.Thread(target=k.sync, args=("bot_a",)))
        threads[-1].start()
    for t in threads:
        t.join()
    k.sync("bot_a")                         # the hook of the last change (always fires after it)
    final = truth("bot_a")
    assert (k.indexed.get("bot_a") == final["approved_ms"]) if final else ("bot_a" not in k.indexed)


def test_one_meetings_approval_never_touches_another_meeting(kb):
    truth, k = kb
    truth.set(record("bot_a", T0 + 1, LAUNCH))
    truth.set(record("bot_b", T0 + 1, PRICING, title="Pricing sync"))
    k.sync("bot_a"), k.sync("bot_b")
    truth.clear("bot_a")
    k.sync("bot_a")
    assert set(k.indexed) == {"bot_b"} and k.store.chunks(["bot_b"])


def test_withdrawn_while_embedding_keeps_nothing():
    truth = Truth()

    class SlowEmbedder(FakeEmbedder):
        def passages(self, texts):
            truth.clear("bot_a")            # the approval is withdrawn while the meeting is being embedded
            return super().passages(texts)

    k = KnowledgeBase(truth, SlowEmbedder())
    truth.set(record("bot_a", T0 + 1, LAUNCH))
    assert k.sync("bot_a") == "absent" and k.size() == 0


def test_answers_cite_the_exact_transcript_lines_and_carry_confidence(kb):
    truth, k = kb
    truth.set(record("bot_a", T0 + 1, LAUNCH))
    truth.set(record("bot_b", T0 + 1, PRICING, title="Pricing sync"))
    k.sync("bot_a"), k.sync("bot_b")
    out = k.ask("What price did we set for the starter plan?")
    first = out["citations"][0]
    assert first["meeting_id"] == "bot_b" and first["n"] == 1 and "[1]" in out["answer"]
    assert set(first["line_ids"]) <= {t["id"] for t in truth("bot_b")["transcript"]} and first["line_ids"]
    assert "59" in first["quote"] and first["date"] == datetime.fromtimestamp(T0 / 1000).strftime("%Y-%m-%d") and first["chunk_id"].startswith("bot_b#")
    assert "starter" in first["why"]
    c = out["confidence"]
    assert 0 <= c["score"] <= 1 and c["label"] in {"high", "medium", "low"} and c["explanation"]


def test_an_approved_item_leads_the_answer(kb):
    truth, k = kb
    rec = record("bot_a", T0 + 1, LAUNCH, actions=[
        {"id": "a1", "text": "Ask legal about the store listing", "owner": "Leo Martins", "due": "2026-11-21",
         "status": "pending", "source_line_ids": ["tbot_a004"], "version": 1}])
    truth.set(rec)
    k.sync("bot_a")
    out = k.ask("Who is asking legal about the store listing?")
    assert out["answer"].startswith("Ask legal about the store listing. Owner: Leo Martins. Due 2026-11-21.")
    assert out["citations"][0]["approved_item"]["id"] == "a1"


def test_a_meeting_deleted_without_a_hook_is_never_cited(kb):
    truth, k = kb
    truth.set(record("bot_a", T0 + 1, LAUNCH))
    k.sync("bot_a")
    truth.clear("bot_a")                    # deleted; its hook hasn't run yet
    out = k.ask("When is the Orbit launch?")
    assert out["citations"] == [] and out["confidence"] is None


def test_keyword_only_mode_without_an_embedding_model():
    truth = Truth()
    k = KnowledgeBase(truth, NoEmbedder(384))
    truth.set(record("bot_b", T0 + 1, PRICING, title="Pricing sync"))
    truth.set(record("bot_a", T0 + 1, LAUNCH))
    k.sync("bot_a"), k.sync("bot_b")
    out = k.ask("What did we decide for the starter plan price?")
    assert out["citations"][0]["meeting_id"] == "bot_b" and out["confidence"]["mode"] == "keywords"


def test_record_to_meeting_keeps_line_ids_and_times():
    m = meeting_from_record(record("bot_a", T0 + 1, LAUNCH))
    assert [u.uid for u in m.utterances][:2] == ["tbot_a000", "tbot_a001"] and m.utterances[1].start == 20.0
    assert m.title == "Orbit launch sync" and m.started_at.tzinfo is not None and "Leo Martins" in m.attendees


def test_sync_is_fast_enough_for_a_background_hook(kb):
    truth, k = kb
    truth.set(record("bot_a", T0 + 1, LAUNCH * 40))      # ~200 lines
    t0 = time.perf_counter()
    k.sync("bot_a")
    assert time.perf_counter() - t0 < 5


# ---------------- restarts with a persistent store (the cloud: Postgres) ----------------
def restart_cases(store_factory):
    """Run the restart scenarios on a store that outlives the KnowledgeBase (a new KnowledgeBase = a bridge restart)."""
    truth = Truth()
    truth.set(record("bot_a", T0 + 1, LAUNCH))
    truth.set(record("bot_b", T0 + 1, PRICING, title="Pricing sync"))
    store = store_factory()
    first = KnowledgeBase(truth, FakeEmbedder(), store=store)
    assert first.rebuild([truth("bot_a"), truth("bot_b")]) == 2

    # restart, nothing changed: nothing embedded again, answers still come with approved items and titles
    again = KnowledgeBase(truth, FakeEmbedder(), store=store_factory(store))
    assert again.indexed == {"bot_a": T0 + 1, "bot_b": T0 + 1}
    assert again.rebuild([truth("bot_a"), truth("bot_b")]) == 0
    assert again.ask("What price did we set for the starter plan?")["citations"][0]["title"] == "Pricing sync"

    # while the bridge was down: bot_a withdrawn, bot_b edited and approved again -> removed / re-embedded
    truth.clear("bot_a")
    truth.set(record("bot_b", T0 + 2, PRICING[:2], title="Pricing sync"))
    third = KnowledgeBase(truth, FakeEmbedder(), store=store_factory(store))
    assert third.rebuild([truth("bot_b")]) == 1
    assert {m.meeting_id for m in third.store.meetings()} == {"bot_b"} and third.indexed == {"bot_b": T0 + 2}

    # a different embedding model (or a keyword-only image before): embedded again with the new one
    class OtherModel(FakeEmbedder):
        version = "other"
    fourth = KnowledgeBase(truth, OtherModel(), store=store_factory(store))
    assert fourth.indexed == {} and fourth.rebuild([truth("bot_b")]) == 1


def test_a_restart_keeps_what_is_stored_and_fixes_what_changed_meanwhile():
    restart_cases(lambda existing=None: existing or MemoryStore())


@pytest.mark.pg
def test_a_restart_with_postgres(pg_url):
    from store import PgStore
    PgStore.drop(pg_url)
    try:
        restart_cases(lambda existing=None: PgStore(pg_url, FakeEmbedder.dim))
    finally:
        PgStore.drop(pg_url)


@pytest.mark.pg
def test_keyword_only_vectors_are_accepted_by_postgres(pg_url):
    from store import PgStore
    PgStore.drop(pg_url)
    try:
        truth = Truth()
        truth.set(record("bot_b", T0 + 1, PRICING, title="Pricing sync"))
        k = KnowledgeBase(truth, NoEmbedder(384), store=PgStore(pg_url, 384))
        assert k.sync("bot_b") == "indexed"
        assert k.ask("How much is the starter plan?")["citations"][0]["meeting_id"] == "bot_b"
    finally:
        PgStore.drop(pg_url)


# ---------------- the demo set (demo/synthetic_demo.json) ----------------
def demo(n=2, version=1):
    return {"space": "Demo: synthetic", "version": version, "meetings": [
        {**record(f"seed-{i}", 0, PRICING if i == 0 else LAUNCH, title=f"Demo {i}"), "space": "Demo: synthetic",
         "days_ago": 1 + i} for i in range(n)]}


def test_demo_meetings_are_searchable_labelled_and_survive_approval_cleanup():
    truth = Truth()                                    # no approvals at all
    store = MemoryStore()
    k = KnowledgeBase(truth, FakeEmbedder(), store=store)
    assert k.seed(demo()) == 2 and k.size() == 0       # not counted as approved meetings
    out = k.ask("What price did we set for the starter plan?")
    assert out["citations"][0]["meeting_id"] == "seed-0" and out["citations"][0]["space"] == "Demo: synthetic"
    assert out["citations"][0]["demo"] is True                       # the app shows no "Open meeting" for it
    assert k.rebuild([]) == 0 and len(store.meetings()) == 2          # cleanup leaves the demo set alone
    again = KnowledgeBase(truth, FakeEmbedder(), store=store)        # restart: loaded, not embedded again
    assert again.demo_ids == {"seed-0", "seed-1"} and again.seed(demo()) == 0
    assert again.seed(demo(version=2)) == 2                          # a new demo set: embedded again
    assert again.seed(None) == 0 and store.meetings() == []          # demo turned off: removed


def test_demo_set_file_matches_the_qa_test_questions():
    import json
    import os
    from conftest import REPO
    d = json.load(open(os.path.join(REPO, "4_qa", "demo", "synthetic_demo.json")))
    qs = [json.loads(line) for line in open(os.path.join(REPO, "5_data", "qa", "synthetic", "test.jsonl"))]
    assert len(d["meetings"]) == 20 and {"seed-" + q["meeting_id"] for q in qs} <= {m["meeting_id"] for m in d["meetings"]}
    assert all(m["transcript"] and m["days_ago"] >= 1 for m in d["meetings"])


def test_the_quote_is_the_line_that_supports_the_llms_answer():
    from compose_answer import best_line
    chunk = ("[00:10] Ben: Okay, names. I've got three. Kiko, Pepper, and Olli.\n"
             "[00:14] Priya: Pepper's cute but you'd say pepper while cooking.")
    q = "Why was Pepper turned down as a wake word?"
    assert "names" in best_line(q, chunk)[2]                         # the question alone: a tie, the longer line
    assert "cooking" in best_line(q, chunk, "Because people say pepper while cooking [1].")[2]
