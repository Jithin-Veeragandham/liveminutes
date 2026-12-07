"""Knowledge-base benchmark on the question sets in 5_data/qa/ (AMI + synthetic), and the confidence-score fit.

    python 6_evaluation/qa/kb_benchmark.py --split dev            # AMI dev + synthetic dev
    python 6_evaluation/qa/kb_benchmark.py --split test           # AMI eval + synthetic test (report once)
    python 6_evaluation/qa/kb_benchmark.py --fit                  # fit confidence on dev, check it on test

Each question is asked the day after its meeting, over the team's meetings up to that one (the series' a..d
meetings that exist by then): how the app is used, and it lets "last time" mean what it meant. A second scope,
"corpus", searches every meeting of the split. Gold = the chunks holding the answer's evidence lines.
Retrievers: bm25, hybrid, two_stage (the app's), two_stage_kw (two-stage with keywords only: the bridge image
without the embedding model). Results: printed, and saved to 6_evaluation/qa/results/kb_benchmark/.
"""
import argparse
import json
import os
import statistics
import sys
import time
from datetime import datetime, timedelta, timezone

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import run as R  # noqa: E402  (sets up every import path)

sys.path.insert(0, os.path.join(R.REPO, "4_qa", "answer"))
import confidence as C  # noqa: E402
from transcript import MeetingInput, Utterance  # noqa: E402
from two_stage import TwoStageRetriever  # noqa: E402

S = R.S
QA = os.path.join(R.REPO, "5_data", "qa")
SYN = os.path.join(R.REPO, "5_data", "synthetic", "data")
OUT_DIR = os.path.join(S.RESULTS_DIR, "kb_benchmark")
SPLITS = {"dev": {"ami": "dev", "synthetic": "dev"}, "test": {"ami": "eval", "synthetic": "test"}}
RETRIEVERS = ["bm25", "hybrid", "two_stage", "two_stage_kw"]
K = 10


def load(dataset, split):
    return [json.loads(l) for l in open(os.path.join(QA, dataset, f"{split}.jsonl"))]


# ---------------------------------------------------------------- synthetic index
def synthetic_meeting(mid, started):
    d = json.load(open(os.path.join(SYN, "raw", "meetings", f"{mid}.json")))
    name = {p["label"]: p["name"] for p in d["participants"]}
    utts = [Utterance(start=s["start"], end=s["end"], speaker=name.get(s["speaker"], s["speaker"]), text=s["text"],
                      uid=s["id"]) for s in d["segments"]]
    present = [p["name"] for p in d["participants"] if p["status"] == "present"]
    return MeetingInput(meeting_id=mid, started_at=started, utterances=utts, attendees=present,
                        title=f"{d['provenance']['product'].capitalize()}: {d['stage']} meeting",
                        source={"kind": "synthetic"})


def build_synthetic_index(meeting_ids, embedder, dates):
    key = R.short_hash({"synthetic": sorted(meeting_ids), "chunking": S.CHUNKING, "card": S.CARD,
                        "embedding": {k: v for k, v in S.EMBEDDING.items() if k not in ("device", "batch_size")},
                        "code": R.index_code_hash(), "loader": open(__file__).read().split("def build_synthetic_index")[0]})
    folder = os.path.join(R.CACHE_DIR, "synthetic_" + key)
    if os.path.exists(os.path.join(folder, "kb.json")):
        return R.MemoryStore.load(folder)
    store, summarize = R.MemoryStore(), R.textrank_summarizer(S.CARD["summary_words"])
    for m in sorted(meeting_ids):
        R.index_meeting(store, embedder, synthetic_meeting(m, dates[m]), summarize, S.CHUNKING, S.CARD)
    store.save(folder)
    return store


# ---------------------------------------------------------------- run
def make(name, store, embedder):
    if name == "two_stage_kw":
        r = TwoStageRetriever(store, None, S.RETRIEVAL)
        r.name = "two_stage_kw"
        return r
    return R.make_retrievers([name], store, embedder)[0]


def ask(r, q, scope, now):
    if r.name.startswith("two_stage"):
        return r.retrieve(q["question"], k=K, now=now, meeting_ids=scope)
    return r.retrieve(q["question"], k=K, meeting_ids=scope)


