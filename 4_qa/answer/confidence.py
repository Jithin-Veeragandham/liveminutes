"""Confidence score for an answer: the estimated chance that the cited moments (the top 3 results) contain the
answer, from signals the search already has. No LLM, a few microseconds.

Features (all from the two-stage results, see two_stage.signals):
  coverage      share of the question's content words found in the top 3 moments
  top_bm25      keyword score of the best moment, log(1 + BM25)
  second_share  fused score of result 2 / result 1 (near 1 = a close call between moments)
  same_meeting  share of the top 3 from the best moment's meeting (the search agrees on where)
  top_cosine    meaning similarity of the best moment (hybrid mode only)
  agree         the best moment is in the top 3 of BOTH keyword and meaning search (hybrid mode only)
A logistic regression turns them into a probability. Its weights are fitted on the dev splits of the
knowledge-base question sets (5_data/qa/, AMI + synthetic) by 6_evaluation/qa/kb_benchmark.py --fit, and checked
on the test splits (calibration: confidence_weights.json "test"). Two weight sets: hybrid (with the embedding
model) and keywords (BM25 only, e.g. the bridge image without torch).
"""
import json
import math
import os

from text import content_words

HERE = os.path.dirname(os.path.abspath(__file__))
WEIGHTS_FILE = os.path.join(HERE, "confidence_weights.json")
FEATURES = {"hybrid": ["coverage", "top_bm25", "second_share", "same_meeting", "top_cosine", "agree"],
            "keywords": ["coverage", "top_bm25", "second_share", "same_meeting"]}
TOP = 3
# Labels shown to people. Thresholds are on the calibrated probability.
BANDS = [(0.7, "high"), (0.4, "medium"), (0.0, "low")]


def features(question, results):
    """Feature dict for one answer (results = the retriever's list, best first, with "signals")."""
    top = results[:TOP]
    if not top:
        return None
    asked = set(content_words(question))
    found = set()
    for r in top:
        found |= asked & set(content_words(r["text"]))
    s0 = top[0]["signals"]
    return {
        "coverage": len(found) / len(asked) if asked else 0.0,
        "top_bm25": math.log1p(max(0.0, s0["bm25"])),
        "second_share": top[1]["signals"]["share_of_best"] if len(top) > 1 else 0.0,
        "same_meeting": sum(r["meeting_id"] == top[0]["meeting_id"] for r in top) / len(top),
        "top_cosine": s0["cosine"] if s0["cosine"] is not None else 0.0,
        "agree": float((s0["bm25_rank"] or 99) <= 3 and (s0["vector_rank"] or 99) <= 3),
        "_vector_on": s0.get("vector_on", False),
    }


def fit(X, y, l2=1.0, iters=50):
    """Logistic regression by Newton's method on standardized features. X: list of lists, y: 0/1."""
    import numpy as np
    X, y = np.asarray(X, dtype=float), np.asarray(y, dtype=float)
    mean, std = X.mean(0), X.std(0) + 1e-9
    Z = np.hstack([np.ones((len(X), 1)), (X - mean) / std])
    w = np.zeros(Z.shape[1])
    reg = np.eye(len(w)) * l2
    reg[0, 0] = 0.0                                   # no penalty on the intercept
    for _ in range(iters):
        p = 1 / (1 + np.exp(-Z @ w))
        grad = Z.T @ (p - y) + reg @ w
        hess = (Z * (p * (1 - p))[:, None]).T @ Z + reg
        step = np.linalg.solve(hess, grad)
        w -= step
        if np.abs(step).max() < 1e-8:
            break
    return {"intercept": float(w[0]), "coef": [float(c) for c in w[1:]], "mean": mean.tolist(), "std": std.tolist()}


def probability(model, x):
    z = model["intercept"] + sum(c * (v - m) / s for c, v, m, s in zip(model["coef"], x, model["mean"], model["std"]))
    return 1 / (1 + math.exp(-max(-30.0, min(30.0, z))))


def band(p):
    return next(name for cut, name in BANDS if p >= cut)


class Confidence:
    def __init__(self, path=WEIGHTS_FILE):
        self.weights = json.load(open(path)) if os.path.exists(path) else None

    def score(self, question, results):
        """{"score": 0-1, "label": high|medium|low, "mode": hybrid|keywords, "features": {...}} or None."""
        f = features(question, results)
        if f is None:
            return None
        mode = "hybrid" if f.pop("_vector_on") else "keywords"
        x = [f[k] for k in FEATURES[mode]]
        if self.weights and mode in self.weights:
            p = probability(self.weights[mode]["model"], x)
        else:     # not fitted yet: a plain average of the bounded signals (never claims "high" on its own)
            p = min(0.69, 0.5 * f["coverage"] + 0.3 * f["same_meeting"] + 0.2 * (1 - f["second_share"]))
        return {"score": round(p, 3), "label": band(p), "mode": mode, "features": {k: round(f[k], 3) for k in FEATURES[mode]}}
