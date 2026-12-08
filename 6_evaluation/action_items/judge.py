"""LLM judge for matching action items (docs/ACTION_ITEMS.md, "Changes after Week 11", change 2).

The Week 7 card: "a prediction matches when an LLM judge says it describes the same task, and the judge must agree
with team hand labels at least 80% of the time". judge_agreement.py checks the 80%; settings.MATCHING["method"]
says which matching the scores use ("cosine": bge-small at 0.70, the Week 11 matching; "judge": this file).

One call per predicted item: the judge gets the meeting's gold tasks, numbered, and the predicted task, and answers
with the number of the gold task it describes, or 0 for none. Gold tasks are given without their owners (match_text,
the same text the cosine matching uses), since owners are scored separately. Then one to one, as before: when two
predictions name the same gold task, the one more similar to it (bge cosine) gets it and the other one counts as
unmatched (the same task listed twice). A meeting with no gold tasks needs no call.

Fixed before any agreement check, and not changed after: the model, the prompt, the reply schema and the thinking
level. Pinned: the first call checks the model's listed version, and every answer must say it came from that model
(an old name routed to a newer model says the newer one), else the run stops. Gemini 3.x takes no temperature or
seed, so every verdict is saved (results/judge_cache.jsonl, committed): scoring the same items again calls nothing
and gives the same result. Needs GEMINI_API_KEY in the repo's .env only for items not in the cache.
"""
import hashlib
import json
import os
import sys
import threading
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone

HERE = os.path.dirname(os.path.abspath(__file__))
REPO = os.path.dirname(os.path.dirname(HERE))
sys.path.insert(0, os.path.join(REPO, "2_summarization"))
from llm.providers import GeminiProvider, LLMError  # noqa: E402

JUDGE = {
    "provider": "gemini",
    "model": "gemini-3.6-flash",          # stable, no shutdown date (ai.google.dev deprecations page, 2026-12-07)
    "version": "3.6-flash-07-2026",       # the model's listed version (GET models/gemini-3.6-flash), checked at start
    "thinking_level": "low",
    "max_output_tokens": 2048,
    # Standard tier, per 1M tokens, output includes thinking; these rates hold until 2026-12-31 (pricing page)
    "usd_per_million": {"input": 0.75, "output": 3.75},
}
CACHE = os.path.join(HERE, "results", "judge_cache.jsonl")

SYSTEM = """You check the action items that an automatic system wrote for a meeting against the action items a \
person wrote for the same meeting (the gold tasks).

You get the gold tasks, numbered, and one task the system wrote. Answer which gold task describes the same task as \
the system's one, or 0 if none does.

Same task: doing the system's task would do that gold task. It is the same work on the same thing, in other words, \
or with more or fewer details (how, when, why). Who does it doesn't matter: owners are checked separately, and the \
gold tasks are written without them.
Not the same task:
- work on a different thing, even in the same project or on the same topic;
- a different step of the work (looking into an option is not deciding on it; presenting a design is not building it);
- a specific task that would only be one possible part of a broad gold task such as "work on their individual \
presentations" or "continue working on the project".

The system's task can be badly worded or only half a sentence: judge what it asks someone to do. If two gold tasks \
fit, answer the closer one.

Reply in JSON: "reason", one short sentence, then "gold", the number of the gold task, or 0 for none."""

SCHEMA = {"type": "object", "properties": {"reason": {"type": "string"}, "gold": {"type": "integer"}},
          "required": ["reason", "gold"]}


def user_prompt(gold_texts, pred_text):
    gold = "\n".join(f"{n}. {t}" for n, t in enumerate(gold_texts, 1))
    return f"Gold tasks:\n{gold}\n\nSystem task: {pred_text}"


def config():
    """What goes into the results log: the settings and a fingerprint of the prompt and schema."""
    return {**JUDGE, "prompt_sha256": hashlib.sha256(json.dumps([SYSTEM, SCHEMA]).encode()).hexdigest()[:12]}


def check_version(key):
    import urllib.request
    request = urllib.request.Request(f"https://generativelanguage.googleapis.com/v1beta/models/{JUDGE['model']}",
                                     headers={"x-goog-api-key": key})
    with urllib.request.urlopen(request, timeout=60) as r:
        version = json.load(r).get("version")
    if version != JUDGE["version"]:
        raise SystemExit(f"{JUDGE['model']} is now version {version!r}, not the pinned {JUDGE['version']!r}: stop")


