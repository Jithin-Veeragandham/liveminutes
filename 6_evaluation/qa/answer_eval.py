"""Two metrics per question: did search find the right moment (hit@3 / hit@5), and is the answer correct (1 or 0).

    python 6_evaluation/qa/answer_eval.py --split dev --limit 40           # a cheap first look
    python 6_evaluation/qa/answer_eval.py --split test                      # report (every question)
    python 6_evaluation/qa/answer_eval.py --answer-provider groq --answer-model qwen/qwen3.8-27b \\
                                          --judge-provider groq --judge-model openai/gpt-oss-120b

Flow for each question in 5_data/qa (AMI + synthetic), asked the day after its meeting over the team's meetings:
  1. two-stage retrieval -> top 10 moments. hit@3 / hit@5 = a moment holding the answer is in the first 3 / 5.
  2. answers: "extractive" (what the app shows without an LLM: the best matching line of the top moment) and
     "llm" (the answer LLM reads the top 5 moments and writes an answer with citations, 4_qa/answer/llm_answer.py).
  3. answer accuracy: an LLM judge compares each answer with the dataset's known answer and says correct (1) or
     wrong (0). Correct = states the reference's key fact (decision, number, date, person, outcome) without
     contradicting it. "I don't know" counts as wrong. The judge never sees the sources, only the reference.
Use a different (ideally stronger) model as judge than as answerer, so it doesn't grade its own style.
Every LLM call is cached (results/answer_eval/llm_cache.jsonl), so a re-run costs nothing.
"""
import argparse
import hashlib
import json
import os
import statistics
import sys
import threading
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import kb_benchmark as KB  # noqa: E402  (sets up every import path)

R, S = KB.R, KB.S
sys.path.insert(0, os.path.join(R.REPO, "2_summarization"))
from compose_answer import compose  # noqa: E402
from llm import providers  # noqa: E402
from llm_answer import LLMAnswerer  # noqa: E402

OUT_DIR = os.path.join(S.RESULTS_DIR, "answer_eval")
ROLES = {"PM": "project manager", "ME": "marketing expert", "UI": "user interface designer", "ID": "industrial designer"}
CACHE = os.path.join(OUT_DIR, "llm_cache.jsonl")

JUDGE_SYSTEM = """You grade answers to questions about a team's meetings.
You get the question, the REFERENCE answer (known to be correct) and a CANDIDATE answer.
correct = true only if the candidate states the reference's key fact correctly: the same decision, number, date, \
person, owner or outcome. Different wording is fine. Extra details are fine unless they contradict the reference.
correct = false if the candidate contradicts the reference, misses its key fact, only quotes something related \
without answering, or says it doesn't know.
If the reference says something was proposed but NOT agreed, a candidate that presents it as decided is wrong.
People: the reference often names a role ("the marketing expert") where the candidate names the person. Use the \
PEOPLE list to match names to roles; the right person by name is correct.
Vague references: some references are general summary sentences ("X presented the components"). A candidate that \
gives a more specific account of that same thing, without contradicting it, is correct. If the question asks for \
two or more things and the candidate leaves out or gets one wrong, it is wrong."""
JUDGE_SCHEMA = {"type": "object", "additionalProperties": False, "required": ["correct", "reason"],
                "properties": {"correct": {"type": "boolean"}, "reason": {"type": "string"}}}


class Cached:
    """A provider wrapper that remembers every reply on disk, keyed by model + prompt."""
    _lock = threading.Lock()

    def __init__(self, provider):
        self.p, self.name, self.model = provider, provider.name, provider.model
        self.memory = {}
        if os.path.exists(CACHE):
            for line in open(CACHE):
                row = json.loads(line)
                self.memory[row["key"]] = row["reply"]

    def generate_json(self, system, user, schema, max_tokens):
        key = hashlib.sha256(json.dumps([self.name, self.model, system, user, schema]).encode()).hexdigest()
        if key in self.memory:
            return self.memory[key]
        reply = self.p.generate_json(system, user, schema, max_tokens)
        with self._lock:
            self.memory[key] = reply
            with open(CACHE, "a") as f:
                f.write(json.dumps({"key": key, "model": f"{self.name}:{self.model}", "reply": reply}) + "\n")
        return reply


def judge(provider, q, answer, people=""):
    user = (f"PEOPLE: {people or 'not given'}\nQuestion: {q['question']}\nREFERENCE answer: {q['answer']}\n"
            f"CANDIDATE answer: {answer}")
    out = provider.generate_json(JUDGE_SYSTEM, user, JUDGE_SCHEMA, 400)
    return {"correct": bool(out.get("correct")), "reason": str(out.get("reason", ""))[:300]}


def mean(xs):
    xs = list(xs)
    return round(statistics.mean(xs), 4) if xs else None


def summarize(rows):
    out = {"n": len(rows), "hit@3": mean(r["hit@3"] for r in rows), "hit@5": mean(r["hit@5"] for r in rows)}
    for a in ("extractive", "llm"):
        if any(a in r["answers"] for r in rows):
            got = [r for r in rows if a in r["answers"]]
            out[f"accuracy_{a}"] = mean(r["answers"][a]["correct"] for r in got)
            out[f"accuracy_{a}_when_hit@5"] = mean(r["answers"][a]["correct"] for r in got if r["hit@5"])
            out[f"accuracy_{a}_when_miss@5"] = mean(r["answers"][a]["correct"] for r in got if not r["hit@5"])
    llm = [r for r in rows if "llm" in r["answers"]]
    if llm:
        out["llm_said_not_in_minutes"] = mean(not r["answers"]["llm"]["answerable"] for r in llm)
    return out


