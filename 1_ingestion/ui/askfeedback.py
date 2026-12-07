"""Feedback on the Ask panel's answers (the knowledge base): thumbs up / down, with an optional comment.

sessions/<meeting>/ask.jsonl, append-only like edits.jsonl, one JSON line per event:
  {"op": "answer",   "id", "ts_ms", "who", "role", "question", "answer", "sources": [meeting ids],
                     "confidence": score or null, "confidence_label", "answered_by", "sample"}
  {"op": "feedback", "id" (the answer's), "ts_ms", "who", "role", "vote": "up" | "down" | "none", "comment"}
A person's latest feedback line for an answer is their vote ("none" takes it back). Nothing is overwritten.

summary() counts the votes (MONITORING.md: the share of down votes is the knowledge base's live quality signal,
like the summary edit rate is the live summaries').
"""
import json
import os
import secrets
import time

import settings

VOTES = ("up", "down", "none")
MAX_COMMENT = 500


def path_of(sid):
    return settings.SESSIONS_DIR / sid / "ask.jsonl"


def _append(sid, row):
    p = path_of(sid)
    if not p.parent.is_dir():
        return False   # a meeting with no folder (deleted): nothing to keep the record in
    with open(p, "a") as f:
        f.write(json.dumps(row, ensure_ascii=False) + "\n")
        f.flush()
        os.fsync(f.fileno())
    return True


def rows(sid):
    p = path_of(sid)
    if not p.is_file():
        return []
    out = []
    for line in p.read_text().splitlines():
        try:
            out.append(json.loads(line))
        except ValueError:
            continue   # a line cut short by a crash
    return out


def record_answer(sid, who, role, question, answer):
    """Keep the question and what the knowledge base answered; returns the answer's id (or None)."""
    conf = answer.get("confidence") or {}
    row = {"op": "answer", "id": secrets.token_urlsafe(9), "ts_ms": int(time.time() * 1000), "who": who,
           "role": role, "question": question, "answer": str(answer.get("answer", ""))[:4000],
           "sources": [s.get("id") for s in answer.get("source_meetings") or [] if isinstance(s, dict)],
           "confidence": conf.get("score"), "confidence_label": conf.get("label"),
           "answered_by": answer.get("answered_by"), "sample": bool(answer.get("sample"))}
    return row["id"] if _append(sid, row) else None


def record_vote(sid, answer_id, who, role, vote, comment=""):
    """A vote on an answer asked in this meeting. Returns the line written, or None if there's no such answer."""
    if vote not in VOTES or not any(r.get("op") == "answer" and r.get("id") == answer_id for r in rows(sid)):
        return None
    row = {"op": "feedback", "id": answer_id, "ts_ms": int(time.time() * 1000), "who": who, "role": role,
           "vote": vote, "comment": " ".join(str(comment or "").split())[:MAX_COMMENT]}
    return row if _append(sid, row) else None


def summary(sid):
    """{"answers", "up", "down", "down_share"}: each person's latest vote per answer."""
    answers, latest = set(), {}
    for r in rows(sid):
        if r.get("op") == "answer":
            answers.add(r["id"])
        elif r.get("op") == "feedback":
            latest[(r["id"], r.get("who"))] = r.get("vote")
    up = sum(1 for v in latest.values() if v == "up")
    down = sum(1 for v in latest.values() if v == "down")
    return {"answers": len(answers), "up": up, "down": down,
            "down_share": round(down / (up + down), 3) if up + down else None}
