"""The bridge's side of the knowledge base (Feature 3): starts it, feeds it approved minutes, answers questions.

The knowledge base itself is 4_qa/service.py (in the Docker image: qa/service.py). This module only glues it to
the meeting app, through the adapters (ui/adapters.py):
  start()            from adapters.background(): load the embedding model and index every approved meeting
                     (ui.all_approved_minutes()), in a thread. Hooks that fire meanwhile are queued, then synced.
  sync(meeting_id)   from minutes_approved / minutes_unapproved: the knowledge base re-reads the approval in effect
                     now (ui.approved_minutes), so the index always matches the edit log, whatever order hooks run in.
  ask(question, m)   from ask_source: the answer, a confidence score, and citations (meeting, time, quoted line,
                     why it was picked, the transcript line ids and knowledge-base chunk it came from).

Storage: Postgres + pgvector when LIVEMINUTES_DB_URL is set (the cloud: a `knowledge` database on the Cloud SQL
instance), else in memory. LIVEMINUTES_KB=0 in .env turns it off (the Ask panel then shows the sample answers). The bridge image includes the
embedding model (CPU PyTorch + the pinned bge-small, 1_ingestion/Dockerfile); without it (KB_EMBEDDINGS=0) it searches
by keywords only. The log says which.
"""
import asyncio
import logging
import os
import sys
import threading
from pathlib import Path

log = logging.getLogger("knowledge")
ENABLED = os.environ.get("LIVEMINUTES_KB", "1") != "0"
DEMO = os.environ.get("LIVEMINUTES_KB_DEMO", "1") != "0"   # preload the synthetic demo meetings (4_qa/demo/)
CONTEXT_LINES = 12          # the live meeting's latest lines, added to a question like "who was doing this?"
SUGGESTIONS = ["Why was Pepper turned down as a wake word?", "Did we go with solid oak for the casing?",
               "What did we decide about receipts at the kiosk?"]   # answerable from the demo meetings (5_data/qa)

_kb = None
_pending = set()            # meetings whose hook fired before the knowledge base was ready
_lock = threading.Lock()


def code_dir():
    """4_qa/ in the repo, qa/ in the Docker image."""
    app = Path(__file__).resolve().parent.parent
    for folder in (app / "qa", app.parent / "4_qa"):
        if (folder / "service.py").exists():
            return folder
    raise ImportError("knowledge base code (4_qa/service.py) not found")


def service_module():
    """Import 4_qa/service.py (it puts its own folders, knowledge/ retrieval/ answer/, on sys.path)."""
    folder = str(code_dir())
    if folder not in sys.path:
        sys.path.insert(0, folder)
    import service
    return service


def make_answerer():
    """The answer LLM (4_qa/answer/llm_answer.py) on the same provider and key as the live notes
    (2_summarization settings.LLM, GEMINI_API_KEY). None (extractive answers) without a key, or with
    LIVEMINUTES_KB_LLM=0."""
    if os.environ.get("LIVEMINUTES_KB_LLM", "1") == "0":
        return None
    try:
        import settings
        from notes import load_summarizer
        _, summ = load_summarizer()          # puts the summarization folder (llm/providers.py) on sys.path
        from llm.providers import make_provider
        from llm_answer import LLMAnswerer
        cfg = dict(summ.LLM)
        if cfg["provider"] == "gemini":
            cfg["api_key"] = next((k for k in settings.GEMINI_KEYS.values() if k), None)
        return LLMAnswerer(make_provider(cfg))
    except (Exception, SystemExit) as e:     # no key / unknown provider: the extractive answer still works
        log.info("knowledge base: no answer LLM (%s), answers quote the best matching line", e)
        return None


def open_store(url, dim):
    """Postgres + pgvector when LIVEMINUTES_DB_URL is set (the cloud: a database on the Cloud SQL instance), so the
    knowledge base survives restarts without embedding everything again; else in memory, rebuilt at start-up from
    the approvals. A database that can't be reached falls back to memory, so Ask keeps working."""
    from store import MemoryStore, PgStore
    if not url:
        log.info("knowledge base: in memory (no LIVEMINUTES_DB_URL)")
        return MemoryStore()
    try:
        store = PgStore(url, dim)
        log.info("knowledge base: Postgres + pgvector (%d meetings stored)", len(store.meetings()))
        return store
    except Exception as e:
        log.error("knowledge base: database unreachable (%s: %s); using memory until the next restart",
                  type(e).__name__, str(e).split("\n")[0][:200])
        return MemoryStore()