def main():
    p = argparse.ArgumentParser()
    p.add_argument("--split", choices=["dev", "test"], default="dev")
    p.add_argument("--limit", type=int, default=0, help="per dataset: every n-th question so that about this many are asked")
    p.add_argument("--answer-provider", default="groq")
    p.add_argument("--answer-model", default="qwen/qwen3.8-27b")
    p.add_argument("--judge-provider", default="groq")
    p.add_argument("--judge-model", default="openai/gpt-oss-120b")
    p.add_argument("--workers", type=int, default=4)
    a = p.parse_args()
    os.makedirs(OUT_DIR, exist_ok=True)
    answerer = LLMAnswerer(Cached(providers.make_provider({"provider": a.answer_provider, "model": a.answer_model})))
    judge_llm = Cached(providers.make_provider({"provider": a.judge_provider, "model": a.judge_model}))
    data_hash = R.fetch_data.fetch()
    embedder = R.Embedder(S.EMBEDDING)
    report, all_rows = {}, []
    for dataset, split in KB.SPLITS[a.split].items():
        qs, meetings, dates, store, gold = KB.prepare(dataset, split, embedder, data_hash)
        if a.limit and len(qs) > a.limit:
            step = len(qs) / a.limit
            qs = [qs[int(i * step)] for i in range(a.limit)]
        retriever = KB.make("two_stage", store, embedder)
        people = {}
        for m in meetings:
            if dataset == "synthetic":
                j = json.load(open(os.path.join(KB.SYN, "raw", "meetings", f"{m}.json")))
                people[m] = ", ".join(f"{p['name']} = {ROLES[p['role']]}{' (absent)' if p['status'] != 'present' else ''}"
                                      for p in j["participants"])
            else:
                people[m] = "speakers are named by role: Project Manager, Marketing Expert, User Interface designer, Industrial Designer"
        meta = {m.meeting_id: {"title": m.title or m.meeting_id, "date": m.started_at.strftime("%Y-%m-%d"),
                               "label": f"{m.started_at:%b} {m.started_at.day}"} for m in store.meetings()}

        def retrieve(q):
            res = KB.ask(retriever, q, KB.team_scope(q, meetings, dates), dates[q["meeting_id"]] + timedelta(days=1))
            g = set(gold[q["id"]])
            first = next((n for n, x in enumerate(res, 1) if x["chunk_id"] in g), None)
            row = {"id": q["id"], "dataset": dataset, "question": q["question"], "reference": q["answer"],
                   "b_slice": q["b_slice"], "type": q.get("answer_type", q.get("section")),
                   "first_right_rank": first, "hit@3": float(bool(first and first <= 3)),
                   "hit@5": float(bool(first and first <= 5)), "answers": {},
                   "extractive": compose(q["question"], res, meta, {}, None)["answer"]}
            return q, res, row

        def answer_and_judge(item):
            q, res, row = item
            ext = row.pop("extractive")
            try:
                row["answers"]["extractive"] = {"answer": ext, **judge(judge_llm, q, ext, people[q["meeting_id"]])}
                llm = answerer.answer(q["question"], res, meta, {})
                row["answers"]["llm"] = {**llm, **judge(judge_llm, q, llm["answer"], people[q["meeting_id"]])}
            except providers.LLMError as e:
                row["error"] = str(e)[:200]
            return row

        retrieved = [retrieve(q) for q in qs]               # the retriever isn't thread-safe: one at a time
        with ThreadPoolExecutor(a.workers) as pool:         # the LLM calls (the slow part) in parallel
            rows = list(pool.map(answer_and_judge, retrieved))
        all_rows += rows
        groups = {"all": rows}
        for r in rows:
            for g in r["b_slice"]:
                groups.setdefault("B:" + g, []).append(r)
        report[f"{dataset}/{split}"] = {g: summarize(v) for g, v in groups.items()}
        s = report[f"{dataset}/{split}"]["all"]
        print(f"{dataset}/{split}: {s['n']} questions | hit@3 {s['hit@3']:.3f} hit@5 {s['hit@5']:.3f} | "
              f"answer accuracy: extractive {s.get('accuracy_extractive')}, LLM {s.get('accuracy_llm')} "
              f"(when hit@5 {s.get('accuracy_llm_when_hit@5')}, when miss {s.get('accuracy_llm_when_miss@5')})", flush=True)
    stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    path = os.path.join(OUT_DIR, f"{a.split}_{stamp}.json")
    json.dump({"split": a.split, "limit": a.limit, "commit": R.git("rev-parse", "HEAD"),
               "answer_model": answerer.version, "judge_model": f"{judge_llm.name}:{judge_llm.model}",
               "report": report, "rows": all_rows}, open(path, "w"), indent=1)
    print(f"saved {os.path.relpath(path, R.REPO)}")


if __name__ == "__main__":
    main()
