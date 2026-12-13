"""Where the meeting page's summary, action items and answers come from: the only place teammates
need to change to plug in their real code. Shapes: docs/UI_CONTRACT.md. How: docs/INTEGRATION.md.
Check your code against the contract:  .venv/bin/python -m pytest 1_ingestion/tests/test_contract.py

  summary_source(meeting)          -> {"items": [summary item], "sample": bool, "label": str|None, "note": str}
  actions_source(meeting)          -> {"items": [action item],  "sample": bool, "label": str|None, "note": str}
      SYNC and FAST (well under 50 ms): called every time a meeting page is built, which is on page load and
      on every live update for every viewer (several times a second in a busy meeting). Never call an LLM
      here: run it in background() and return your cached result.
  ask_source(question, meeting, scope=None) -> {"question", "answer", "source_meetings": [...], "sample": bool}
      Called once per question. Sync (runs in a thread) or async; may be slow (an LLM call is fine).
      scope: the meeting ids to answer from ({this meeting} for a participant), None = every meeting.
  ask_info()                       -> {"sample": bool, "note": str, "suggestions": [str]}: the Ask panel's label
  minutes_approved(meeting_id, record) / minutes_unapproved(meeting_id)
      Hooks for the knowledge base: index ONLY approved minutes. Called in the background (sync ones in a
      thread), after "Approve minutes", after undoing an approval, and when a meeting is deleted.
  background(bridge)               optional: async, started once with the bridge (e.g. a summarizer loop)

Summary and action items come from the LLM's live notes (Jithin's notes.py + 2_summarization/llm/summarizer.py,
turned into items by ui/live_notes.py) when the bridge has an LLM key. Without one (the summarizer off), they are sample data (ui/fixtures/), labelled "Sample data" in the page. Demo meetings get
them from their script (labelled Demo), except while the notes run on the baseline engine (the rollback): then
a Demo shows the baseline's notes, like a real meeting would (_baseline_demo). Ask answers from the knowledge base of
approved minutes (ui/knowledge.py, code in 4_qa/), with sample answers while it starts. `meeting` is a ui.meeting.Meeting: .sid, .lines(),
.rows(), .people(), .consented(), .live, .demo, .line_id_for(start_ms).

Edits are NOT the adapters' job: people's edits live in the edit log (ui/editlog.py) and are applied on
top of whatever these return. Keep item ids stable between calls (an item that changes keeps its id,
and its "version" goes up), so edits and source links stay attached to it.
"""

import json
from functools import lru_cache
from pathlib import Path

from ui import demo, knowledge, live_notes

FIXTURES = Path(__file__).parent / "fixtures"
SAMPLE_NOTE = ("Sample data: the live summarizer isn't connected yet, so these items are examples, "
               "not from this meeting. You can still edit them to try the editing features.")
SAMPLE_ASK_NOTE = "Preview with sample data: answers come from invented past meetings until the knowledge base is connected."


@lru_cache(maxsize=None)
def fixture(name):
    return json.loads((FIXTURES / name).read_text())


def _resolve(meeting, keys, items):
    """Demo items point at script line keys; turn those into this meeting's transcript line ids."""
    out = []
    for item in items:
        ids = []
        for key in item.get("source", []):
            line_id = meeting.line_id_for(keys[key]) if key in keys else None
            if line_id and line_id not in ids:
                ids.append(line_id)
        out.append({k: v for k, v in item.items() if k != "source"} | {"source_line_ids": ids})
    return out


BRIDGE = None   # the running bridge, set by background(); its .notes is the LLM job (notes.LiveNotes)


def notes_job():
    return getattr(BRIDGE, "notes", None)


def _summarizer_on():
    """The notes job is running (Gemini or the baseline): a meeting without notes (still waiting for the first
    update, declined, or finished with nothing transcribed) shows empty lists, never the sample data."""
    job = notes_job()
    return bool(job and job.enabled)


def _baseline_demo(meeting):
    """A Demo meeting while the notes run on the baseline engine (the rollback, notes_baseline.py) that has its
    notes, or will (still live): it shows them instead of the script, so a Demo shows what the rollback does
    (owners unclear, the rules' lines as sources). Back on the LLM, Demo meetings show their script again."""
    job = notes_job()
    if not (meeting.demo and job is not None and job.enabled and job.engine == "baseline"):
        return False
    return meeting.live or live_notes.source_of(meeting) is not None


BASELINE_DEMO_NOTE = ("Demo meeting, notes from the baseline engine (the rollback: TextRank + rules). Every action "
                      "item's owner is unclear: assign it at review.")


