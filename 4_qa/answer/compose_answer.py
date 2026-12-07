"""Turn the retriever's moments into an answer people can check: the answer text, a confidence score, and
numbered citations that trace every claim back to a knowledge-base chunk.

No LLM: the answer is extractive. It quotes the line of the best moment that matches the question best, and, when
the approved minutes of that meeting have a summary item or action item said in that moment, it leads with that
item (people approved its wording). An LLM can later rewrite the answer from the same citations.

    compose(question, results, meetings, approved_items, confidence) -> {
      "answer": "...", "confidence": {"score", "label", "mode", "features", "explanation"},
      "citations": [{"n", "meeting_id", "title", "date", "span", "start", "end", "chunk_id", "line_ids",
                     "quote", "speaker", "why", "approved_item"}]}
"""
import re

from text import content_words, tokenize
from transcript import mmss

LINE_RE = re.compile(r"^\[(\d+):(\d\d)\]\s*([^:]+):\s*(.*)$")
TOP = 3


def lines_of(chunk_text):
    """'[mm:ss] Name: text' lines -> [(seconds, speaker, text)]."""
    out = []
    for line in chunk_text.splitlines():
        m = LINE_RE.match(line.strip())
        if m:
            out.append((int(m.group(1)) * 60 + int(m.group(2)), m.group(3).strip(), m.group(4).strip()))
    return out


MONTHS = r"january|february|march|april|may|june|july|august|september|october|november|december"
DAYS = r"monday|tuesday|wednesday|thursday|friday|saturday|sunday|tomorrow|next week"
WANTS = [  # (question asks for ..., a line that has it)
    (re.compile(r"\b(when|what date|which date|what day|deadline|due)\b", re.I), re.compile(rf"\b({MONTHS}|{DAYS})\b|\d", re.I)),
    (re.compile(r"\b(how much|how many|price|cost|budget|percent)\b", re.I), re.compile(r"\d|\b(euros?|dollars?|cents?)\b", re.I)),
]


def best_line(question, chunk_text, answer=""):
    """The line sharing the most question words (stemmed), plus a point when it has the kind of thing the question
    asks for (a date for "when", a number for "how much"); ties go to the longer line. With the LLM's answer, its
    words count too, so the quote is the line that supports the answer, not only the one that repeats the question."""
    asked = set(tokenize(question)) | set(tokenize(re.sub(r"\[\d+\]", " ", answer)))
    wants = [has for ask, has in WANTS if ask.search(question)]

    def fit(t):
        return len(asked & set(tokenize(t))) + sum(1 for has in wants if has.search(t))
    scored = [(fit(t), len(t.split()), (sec, who, t)) for sec, who, t in lines_of(chunk_text)]
    if not scored:
        return None
    return max(scored, key=lambda x: (x[0], min(x[1], 40)))[2]


def matched_words(question, text):
    asked = content_words(question)
    have = set(content_words(text))
    raw = {w.lower().strip("?.,!'\"") for w in question.split()}
    out = []
    for w in raw:   # show the person's own words, not stems
        if w and set(content_words(w)) & have and set(content_words(w)) <= set(asked):
            out.append(w)
    return sorted(out)


def why(question, r):
    """One short reason this moment was picked, from the search's own signals."""
    s, parts = r["signals"], []
    words = matched_words(question, r["text"])
    if words:
        parts.append("matches " + ", ".join(f"\"{w}\"" for w in words[:5]))
    if s.get("cosine") is not None and s.get("vector_rank") and s["vector_rank"] <= 5:
        parts.append(f"close in meaning (#{s['vector_rank']} of the meaning search)")
    if s.get("bm25_rank") and s["bm25_rank"] <= 5:
        parts.append(f"#{s['bm25_rank']} of the keyword search")
    return "; ".join(parts) or "related wording nearby"


def approved_item_in(chunk, items, question):
    """An approved summary / action item whose source line is inside this chunk and shares a question word."""
    asked = set(tokenize(question))
    best, best_hits = None, 0
    for it in items:
        if not set(it.get("line_ids") or []) & set(chunk["line_ids"]):
            continue
        hits = len(asked & set(tokenize(it["text"])))
        if hits > best_hits:
            best, best_hits = it, hits
    return best


def explanation(conf, n_meetings):
    if conf is None:
        return ""
    f = conf["features"]
    bits = [f"{round(100 * f['coverage'])}% of your question's key words appear in the sources"]
    if f["same_meeting"] == 1 and n_meetings == 1:
        bits.append("all sources are from one meeting")
    if f["second_share"] > 0.95:
        bits.append("other moments matched almost as well")
    if conf["mode"] == "hybrid":
        bits.append("keyword and meaning search agree" if f.get("agree") else "keyword and meaning search disagree")
    else:
        bits.append("keyword search only")
    return "; ".join(bits) + "."


def compose(question, results, meetings, approved_items, conf, top=TOP, answer=""):
    """meetings: {meeting_id: {"title", "date" (YYYY-MM-DD), "label" (e.g. "Nov 18")}};
    approved_items: {meeting_id: [{"id", "kind", "text", "owner", "due", "line_ids"}]}.
    results carry "line_ids" (transcript line ids of the chunk) when the meeting came from approved minutes.
    answer: the LLM's answer, when there is one (it steers which line each citation quotes)."""
    top = results[:top]
    if not top:
        return {"answer": "Nothing in the approved minutes matches that yet.", "confidence": None, "citations": []}
    citations = []
    for n, r in enumerate(top, 1):
        m = meetings.get(r["meeting_id"], {})
        line = best_line(question, r["text"], answer)
        item = approved_item_in(r, approved_items.get(r["meeting_id"], []), question)
        citations.append({
            "n": n, "meeting_id": r["meeting_id"], "title": m.get("title") or r["meeting_id"], "date": m.get("date", ""),
            "space": m.get("space", ""),
            "span": r["span"], "start": r["start"], "end": r["end"], "chunk_id": r["chunk_id"],
            "line_ids": r.get("line_ids", []), "quote": line[2] if line else r["text"][:200],
            "speaker": line[1] if line else "", "at": mmss(line[0]) if line else mmss(r["start"]),
            "why": why(question, r), "approved_item": item,
        })
    c = citations[0]
    where = f"{c['title']}" + (f" ({meetings.get(c['meeting_id'], {}).get('label', c['date'])})" if c["date"] else "")
    if c["approved_item"]:
        it = c["approved_item"]
        owner = f" Owner: {it['owner']}." if it.get("owner") else ""
        due = f" Due {it['due']}." if it.get("due") else ""
        text = f"{it['text'].rstrip('.')}.{owner}{due} (approved minutes, {where}) [1]"
    else:
        text = f"In {where}, {c['speaker'] or 'someone'} said at {c['at']}: “{c['quote']}” [1]"
    others = sorted({x["title"] for x in citations[1:] if x["meeting_id"] != c["meeting_id"]})
    if others:
        text += f" Also related: {', '.join(others)}."
    if conf:
        conf = {**conf, "explanation": explanation(conf, len({x['meeting_id'] for x in citations}))}
        if conf["label"] == "low":
            text = "Not sure; the closest match: " + text
    return {"answer": text, "confidence": conf, "citations": citations}
