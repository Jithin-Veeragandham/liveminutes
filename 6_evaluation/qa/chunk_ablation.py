"""Chunk-size ablation: are bigger chunks (2 or 4 minutes) better to retrieve than ~1-minute chunks?

    python 6_evaluation/qa/chunk_ablation.py --split dev      # decide here
    python 6_evaluation/qa/chunk_ablation.py --split eval     # report once, after deciding on dev

Variants (everything else as in qa_settings.py):
  30s, 60s (current), 120s, 180s, 240s   window_seconds; max_words scaled with the window (220 per minute),
                                          so the word cap never cuts a window short and only the window changes
  60s+nbrs                                retrieve 60 s chunks, then hand back each hit with the chunk before and
                                          after it (~3 min to read): "small to search, big to read"

Bigger chunks make hit@k easier for a trivial reason: each result simply covers more of the meeting. So the
script also reports metrics that charge for the reading:
  words@hit     words a reader (or the answer LLM) must read, top down, to reach the first right chunk
                (median over questions where it is in the top 10)
  hit@Nw        the right moment is inside the first N words of results (whole chunks only, as an LLM prompt
                would get them): N = 500, 1000, 2000 words, i.e. a fixed context budget
  trunc         share of chunks longer than bge-small's 512-token input: the vector side only sees their start
  chance@1/@5   what a random ranking would score (fewer, bigger chunks make lucky hits likelier)
Two scopes per run: the whole split (20 meetings) and the asking team's own 4 meetings (how it will be used).
Results: printed, and saved to 6_evaluation/qa/results/chunk_ablation/<split>_<time>.json.
"""
import argparse
import json
import math
import os
import statistics
import sys
import time
from datetime import datetime, timezone

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import run as R  # noqa: E402  (sets up every import path)

S = R.S
WINDOWS = [30, 60, 120, 180, 240]
BUDGETS = [500, 1000, 2000]
RETRIEVERS = ["bm25", "vector", "hybrid", "two_stage"]
OUT_DIR = os.path.join(S.RESULTS_DIR, "chunk_ablation")


def chunking_for(window):
    base = S.CHUNKING
    return {**base, "window_seconds": window,
            "max_words": round(base["max_words"] * window / base["window_seconds"])}


def words(c):
    return len(c.text.split())


def expand(store, ranked):
    """60s+nbrs: each hit becomes [before, hit, after] (deduplicated, rank order kept) -> list of lists of ids."""
    seen, out = set(), []
    for cid in ranked:
        mid, ordinal = cid.rsplit("#", 1)
        group = []
        for o in (int(ordinal) - 1, int(ordinal), int(ordinal) + 1):
            nid = f"{mid}#{o:04d}"
            try:
                store.chunk(nid)
            except KeyError:
                continue
            if nid not in seen:
                seen.add(nid)
                group.append(nid)
        if group:
            out.append(group)
    return out


def chance(n, g, k):
    """P(a random ranking of n chunks puts at least one of g gold chunks in its top k)."""
    k = min(k, n)
    return 1 - math.comb(n - g, k) / math.comb(n, k)


def score(groups, gold, size, n_scope):
    """groups: results in rank order, each a list of chunk ids (one id, or a hit with its neighbours)."""
    gold = set(gold)
    first = next((r for r, g in enumerate(groups, 1) if gold & set(g)), None)
    row = {f"hit@{k}": float(first is not None and first <= k) for k in (1, 3, 5, 10)}
    row["mrr"] = 1 / first if first else 0.0
    read, words_at_hit = 0, None
    budget_hit = {b: 0.0 for b in BUDGETS}
    for g in groups:
        n = sum(size[c] for c in g)
        found = bool(gold & set(g))
        for b in BUDGETS:
            if found and read + n <= b:
                budget_hit[b] = max(budget_hit[b], 1.0)
        read += n
        if found and words_at_hit is None:
            words_at_hit = read
    row.update({f"hit@{b}w": v for b, v in budget_hit.items()})
    row["words@hit"] = words_at_hit
    row["chance@1"], row["chance@5"] = chance(n_scope, len(gold), 1), chance(n_scope, len(gold), 5)
    return row


def summarize(rows):
    keys = [k for k in rows[0] if k != "words@hit"]
    out = {k: round(sum(r[k] for r in rows) / len(rows), 4) for k in keys}
    w = [r["words@hit"] for r in rows if r["words@hit"] is not None]
    out["words@hit_median"] = statistics.median(w) if w else None
    return out