def summary_source(meeting):
    """Summary items: {"id", "text", "source_line_ids", "version", "type": "point" | "decision"}."""
    if _baseline_demo(meeting):
        book = live_notes.current(meeting)
        return {"items": live_notes.Book.public(book.summary) if book else [], "sample": True, "label": "Demo",
                "note": BASELINE_DEMO_NOTE}
    if meeting.demo:
        d = demo.state(meeting.sid)
        return {"items": _resolve(meeting, d.get("keys", {}), d.get("summary", [])), "sample": True, "label": "Demo",
                "note": "Demo meeting: the summary is part of the script and updates as the meeting goes."}
    book = live_notes.current(meeting)
    if book is not None or _summarizer_on():
        return {"items": live_notes.Book.public(book.summary) if book else [], "sample": False, "label": None, "note": ""}
    return {"items": [dict(i) for i in fixture("sample_summary.json")["items"]], "sample": True,
            "label": "Sample data", "note": SAMPLE_NOTE}


def actions_source(meeting):
    """Action items: {"id", "text", "owner", "due" (YYYY-MM-DD or ""), "status", "source_line_ids", "version"}.
    The baseline's items also carry owner_unclear (true) and owner_hint (the rules' guess), docs/UI_CONTRACT.md."""
    if _baseline_demo(meeting):
        book = live_notes.current(meeting)
        return {"items": live_notes.Book.public(book.actions) if book else [], "sample": True, "label": "Demo",
                "note": BASELINE_DEMO_NOTE}
    if meeting.demo:
        d = demo.state(meeting.sid)
        return {"items": _resolve(meeting, d.get("keys", {}), d.get("actions", [])), "sample": True, "label": "Demo",
                "note": "Demo meeting: action items are part of the script."}
    book = live_notes.current(meeting)
    if book is not None or _summarizer_on():
        return {"items": live_notes.Book.public(book.actions) if book else [], "sample": False, "label": None, "note": ""}
    return {"items": [dict(i) for i in fixture("sample_actions.json")["items"]], "sample": True,
            "label": "Sample data", "note": SAMPLE_NOTE}


def _sample_answer(question):
    """The sample answers (invented past meetings), while the knowledge base is off or still starting."""
    data = fixture("sample_answers.json")
    words = {w.strip("?.,!").lower() for w in question.split()}
    best, score = None, 0
    for a in data["answers"]:
        hits = sum(1 for m in a["match"] if m in words or any(w.startswith(m) for w in words))
        if hits > score:
            best, score = a, hits
    chosen = best or data["fallback"]
    return {"question": question, "answer": chosen["answer"], "source_meetings": chosen["source_meetings"],
            "sample": True, "note": SAMPLE_ASK_NOTE}


def ask_source(question, meeting=None, scope=None):
    """An answer about past meetings, from the knowledge base of approved minutes (ui/knowledge.py):
    {"question", "answer", "source_meetings": [{"id", "title", "date", "snippet", "at", "why", ...}],
     "confidence": {"score", "label", "explanation"}, "sample": false}. Sample answers until it is ready.
    scope: the meeting ids the asker may get answers from (a participant: their own meeting), or None for every
    approved meeting (the organizer). Set by the route (routes.ask_scope)."""
    if not knowledge.ready():
        return _sample_answer(question)
    return knowledge.ask(question, meeting, scope=scope)


def ask_info():
    """What the Ask panel shows before any question: {"sample": bool, "note": str, "suggestions": [str]}.
    "sample": true shows the "Preview · sample data" label and the note."""
    if knowledge.ready():
        return knowledge.info()
    return {"sample": True, "note": SAMPLE_ASK_NOTE, "suggestions": list(fixture("sample_answers.json").get("suggestions", []))}


def minutes_approved(meeting_id, record):
    """A meeting's minutes were approved: the approval closed with at least one attendee's approval (everyone
    approved, the 7-day edit window ended, or the organizer closed it). Called once per close; see
    docs/INTEGRATION.md section 4. The knowledge base re-reads the approval in effect now (ui.approved_minutes)
    rather than trusting `record`, so hooks that finish out of order can't index a withdrawn or older version.
    Demo meetings and sample data are skipped."""
    return knowledge.sync(meeting_id)


def minutes_unapproved(meeting_id):
    """The minutes aren't approved any more: someone withdrew their approval after the close (it reopens), or the
    meeting was deleted (someone said no). Remove it from the index."""
    return knowledge.sync(meeting_id)


async def background(bridge):
    """Started with the bridge. The LLM job itself (notes.LiveNotes.watch, every 30 s) is started by bridge.main();
    here we keep a reference so the adapters can see whether it is on, and start the knowledge base (load the
    embedding model, index every approved meeting) in a thread."""
    global BRIDGE
    BRIDGE = bridge
    await knowledge.start()