def score(res, gold):
    first = next((n for n, x in enumerate(res, 1) if x["chunk_id"] in gold), None)
    return {**{f"hit@{k}": float(first is not None and first <= k) for k in (1, 3, 5, 10)}, "mrr": 1 / first if first else 0.0}


def mean(rows):
    return {k: round(statistics.mean(r[k] for r in rows), 4) for k in rows[0]} if rows else {}


def prepare(dataset, split, embedder, data_hash):
    """The questions (with gold chunks), their meetings and dates, and the index: shared with answer_eval.py."""
    qs = load(dataset, split)
    meetings = sorted({q["meeting_id"] for q in qs} | {m for q in qs for m in series_of(q, dataset, split)})
    if dataset == "ami":
        dates = R.ami_qa.series_dates(meetings)
        store, _ = R.build_index(meetings, embedder, data_hash)
    else:
        base = datetime(2026, 3, 2, 15, 0, tzinfo=timezone.utc)
        series = sorted({m[:-1] for m in meetings})
        dates = {m: base + timedelta(weeks=series.index(m[:-1]), days=2 * "abcd".index(m[-1])) for m in meetings}
        store = build_synthetic_index(meetings, embedder, dates)
    by_meeting = {}
    for c in store.chunks():
        by_meeting.setdefault(c.meeting_id, []).append(c)
    key = "evidence_dialogue_acts" if dataset == "ami" else "evidence_segments"
    gold = {q["id"]: [c.chunk_id for c in by_meeting.get(q["meeting_id"], []) if set(q[key]) & set(c.utterance_uids)]
            for q in qs}
    qs = [q for q in qs if gold[q["id"]] and q["question"]]
    return qs, meetings, dates, store, gold


def team_scope(q, meetings, dates):
    """The team's meetings up to (and including) the question's meeting."""
    return [m for m in meetings if m[:-1] == q["meeting_id"][:-1] and dates[m] <= dates[q["meeting_id"]]]


def run_dataset(dataset, split, embedder, data_hash):
    qs, meetings, dates, store, gold = prepare(dataset, split, embedder, data_hash)
    out, conf_rows = {}, []
    for name in RETRIEVERS:
        r = make(name, store, embedder)
        for scope_name in ("team", "corpus"):
            rows, lat, groups = [], [], {}
            for q in qs:
                now = dates[q["meeting_id"]] + timedelta(days=1)
                scope = team_scope(q, meetings, dates) if scope_name == "team" else None
                t0 = time.perf_counter()
                res = ask(r, q, scope, now)
                lat.append((time.perf_counter() - t0) * 1000)
                row = score(res, set(gold[q["id"]]))
                rows.append(row)
                for g in q["b_slice"] or ["(not B)"]:
                    groups.setdefault("B:" + g, []).append(row)
                groups.setdefault("type:" + q.get("answer_type", q.get("section")), []).append(row)
                if name.startswith("two_stage") and scope_name == "team":
                    f = C.features(q["question"], res)
                    if f:
                        conf_rows.append({"id": q["id"], "dataset": dataset, "mode": "keywords" if name.endswith("kw") else "hybrid",
                                          "label": row["hit@3"], **{k: v for k, v in f.items() if not k.startswith("_")}})
            out[f"{name}/{scope_name}"] = {"n": len(rows), **mean(rows), "latency_p50_ms": round(statistics.median(lat), 1),
                                           "groups": {g: {"n": len(v), **mean(v)} for g, v in sorted(groups.items())}}
        print(f"  {dataset} {split} {name}: team hit@5 {out[name + '/team']['hit@5']:.3f}  corpus hit@5 "
              f"{out[name + '/corpus']['hit@5']:.3f}", flush=True)
    return {"n_questions": len(qs), "n_meetings": len(meetings), "results": out}, conf_rows


def series_of(q, dataset, split):
    return [q["series_id"] + x for x in "abcd"] if dataset == "synthetic" else \
        [m for m in R.ami_split.load_split()[split] if m[:-1] == q["series_id"]]


