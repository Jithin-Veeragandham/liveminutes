"""The knowledge base as the meeting app uses it: index approved minutes, forget unapproved ones, answer questions.

Used by 1_ingestion/ui/adapters.py (minutes_approved / minutes_unapproved / ask_source / background):

    kb = KnowledgeBase(lookup=ui.approved_minutes)     # lookup(meeting_id) -> approved record in effect now, or None
    kb.sync(meeting_id)                                 # after any approval change: index it, re-index it, or drop it
    kb.ask(question, context_lines=[...])               # -> answer, confidence, citations

Only approved minutes are ever indexed, and the approval in effect NOW decides, not the hook that fired:
  - sync() ignores what the hook passed and re-reads lookup(meeting_id) under a per-meeting lock. Hooks run in
    background threads and can finish out of order (approve, then a quick withdraw); whichever sync runs last
    reads the final state, so the index always ends up matching the edit log.
  - The indexed version is keyed by the approval's time (approved_ms): a repeated hook for the same approval
    does nothing, and a newer approval (minutes changed, everyone approved again) replaces the old one whole.
  - Demo meetings and sample data are never indexed. A meeting that is no longer approved (withdrawn, undone,
    or deleted because someone said no) is removed, and ask() re-checks each cited meeting before answering.
  - Embedding (the slow part) runs outside the store lock; questions keep being answered meanwhile.
"""
import os
import sys
import threading
from collections import defaultdict
from datetime import datetime, timedelta, timezone

HERE = os.path.dirname(os.path.abspath(__file__))
for folder in ["", "knowledge", "retrieval", "retrieval/bm25", "retrieval/two_stage", "answer"]:
    p = os.path.join(HERE, folder)
    if p not in sys.path:
        sys.path.insert(0, p)
import qa_settings as S  # noqa: E402
from compose_answer import compose  # noqa: E402
from confidence import Confidence  # noqa: E402
from indexer import index_meeting  # noqa: E402
from store import MemoryStore  # noqa: E402
from transcript import MeetingInput, Utterance, mmss  # noqa: E402
from two_stage import TwoStageRetriever  # noqa: E402


class _Capture:
    """Stands in for the store while a meeting is prepared, so the slow part (embedding) holds no lock."""
    def put_meeting(self, *args):
        self.args = args


def when(ms):
    """Epoch ms -> aware datetime in this computer's timezone."""
    return datetime.fromtimestamp(ms / 1000, tz=timezone.utc).astimezone()


def meeting_from_record(record):
    """An approved minutes record (docs/INTEGRATION.md section 4) -> the knowledge base's MeetingInput.
    Each utterance keeps its transcript line id (uid), so every chunk can be traced back to the exact lines."""
    utterances = [Utterance(start=float(t["start"]), end=float(t["end"]) if t.get("end") is not None else None,
                            speaker=t["speaker"] or "Unknown", text=t["text"], uid=t["id"])
                  for t in record.get("transcript", []) if (t.get("text") or "").strip()]
    started = record.get("started_ms") or record.get("approved_ms")
    return MeetingInput(meeting_id=record["meeting_id"], started_at=when(started), utterances=utterances,
                        title=record.get("title") or "", attendees=list(record.get("attendees") or []),
                        source={"kind": "approved_minutes", "approved_ms": record.get("approved_ms"),
                                "approval": record.get("closed") or (record.get("approval") or {}).get("how") or (record.get("approval") or {}).get("mode"),
                                "approved_items": approved_items(record)})


def approved_items(record):
    """The approved summary points, decisions and action items, with the transcript lines they came from."""
    out = [{"id": i["id"], "kind": i.get("type", "point"), "text": i["text"], "owner": "", "due": "",
            "line_ids": i.get("source_line_ids", [])} for i in record.get("summary", [])]
    out += [{"id": i["id"], "kind": "action", "text": i["text"], "owner": i.get("owner", ""), "due": i.get("due", ""),
             "line_ids": i.get("source_line_ids", [])} for i in record.get("actions", [])]
    return out


def meta_of(title, started_at, space=""):
    when_ = started_at.astimezone()
    return {"title": title or "Untitled meeting", "date": when_.strftime("%Y-%m-%d"), "label": f"{when_:%b} {when_.day}",
            "space": space}


def minutes_summary(record):
    """The card's summary: the approved summary itself (people checked it), decisions first."""
    items = sorted(record.get("summary", []), key=lambda i: i.get("type") != "decision")
    return " ".join(i["text"] for i in items)