def run_variant(name, window, neighbours, split_meetings, embedder, data_hash, zip_path):
    S.CHUNKING = chunking_for(window)
    store, key = R.build_index(split_meetings, embedder, data_hash)
    chunks = store.chunks()
    size = {c.chunk_id: words(c) for c in chunks}
    tok = embedder.tokenizer
    n_tokens = [len(tok(c.embed_text, add_special_tokens=True)["input_ids"]) for c in chunks]
    by_meeting = {}
    for c in chunks:
        by_meeting.setdefault(c.meeting_id, []).append(c)
    queries = R.ami_qa.load_queries(split_meetings, zip_path)
    gold = {q.query_id: R.ami_qa.gold_chunks(q, by_meeting) for q in queries}
    queries = [q for q in queries if gold[q.query_id]]
    info = {"variant": name, "chunking": S.CHUNKING, "neighbours": neighbours, "index_key": key,
            "chunks": len(chunks), "words_per_chunk_mean": round(statistics.mean(size.values()), 1),
            "words_per_read_unit_mean": None, "seconds_per_chunk_mean":
                round(statistics.mean(c.end - c.start for c in chunks), 1),
            "embed_truncated": round(sum(t > S.EMBEDDING["max_length"] for t in n_tokens) / len(n_tokens), 4),
            "n_queries": len(queries),
            "gold_chunks_per_query": round(statistics.mean(len(gold[q.query_id]) for q in queries), 2),
            "results": {}}
    unit_words = []
    for scope in ["corpus", "team"]:
        scope_of = ((lambda q: [m for m in split_meetings if m[:-1] == q.meeting_id[:-1]]) if scope == "team"
                    else (lambda q: None))
        info["results"][scope] = {}
        for r in R.make_retrievers(RETRIEVERS, store, embedder):
            r.retrieve(queries[0].text, k=R.K)   # warm-up
            rows, lat = [], []
            for q in queries:
                t0 = time.perf_counter()
                res = r.retrieve(q.text, k=R.K, meeting_ids=scope_of(q))
                lat.append((time.perf_counter() - t0) * 1000)
                ids = [x["chunk_id"] for x in res]
                groups = expand(store, ids) if neighbours else [[c] for c in ids]
                if scope == "corpus" and r.name == "hybrid":
                    unit_words += [sum(size[c] for c in g) for g in groups[:1]]
                scope_ids = scope_of(q)
                n_scope = len(chunks) if scope_ids is None else sum(len(by_meeting.get(m, [])) for m in scope_ids)
                rows.append(score(groups, gold[q.query_id], size, n_scope))
            m = summarize(rows)
            m["latency_p50_ms"] = round(R.qa_metrics.percentile(lat, 50), 1)
            info["results"][scope][r.name] = m
    info["words_per_read_unit_mean"] = round(statistics.mean(unit_words), 1)
    return info


def table(results, scope, retriever):
    head = (f"{'variant':10s} {'chunks':>6s} {'words':>6s} {'trunc':>6s}  {'hit@1':>6s} {'hit@5':>6s} {'MRR':>6s}  "
            f"{'@500w':>6s} {'@1000w':>6s} {'@2000w':>6s} {'words@hit':>9s} {'ms':>5s}  {'chance@1':>8s} {'chance@5':>8s}")
    lines = [f"\n[{scope}] {retriever}", head]
    for v in results:
        m = v["results"][scope][retriever]
        lines.append(f"{v['variant']:10s} {v['chunks']:6d} {v['words_per_read_unit_mean']:6.0f} "
                     f"{v['embed_truncated']:6.1%}  {m['hit@1']:6.3f} {m['hit@5']:6.3f} {m['mrr']:6.3f}  "
                     f"{m['hit@500w']:6.3f} {m['hit@1000w']:7.3f} {m['hit@2000w']:7.3f} "
                     f"{m['words@hit_median'] or 0:9.0f} {m['latency_p50_ms']:5.1f}  {m['chance@1']:8.3f} {m['chance@5']:8.3f}")
    return "\n".join(lines)


def main():
    p = argparse.ArgumentParser()
    p.add_argument("--split", choices=["smoke", "dev", "eval"], default="dev")
    a = p.parse_args()
    data_hash = R.fetch_data.fetch()
    split = R.ami_split.load_split()
    split["smoke"] = list(R.ami_settings.SMOKE_MEETINGS)
    meetings = split[a.split]
    zip_path = os.path.join(R.ami_settings.RAW_DIR, R.fetch_data.load_manifest()["file"])
    embedder = R.Embedder(S.EMBEDDING)
    base = dict(S.CHUNKING)
    variants = [(f"{w}s", w, False) for w in WINDOWS] + [("60s+nbrs", 60, True)]
    results = []
    try:
        for name, window, nb in variants:
            print(f"--- {name}", flush=True)
            results.append(run_variant(name, window, nb, meetings, embedder, data_hash, zip_path))
    finally:
        S.CHUNKING = base
    for scope in ["team", "corpus"]:
        for r in ["two_stage", "hybrid", "bm25", "vector"]:
            print(table(results, scope, r))
    print("\nwords = mean words per returned result (chunk, or chunk + neighbours); trunc = chunks over 512 tokens;"
          "\n@Nw = right moment within the first N words of results; words@hit = median words read to reach it")
    os.makedirs(OUT_DIR, exist_ok=True)
    stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    path = os.path.join(OUT_DIR, f"{a.split}_{stamp}.json")
    with open(path, "w") as f:
        json.dump({"split": a.split, "commit": R.git("rev-parse", "HEAD"),
                   "uncommitted_changes": bool(R.git("status", "--porcelain", "--", "4_qa", "6_evaluation/qa")),
                   "data_hash": data_hash, "embedder": embedder.version, "retrieval": S.RETRIEVAL,
                   "variants": results}, f, indent=1)
    print(f"\nsaved {os.path.relpath(path, R.REPO)}")


if __name__ == "__main__":
    main()