def _load(embedder=None, answerer=None):
    service = service_module()
    import qa_settings
    from embed import make_embedder

    import ui
    embedder = embedder or make_embedder(qa_settings.EMBEDDING, log)
    kb = service.KnowledgeBase(ui.approved_minutes, embedder, store=open_store(qa_settings.DB_URL, embedder.dim), log=log,
                               answerer=answerer if answerer is not None else make_answerer())
    n = kb.rebuild(ui.all_approved_minutes())
    kb.seed(demo_set() if DEMO else None)      # None removes a stored demo set
    return kb, n


def demo_set():
    """The demo meetings (4_qa/demo/synthetic_demo.json): 20 invented meetings, labelled "Demo: synthetic"."""
    import json
    path = code_dir() / "demo" / "synthetic_demo.json"
    if not path.exists():
        log.warning("knowledge base: demo set %s not found", path)
        return None
    return json.loads(path.read_text())


async def start(embedder=None, answerer=None):
    """embedder / answerer: for tests (embed.NoEmbedder, an LLMAnswerer on a fake provider). Defaults: the real
    model (keywords only without torch) and the answer LLM on the live notes' provider (none without a key)."""
    global _kb
    if not ENABLED:
        log.info("knowledge base: off (LIVEMINUTES_KB=0)")
        return
    loop = asyncio.get_running_loop()
    try:
        kb, n = await loop.run_in_executor(None, _load, embedder, answerer)
    except Exception:
        log.exception("knowledge base: failed to start; the Ask panel keeps the sample answers")
        return
    with _lock:
        _kb = kb
        queued = sorted(_pending)
        _pending.clear()
    for mid in queued:
        await loop.run_in_executor(None, kb.sync, mid)
    log.info("knowledge base: ready, %d approved meetings indexed (%s search)", kb.size(),
             "keyword + meaning" if getattr(kb.embedder, "version", "none") != "none" else "keyword-only")


def stop():
    """Forget the running knowledge base (tests; the bridge never stops it)."""
    global _kb
    with _lock:
        _kb = None
        _pending.clear()


def ready():
    return _kb is not None


def sync(meeting_id):
    with _lock:
        kb = _kb
        if kb is None:
            if ENABLED:
                _pending.add(meeting_id)
            return "pending" if ENABLED else "off"
    return kb.sync(meeting_id)


def ask(question, meeting=None, scope=None):
    """scope: the meeting ids the answer may come from, or None for all (see routes.ask_scope)."""
    lines = meeting.lines()[-CONTEXT_LINES:] if meeting is not None and getattr(meeting, "live", False) else []
    out = _kb.ask(question, context_lines=lines, meeting_ids=scope)
    sources = [{"id": c["meeting_id"], "title": c["title"], "date": c["date"], "snippet": c["quote"],
                "space": c.get("space", ""), "demo": c.get("demo", False),
                "n": c["n"], "at": c["at"], "span": c["span"], "speaker": c["speaker"], "why": c["why"],
                "chunk_id": c["chunk_id"], "line_ids": c["line_ids"],
                "approved_item": (c["approved_item"] or {}).get("text")}
               for c in out["citations"]]
    conf = out["confidence"]
    return {"question": question, "answer": out["answer"], "source_meetings": sources, "sample": False,
            "confidence": {k: conf[k] for k in ("score", "label", "explanation")} if conf else None,
            "answered_by": out.get("answered_by", "extractive"), "answerable": out.get("answerable", True)}


def info():
    n, demo = _kb.size(), len(_kb.demo_ids)
    note = (f"Answers come only from approved minutes ({n} meeting{'s' if n != 1 else ''} so far)." if n else
            "No approved minutes yet: answers appear once a meeting's minutes are approved by everyone.")
    if demo:
        note += f" Also searching {demo} demo meetings (invented, labelled \"Demo: synthetic\")."
    return {"sample": False, "note": note, "suggestions": SUGGESTIONS}