class Judge:
    """verdicts(gold_texts, pred_texts) -> per prediction, the gold index the judge picked, or None."""

    def __init__(self, cache_path=CACHE, max_new_calls=None, workers=8):
        self.path, self.max_new_calls, self.workers = cache_path, max_new_calls, workers
        self.cache, self.lock, self.provider = {}, threading.Lock(), None
        self.usage = {"calls": 0, "cache_hits": 0, "input_tokens": 0, "output_tokens": 0}
        if os.path.exists(cache_path):
            with open(cache_path, encoding="utf-8") as f:
                for line in f:
                    try:
                        e = json.loads(line)
                    except json.JSONDecodeError:   # a line cut off by a crash mid-write
                        continue
                    self.cache[e["key"]] = e

    @staticmethod
    def key(user):
        return hashlib.sha256(json.dumps([JUDGE["model"], JUDGE["thinking_level"], SYSTEM, SCHEMA, user])
                              .encode()).hexdigest()

    def cost(self):
        p = JUDGE["usd_per_million"]
        return (self.usage["input_tokens"] * p["input"] + self.usage["output_tokens"] * p["output"]) / 1e6

    def _call(self, user):
        body = {"systemInstruction": {"parts": [{"text": SYSTEM}]},
                "contents": [{"role": "user", "parts": [{"text": user}]}],
                "generationConfig": {"responseMimeType": "application/json", "responseJsonSchema": SCHEMA,
                                     "maxOutputTokens": JUDGE["max_output_tokens"],
                                     "thinkingConfig": {"thinkingLevel": JUDGE["thinking_level"]}}}
        response = self.provider.post(body)
        served = response.get("modelVersion")
        if served != JUDGE["model"]:
            raise SystemExit(f"judge answered by {served!r}, not the pinned {JUDGE['model']!r}: stop (judge.py)")
        meta = response.get("usageMetadata", {})
        tokens_in = meta.get("promptTokenCount", 0)
        tokens_out = meta.get("candidatesTokenCount", 0) + meta.get("thoughtsTokenCount", 0)
        candidates = response.get("candidates") or []
        if not candidates or candidates[0].get("finishReason") not in (None, "STOP"):
            raise LLMError(f"judge gave no usable answer: {candidates[:1] or response.get('promptFeedback')}")
        text = "".join(p.get("text", "") for p in candidates[0]["content"]["parts"] if not p.get("thought"))
        reply = json.loads(text)
        return reply, served, tokens_in, tokens_out

    def ask(self, user):
        k = self.key(user)
        with self.lock:
            if k in self.cache:
                self.usage["cache_hits"] += 1
                return self.cache[k]["reply"]
            if self.max_new_calls is not None and self.usage["calls"] >= self.max_new_calls:
                raise SystemExit(f"judge: reached max_new_calls={self.max_new_calls} (cost so far ${self.cost():.2f})")
            self.usage["calls"] += 1
            if self.provider is None:
                self.provider = GeminiProvider(JUDGE["model"])
                check_version(self.provider.key)
        reply, served, tokens_in, tokens_out = self._call(user)
        entry = {"key": k, "time": datetime.now(timezone.utc).isoformat(timespec="seconds"),
                 "model_version": f"{served}@{JUDGE['version']}",
                 "user": user, "reply": reply, "input_tokens": tokens_in, "output_tokens": tokens_out}
        with self.lock:
            self.usage["input_tokens"] += tokens_in
            self.usage["output_tokens"] += tokens_out
            self.cache[k] = entry
            with open(self.path, "a", encoding="utf-8") as f:
                f.write(json.dumps(entry) + "\n")
        return reply

    def prefetch(self, jobs):
        """Ask every (gold_texts, pred_text) not in the cache yet, several at a time."""
        users = sorted({user_prompt(g, p) for g, p in jobs if g} - {e["user"] for e in self.cache.values()})
        if users:
            with ThreadPoolExecutor(self.workers) as pool:
                list(pool.map(self.ask, users))

    def verdict(self, gold_texts, pred_text):
        if not gold_texts:
            return None
        n = self.ask(user_prompt(gold_texts, pred_text)).get("gold")
        if not isinstance(n, int) or not 0 <= n <= len(gold_texts):
            raise LLMError(f"judge answered gold={n!r} for {len(gold_texts)} gold tasks: {pred_text!r}")
        return n - 1 if n else None

    def verdicts(self, gold_texts, pred_texts):
        self.prefetch([(gold_texts, p) for p in pred_texts])
        return [self.verdict(gold_texts, p) for p in pred_texts]
