"""The answer LLM: reads the top retrieved moments and writes a short answer that cites them.

    question -> two-stage retrieval -> top 5 moments (+ approved items said there) -> LLM -> answer with [n] citations

The LLM may use only the numbered sources. If they don't contain the answer it must say so (answerable: false)
instead of guessing. Any provider with generate_json(system, user, schema, max_tokens) works
(2_summarization/llm/providers.py: gemini, anthropic, groq). On any error the caller keeps the extractive answer.
"""
import re

SYSTEM = """You answer questions about a team's past meetings, using ONLY the numbered sources: transcript moments \
from meetings whose minutes everyone approved, and items from the approved minutes.
Rules:
- Answer in one to three short sentences, plain words. Put the source numbers you used in square brackets, like [1] or [1][3].
- Use only facts stated in the sources. Never add facts, dates, names or numbers that are not there.
- Something proposed but not agreed is not a decision: say it was proposed and not agreed.
- If the sources do not contain the answer, set answerable to false and say briefly that the approved minutes \
don't say. Do not guess.
- Prefer the approved minutes items when they answer the question; they were checked by the attendees."""

SCHEMA = {"type": "object", "additionalProperties": False, "required": ["answer", "sources", "answerable"],
          "properties": {"answer": {"type": "string"},
                         "sources": {"type": "array", "items": {"type": "integer"}},
                         "answerable": {"type": "boolean"}}}
TOP = 5
MAX_TOKENS = 600


def source_block(n, r, meeting, items):
    head = f"[{n}] {meeting.get('title') or r['meeting_id']}, {meeting.get('date', '')}, {r['span']}"
    said = [i for i in items if set(i.get("line_ids") or []) & set(r.get("line_ids") or [])]
    lines = [head, r["text"]]
    for i in said:
        who = f" (owner: {i['owner']}{', due ' + i['due'] if i.get('due') else ''})" if i.get("owner") else ""
        lines.append(f"Approved minutes, {i['kind']}: {i['text']}{who}")
    return "\n".join(lines)


def prompt(question, results, meetings, approved_items):
    blocks = [source_block(n, r, meetings.get(r["meeting_id"], {}), approved_items.get(r["meeting_id"], []))
              for n, r in enumerate(results[:TOP], 1)]
    return "Sources:\n\n" + "\n\n".join(blocks) + f"\n\nQuestion: {question}"


class LLMAnswerer:
    def __init__(self, provider):
        self.provider = provider
        self.version = f"{getattr(provider, 'name', 'llm')}:{getattr(provider, 'model', '?')}"

    def answer(self, question, results, meetings, approved_items):
        """-> {"answer", "sources": [n...] (1-based, into results), "answerable"}; raises on provider errors."""
        if not results:
            return {"answer": "Nothing in the approved minutes matches that yet.", "sources": [], "answerable": False}
        out = self.provider.generate_json(SYSTEM, prompt(question, results, meetings, approved_items), SCHEMA, MAX_TOKENS)
        n = min(TOP, len(results))
        cited = {int(x) for x in out.get("sources", []) if str(x).isdigit() and 1 <= int(x) <= n}
        if not cited:   # some models only write the [n] marks in the text
            cited = {int(m) for m in re.findall(r"\[(\d+)\]", out.get("answer", "")) if 1 <= int(m) <= n}
        return {"answer": str(out.get("answer", "")).strip(), "sources": sorted(cited),
                "answerable": bool(out.get("answerable", True))}