def table(res):
    lines = []
    for ds, d in res.items():
        lines.append(f"\n{ds} ({d['n_questions']} questions, {d['n_meetings']} meetings)")
        lines.append(f"{'retriever/scope':24s} {'hit@1':>6s} {'hit@3':>6s} {'hit@5':>6s} {'MRR':>6s} {'ms':>6s}")
        for name, m in d["results"].items():
            lines.append(f"{name:24s} {m['hit@1']:6.3f} {m['hit@3']:6.3f} {m['hit@5']:6.3f} {m['mrr']:6.3f} {m['latency_p50_ms']:6.1f}")
        m = d["results"]["two_stage/team"]["groups"]
        lines.append("two_stage/team by group: " + ", ".join(f"{g} {v['hit@3']:.2f} (n={v['n']})" for g, v in m.items()))
    return "\n".join(lines)


def calibration(model, rows, feats):
    import numpy as np
    p = np.array([C.probability(model, [r[k] for k in feats]) for r in rows])
    y = np.array([r["label"] for r in rows])
    order = np.argsort(p)
    ranks = np.empty(len(p))
    ranks[order] = np.arange(1, len(p) + 1)
    pos = y == 1
    auroc = (ranks[pos].sum() - pos.sum() * (pos.sum() + 1) / 2) / (pos.sum() * (~pos).sum()) if pos.any() and (~pos).any() else None
    bins = np.minimum((p * 10).astype(int), 9)
    ece = sum(abs(p[bins == b].mean() - y[bins == b].mean()) * (bins == b).sum() for b in range(10) if (bins == b).any()) / len(p)
    bands = {}
    for cut_hi, (cut, name) in zip([1.01] + [c for c, _ in C.BANDS[:-1]], C.BANDS):
        sel = (p >= cut) & (p < cut_hi)
        bands[name] = {"n": int(sel.sum()), "share": round(float(sel.mean()), 3),
                       "right_in_top3": round(float(y[sel].mean()), 3) if sel.any() else None}
    return {"n": len(rows), "base_rate": round(float(y.mean()), 3), "auroc": round(float(auroc), 3) if auroc is not None else None,
            "ece": round(float(ece), 3), "brier": round(float(((p - y) ** 2).mean()), 3), "bands": bands}


def main():
    p = argparse.ArgumentParser()
    p.add_argument("--split", choices=["dev", "test"], default="dev")
    p.add_argument("--fit", action="store_true", help="fit the confidence weights on dev, check them on test")
    a = p.parse_args()
    data_hash = R.fetch_data.fetch()
    embedder = R.Embedder(S.EMBEDDING)
    splits = ["dev", "test"] if a.fit else [a.split]
    conf, saved = {}, {}
    for split in splits:
        res = {}
        conf[split] = []
        for dataset, s in SPLITS[split].items():
            res[f"{dataset}/{s}"], rows = run_dataset(dataset, s, embedder, data_hash)
            conf[split] += rows
        print(table(res))
        saved[split] = res
    os.makedirs(OUT_DIR, exist_ok=True)
    stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    meta = {"commit": R.git("rev-parse", "HEAD"), "uncommitted_changes": bool(R.git("status", "--porcelain", "--", "4_qa", "6_evaluation/qa", "5_data/qa")),
            "data_hash": data_hash, "embedder": embedder.version, "retrieval": S.RETRIEVAL, "chunking": S.CHUNKING}
    for split, res in saved.items():
        path = os.path.join(OUT_DIR, f"{split}_{stamp}.json")
        json.dump({"split": split, **meta, "datasets": res}, open(path, "w"), indent=1)
        print(f"saved {os.path.relpath(path, R.REPO)}")
    if a.fit:
        weights = {"fitted_on": "dev splits of 5_data/qa (AMI dev + synthetic dev)", "label": "a right moment in the top 3",
                   "bands": C.BANDS, **meta}
        for mode, feats in C.FEATURES.items():
            dev = [r for r in conf["dev"] if r["mode"] == mode]
            test = [r for r in conf["test"] if r["mode"] == mode]
            model = C.fit([[r[k] for k in feats] for r in dev], [r["label"] for r in dev])
            weights[mode] = {"features": feats, "model": model, "dev": calibration(model, dev, feats),
                             "test": calibration(model, test, feats)}
            print(f"\nconfidence ({mode}): test {weights[mode]['test']}")
        json.dump(weights, open(C.WEIGHTS_FILE, "w"), indent=1)
        print(f"saved {os.path.relpath(C.WEIGHTS_FILE, R.REPO)}")


if __name__ == "__main__":
    main()