class KnowledgeBase:
    def __init__(self, lookup, embedder, store=None, cfg=None, log=None, answerer=None):
        """answerer: an LLMAnswerer (answer/llm_answer.py) to write the answer from the top 5 moments; None =
        the extractive answer (the best matching line, or the approved item said there)."""
        self.lookup, self.embedder, self.log, self.answerer = lookup, embedder, log, answerer
        self.store = store or MemoryStore()
        self.cfg = cfg or S.RETRIEVAL
        self.retriever = TwoStageRetriever(self.store, embedder, self.cfg)
        self.confidence = Confidence()
        self.indexed = {}            # meeting id -> approved_ms of the version in the index
        self.demo_ids = set()        # preloaded demo meetings (seed()): searchable without an approval
        self.meta, self.items = {}, {}
        self._lock = threading.RLock()                    # the store and the dicts above
        self._meeting_locks = defaultdict(threading.Lock)  # one sync at a time per meeting
        self._load_existing()

    def _load_existing(self):
        """A persistent store (Postgres) already holds meetings from before a restart: remember which approval
        each one is, so only changed meetings are embedded again. A meeting embedded by another model (or with
        no model, keyword-only) counts as not indexed, so it is embedded again with this one."""
        version = getattr(self.embedder, "version", "none")
        for m in self.store.meetings():
            src = m.source or {}
            if src.get("kind") not in ("approved_minutes", "demo_dataset"):
                continue
            self.meta[m.meeting_id] = meta_of(m.title, m.started_at, src.get("space", ""))
            self.items[m.meeting_id] = src.get("approved_items", [])
            if src.get("kind") == "demo_dataset":
                self.demo_ids.add(m.meeting_id)
            elif src.get("embedder") == version:
                self.indexed[m.meeting_id] = src.get("approved_ms")

    # ---------- writes
    def sync(self, meeting_id):
        """Make the index match the approval in effect now. Returns "indexed" | "unchanged" | "removed" | "absent"."""
        with self._meeting_locks[meeting_id]:
            record = self.lookup(meeting_id)
            if not record or record.get("demo") or record.get("sample"):
                return self._remove(meeting_id)
            version = record.get("approved_ms")
            if self.indexed.get(meeting_id) == version:
                return "unchanged"
            meeting = meeting_from_record(record)
            meeting.source["embedder"] = getattr(self.embedder, "version", "none")
            if not meeting.utterances:
                return self._remove(meeting_id)
            cap = _Capture()
            summary = minutes_summary(record)
            index_meeting(cap, self.embedder, meeting, (lambda _u: summary) if summary else None, S.CHUNKING, S.CARD)
            with self._lock:
                if self.lookup(meeting_id) is None:       # withdrawn while we were embedding: keep nothing
                    return self._remove(meeting_id)
                self.store.put_meeting(*cap.args)
                self.indexed[meeting_id] = version
                self.items[meeting_id] = approved_items(record)
                self.meta[meeting_id] = meta_of(meeting.title, meeting.started_at)
            if self.log:
                self.log.info("knowledge base: indexed %s (approval %s, %s)", meeting_id, version,
                              record.get("closed") or (record.get("approval") or {}).get("mode"))
            return "indexed"

    def _remove(self, meeting_id):
        with self._lock:
            gone = self.store.delete_meeting(meeting_id)
            for d in (self.indexed, self.meta, self.items):
                d.pop(meeting_id, None)
        if gone and self.log:
            self.log.info("knowledge base: removed %s", meeting_id)
        return "removed" if gone else "absent"

    def rebuild(self, records):
        """Start-up: make the store match every approved record (the hooks have no retry, so the edit logs are the
        truth). Meetings already stored with the same approval are kept as they are; meetings in the store that are
        no longer approved (withdrawn or deleted while the bridge was down) are removed."""
        with self._lock:
            stored = {m.meeting_id for m in self.store.meetings() if (m.source or {}).get("kind") == "approved_minutes"}
        done = 0
        for mid in sorted({r["meeting_id"] for r in records} | stored):
            done += self.sync(mid) == "indexed"
        return done

    def seed(self, dataset, now=None):
        """Preload a demo set (demo/build_demo_seed.py: {"space", "version", "meetings": [record with days_ago]}),
        or remove the stored one (dataset None). Demo meetings are labelled with their space, searchable without an
        approval, and never touched by the approval hooks or rebuild(). Each one is embedded again only when the
        set, the embedding model or the day changed (dates are "days ago", so "last week" stays true).
        Returns how many were embedded."""
        now = (now or datetime.now()).astimezone()
        version = getattr(self.embedder, "version", "none")
        with self._lock:
            stored = {m.meeting_id: m.source or {} for m in self.store.meetings()
                      if (m.source or {}).get("kind") == "demo_dataset"}
        wanted = {r["meeting_id"] for r in (dataset or {}).get("meetings", [])}
        for mid in set(stored) - wanted:
            self._remove(mid)
            self.demo_ids.discard(mid)
        done = 0
        stamp = {"set": (dataset or {}).get("version"), "embedder": version, "day": now.strftime("%Y-%m-%d")}
        for rec in (dataset or {}).get("meetings", []):
            mid = rec["meeting_id"]
            src = stored.get(mid, {})
            if src.get("seed") == stamp:
                self.demo_ids.add(mid)
                continue
            started = (now - timedelta(days=rec["days_ago"])).replace(hour=15, minute=0, second=0, microsecond=0)
            full = {**rec, "started_ms": int(started.timestamp() * 1000), "approved_ms": int(now.timestamp() * 1000)}
            meeting = meeting_from_record(full)
            meeting.source.update(kind="demo_dataset", space=rec.get("space", ""), seed=stamp, embedder=version)
            cap = _Capture()
            summary = minutes_summary(full)
            index_meeting(cap, self.embedder, meeting, (lambda _u, s=summary: s) if summary else None, S.CHUNKING, S.CARD)
            with self._lock:
                self.store.put_meeting(*cap.args)
                self.demo_ids.add(mid)
                self.items[mid] = approved_items(full)
                self.meta[mid] = meta_of(meeting.title, meeting.started_at, rec.get("space", ""))
            done += 1
        if done and self.log:
            self.log.info("knowledge base: demo set %r: %d meetings embedded", (dataset or {}).get("space"), done)
        return done

    # ---------- reads
    def ask(self, question, context_lines=None, now=None, k=5, meeting_ids=None):
        """-> {"answer", "confidence", "citations", "debug"}. context_lines: the live meeting's latest lines.
        meeting_ids: answer only from these meetings (a participant's own meeting), or None for every meeting.
        Retrieval searches only these, and anything else is dropped again before the answer is written, so no
        other meeting's text reaches the answer LLM (THREAT_MODEL.md, threat #7)."""
        scope = None if meeting_ids is None else set(meeting_ids)
        with self._lock:
            context = [f"[{mmss(l['start'])}] {l['speaker']}: {l['text']}" for l in (context_lines or [])]
            results = self.retriever.retrieve(question, k=k * 2, now=now or datetime.now().astimezone(),
                                              context=context or None, meeting_ids=scope)
            debug = self.retriever.last_debug
            results = [r for r in results
                       if (scope is None or r["meeting_id"] in scope)                   # in the asker's scope?
                       and (r["meeting_id"] in self.demo_ids or self.lookup(r["meeting_id"]) is not None)][:k]  # still approved? (demo meetings need no approval)
            for r in results:
                r["line_ids"] = list(self.store.chunk(r["chunk_id"]).utterance_uids)
            conf = self.confidence.score(question, results)
            meta, items = dict(self.meta), dict(self.items)
            if scope is not None:
                meta = {mid: v for mid, v in meta.items() if mid in scope}
                items = {mid: v for mid, v in items.items() if mid in scope}
        llm = None
        if self.answerer and results:        # outside the lock: an LLM call takes seconds
            try:
                llm = self.answerer.answer(question, results, meta, items)
            except (Exception, SystemExit) as e:  # any provider failure (even a bad key): keep the extractive answer
                if self.log:
                    self.log.warning("knowledge base: answer LLM failed (%s), using the extractive answer", e)
        out = compose(question, results, meta, items, conf, top=5 if llm else 3, answer=llm["answer"] if llm else "")
        out["answered_by"] = "extractive"
        if llm:
            cited = [c for c in out["citations"] if c["n"] in llm["sources"]]
            out.update(answer=llm["answer"], citations=cited or out["citations"][:3], answered_by=self.answerer.version,
                       answerable=llm["answerable"])
        for c in out["citations"]:
            c["demo"] = c["meeting_id"] in self.demo_ids   # demo meetings have no page in the app to open
        out["debug"] = {"candidates": debug.get("candidates"), "meetings": debug.get("meetings"),
                        "notes": debug.get("notes"), "ms": debug.get("ms")}
        return out

    def size(self):
        with self._lock:
            return len(self.indexed)
