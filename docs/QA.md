# 4. Q&A knowledge base (Feature 3): reference

Ask a question during a meeting; get the moments from past meetings that answer it, with meeting and `[mm:ss]` citations. The answer LLM writes the answer from those moments (section 4.9); without it, the best line is quoted. In the meeting app people rate each answer 👍 / 👎 (section 4.6).

## 4.1 Architecture: two-stage hybrid retrieval

```
meeting ends   transcript -> ~60 s chunks (+ header: meeting, date, speakers)
                          -> decisions / action items (rule-based, linked to their chunk)
                          -> meeting card (title, date, attendees, topics, TextRank summary, items)
                          -> embed (bge-small) -> store (Postgres + pgvector, or in-memory)

question       understand: dates ("last week"), people ("with Priya"), "last time"   (query.py, no LLM)
               candidates: meetings passing the date/people filters (relaxed if none pass)
               stage 1: rank meetings (best chunk + card + recency)
               stage 2: hybrid search (BM25 + vector, RRF) in the top meetings
               final: RRF of stage 2 + search over all candidates (+ same with live-meeting context)
```

The boost for chunks inside the stage-1 meetings is on **only when the question names a meeting** ("last time"). On AMI dev, boosting by content alone never beat plain hybrid search (`6_evaluation/qa/tune.py`), so with no such signal two-stage reduces to filtered hybrid search.

| File | What |
|---|---|
| `4_qa/qa_settings.py` | Every setting (chunking, model + pinned revision, retrieval weights) |
| `4_qa/knowledge/` | `transcript.py` (reads `[mm:ss] Name: text`), `chunking.py`, `items.py`, `cards.py`, `embed.py`, `store.py` (PgStore, MemoryStore), `indexer.py` |
| `4_qa/retrieval/bm25/`, `vector/` | BM25, vector, hybrid (flat) retrievers |
| `4_qa/retrieval/two_stage/` | `query.py` (dates, people, recency), `two_stage.py` |
| `4_qa/answer/` | `compose_answer.py` (citations, extractive answer), `confidence.py` (confidence score), `llm_answer.py` (the answer LLM, section 4.9) |
| `4_qa/service.py` | The knowledge base inside the bridge: approval hooks, sync, `ask()` (section 4.6) |
| `4_qa/demo/` | `build_demo_seed.py` builds `synthetic_demo.json`, the 20 synthetic demo meetings (section 4.6) |
| `4_qa/index_meeting.py`, `4_qa/ask.py` | CLIs: add a session folder; ask a question |
| `6_evaluation/qa/` | AMI benchmark (`ami_qa.py`, `run.py`), metrics, dev tuning (`tune.py`), results log |
| `4_qa/tests/` | 110 tests (`test_llm_answer.py`: the answer LLM with a fake provider); `fixtures/scenarios.json` = 7 hand-written meetings + 16 labelled questions |

## 4.2 Commands (repo root)

```bash
.venv/bin/python -m pytest 4_qa/tests -m "not model"          # fast tests, ~2 s
LIVEMINUTES_TEST_DB_URL=postgresql://... .venv/bin/python -m pytest 4_qa/tests   # all, incl. pgvector (DROPS its tables: use a throwaway DB)
.venv/bin/python 6_evaluation/qa/run.py --split eval           # AMI benchmark (add --scope team, --corpus all)
.venv/bin/python 6_evaluation/qa/tune.py                       # choose weights on dev only
.venv/bin/python 6_evaluation/qa/chunk_ablation.py --split dev  # chunk sizes 30-240 s (section 4.5)
.venv/bin/python 4_qa/index_meeting.py 1_ingestion/sessions/<bot_id> --title "Weekly"
.venv/bin/python 4_qa/ask.py "what did we decide about pricing last week?"
```

Postgres: set `LIVEMINUTES_DB_URL` (Postgres 16+ with pgvector; macOS: `brew install postgresql@18 pgvector`). Without it, the CLIs use `4_qa/kb_local/` (gitignored).

## 4.3 AMI benchmark

AMI's human summaries (abstract / decisions / actions / problems) are linked sentence by sentence to the dialogue acts they were written from (`extractive/*.summlink.xml`, read straight from the hash-checked zip). Each linked sentence is a query; gold = the chunk(s) containing those dialogue acts. **Leakage:** nothing human-written goes in the index (cards use our TextRank summary). The stage-2, item, top-meetings and card weights were tuned on dev (`tune.py`); the rest (recency, "last time" boost, live context, BM25:vector 1:1, RRF k, chunk sizes) are hand-set. Eval was run once. **Caveat:** queries are declarative summary sentences, not live questions, and never mention dates or people, so AMI can't test stage 1's filters. The scenario tests cover those.

## 4.4 Results (eval split, 332 queries, k = 10)

Re-run on 2026-12-05 after BM25 switched to Lucene's IDF (section 4.8). Runs: `6_evaluation/qa/results/results_log.jsonl` (`20261206T0133*`, `20261206T013700Z`). The earlier numbers, with rank-bm25's IDF, are in brackets: the new IDF costs up to 2 points here, the price of never scoring 0 in a small knowledge base.

| Setting | Retriever | hit@1 | hit@5 | hit@10 | MRR | search p50 |
|---|---|---|---|---|---|---|
| 20 eval meetings | BM25 | 0.304 | **0.563** [0.581] | 0.678 | **0.417** | 0.4 ms |
| | vector | 0.172 | 0.380 | 0.479 | 0.263 | 12 ms |
| | hybrid | 0.250 | 0.485 [0.500] | 0.618 | 0.359 | 13 ms |
| | two-stage | 0.244 | 0.479 [0.494] | 0.611 | 0.353 | 13 ms |
| Team's own 4 meetings (`--scope team`) | BM25 | 0.506 | 0.759 [0.765] | 0.876 | 0.621 | 0.4 ms |
| | hybrid | 0.449 | **0.786** [0.789] | 0.876 | 0.589 | 12 ms |
| | two-stage | 0.446 | **0.783** [0.789] | 0.876 | 0.587 | 13 ms |
| All 138 meetings (`--corpus all`) | BM25 | 0.181 | **0.364** [0.380] | 0.452 | 0.258 | 2 ms |
| | hybrid | 0.145 | 0.307 [0.298] | 0.389 | 0.211 | 23 ms |
| | two-stage | 0.139 | 0.301 [0.292] | 0.383 | 0.205 | 34 ms |

**Scenario tests** (7 meetings, 16 questions about facts, dates, people, "last time" and live context): gold in top 3 for **16/16** with two-stage vs 15/16 with flat hybrid, on both stores (two-stage top 1: 12/16). These questions were written by Claude and are not human-reviewed; treat them as tests, not a benchmark.

Findings:
- Most AMI misses are another team's meeting (all teams design the same remote). Scoping to the team's own meetings is the largest gain (+29 points of hit@5).
- The small embedding model is weak on AMI decisions/actions (third-person summaries vs casual speech), so BM25 ties or beats hybrid.
- Picking meetings by content alone does not help; dates, people, recency and live context do (scenario tests).

## 4.5 Chunk-size ablation (are 2- or 4-minute chunks better?)

`6_evaluation/qa/chunk_ablation.py` re-indexes AMI with 30 / 60 / 120 / 180 / 240 s windows (word cap scaled with the window, so only the window changes), plus `60s+nbrs`: retrieve 60 s chunks, hand back each hit with the chunk before and after. Same questions for every variant (dev 347, eval 332). Results: `6_evaluation/qa/results/chunk_ablation/`.

Bigger chunks make hit@k easier for a trivial reason (each result covers more of the meeting; see chance@5), so the decision metric was fixed **before** running: on dev, team scope, two-stage, the highest **hit@1000w** (right moment inside the first 1,000 words of results, whole chunks, about what the answer LLM reads), ties to the smaller chunk.

Two-stage, team's own meetings:

| | 30 s | **60 s (current)** | 120 s | 180 s | 240 s | 60 s + neighbours |
|---|---|---|---|---|---|---|
| words per result | 110 | 205 | 400 | 590 | 780 | 600 |
| chunks over bge's 512 tokens | 0% | 11-14% | 84-89% | 95% | 96% | 11-14% |
| hit@1 dev / eval | 0.369 / 0.419 | 0.395 / 0.461 | 0.386 / 0.398 | 0.349 / 0.352 | 0.346 / 0.358 | **0.432 / 0.506** |
| hit@5 dev / eval | 0.666 / 0.723 | 0.749 / 0.789 | 0.732 / 0.741 | 0.706 / 0.720 | 0.726 / 0.750 | **0.807 / 0.837** |
| hit@1000w dev / eval | **0.755 / 0.777** | 0.703 / 0.732 | 0.533 / 0.533 | 0.375 / 0.392 | 0.317 / 0.343 | 0.461 / 0.533 |
| median words read to the answer, dev / eval | **190 / 151** | 344 / 286 | 750 / 674 | 1234 / 1160 | 1650 / 1649 | 885 / 762 |
| chance@5 (random ranking), eval | 0.078 | 0.105 | 0.147 | 0.184 | 0.221 | 0.105 |

Findings:
- **Bigger chunks (2-4 min) do not help.** For two-stage and hybrid, hit@1 and hit@5 drop from 60 s to 120-240 s on both splits, and the answer costs 2-6x more reading. Two causes: almost every 2-4 min chunk is longer than bge-small's 512-token input, so the vector side only sees roughly its first 350-400 words; and one vector for 4 minutes of talk blurs several topics together.
- BM25 alone does gain hit@k with bigger chunks (eval hit@5 0.765 to 0.849 at 240 s): a long chunk contains more of the question's words. It still loses on the reading budget (hit@1000w 0.753 to 0.503).
- **30 s wins the pre-set rule** (hit@1000w +5 points on both splits; half the reading) but loses 4-7 points of hit@1 and hit@5. **60 s + neighbours** has the best hit@k of all (eval hit@5 0.837) at 3x the reading. The default stays 60 s until we choose: 30 s if the answer LLM's context is tight, 60 s + neighbours if it is not.

## 4.6 In the meeting app: approved minutes only

The bridge runs the knowledge base in-process (`1_ingestion/ui/knowledge.py` → `4_qa/service.py`; in the Docker image `qa/`). It is fed only by the approval hooks (docs/INTEGRATION.md section 4):

| Event in the app | What the knowledge base does |
|---|---|
| The approval closes with at least one approval: everyone approved, the 7-day edit window ended, or the organizer closed it (after the meeting) | `minutes_approved` → `sync(meeting)`: index the approved record (transcript, approved summary and action items) |
| Someone withdraws after the close (it reopens), edits, and it closes again | removed on the withdrawal; the newer approval (later `approved_ms`) is indexed whole on the next close |
| Withdrawn after the close, or someone said no (meeting deleted) | `minutes_unapproved` → `sync(meeting)`: removed. A close with nobody's approval fires nothing and stores nothing |
| Bridge starts | every approved record (`ui.all_approved_minutes()`) is indexed in a thread; hooks that fire meanwhile are queued, then synced |

**Approvals can't overwrite each other.** The hooks run in background threads and can finish out of order. `sync()` never trusts the record a hook passed: under a per-meeting lock it re-reads the approval in effect now (`ui.approved_minutes`) and makes the index match it, keyed by `approved_ms`. So approve-then-withdraw ends removed whatever order the threads run in; a repeated hook does nothing; one meeting's approval never touches another's; a withdrawal that lands while a meeting is being embedded keeps nothing; and `ask()` re-checks every cited meeting before answering. On the app side, each attendee's sign-off is its own line in the edit log, so two people approving at the same moment both count (tested through the real API). Demo meetings and sample data are never indexed. Tests: `4_qa/tests/test_service.py` (19), `1_ingestion/tests/test_knowledge.py` (13).

**Approved wording leads.** The meeting card's summary is the approved summary (people checked it), and when an approved summary or action item was said in the cited moment, the answer quotes it ("Ask legal about the store listing. Owner: Leo Martins. Due 2026-11-21. (approved minutes, Orbit launch sync (Nov 18)) [1]").

**Embeddings in the bridge image:** the image installs PyTorch's CPU build and transformers and bakes in the pinned bge-small revision (`1_ingestion/Dockerfile`, ~+330 MB), so approved meetings are embedded in the app too. **Storage:** in the cloud, Postgres + pgvector: a `knowledge` database on the existing Cloud SQL instance (made once by `deploy/scripts/knowledge_db.sh`; `up.sh` sets `LIVEMINUTES_DB_URL`). Each stored meeting records which approval and which embedding model it came from, so a restart re-embeds nothing that didn't change, re-embeds meetings approved again or embedded by another model, and removes meetings unapproved while the bridge was down. Without `LIVEMINUTES_DB_URL` (laptops), or if the database can't be reached, it runs in memory and rebuilds from the approvals at start-up. **Without the embedding model** (an image built with `--build-arg KB_EMBEDDINGS=0`), `embed.make_embedder` falls back to `NoEmbedder` and two-stage runs on BM25 alone (`two_stage_kw` below); the bridge log says which. `LIVEMINUTES_KB=0` turns the knowledge base off (sample answers).

**Demo set:** the bridge also loads the 20 synthetic test meetings (`4_qa/demo/synthetic_demo.json`, built by `build_demo_seed.py`; invented people), labelled with the space "Demo: synthetic" in every citation. They need no approval, are never touched by the approval hooks, and are embedded again only when the set, the model or the day changes (their dates are "days ago", so "last week" stays true). `5_data/qa/synthetic/test.jsonl` has 409 questions about them with known answers. `LIVEMINUTES_KB_DEMO=0` removes them. Every question searches all stored meetings (approved and demo); a per-team scope is not built yet.

**Feedback on answers.** Under each answer the Ask panel asks **Was this helpful?** 👍 / 👎, with an optional note on 👎. The bridge keeps every answer and vote in the asking meeting's `sessions/<meeting>/ask.jsonl` (append-only; `1_ingestion/ui/askfeedback.py`; format in [UI_CONTRACT.md](UI_CONTRACT.md#ask_sourcequestion-meeting)). The knowledge base doesn't read it: nothing is re-ranked or re-tuned from votes. The daily drift check reports the counts and the share of 👎 ([MONITORING.md](../MONITORING.md) section 5).

## 4.7 Confidence score and citations

Every answer carries a **confidence score**: the estimated chance that the cited moments (top 3) contain the answer (`4_qa/answer/confidence.py`). Features come from the search itself: share of the question's words found in the sources, the best moment's BM25 score, how close result 2 is to result 1, whether the top 3 agree on one meeting, and (with the model) the best cosine and whether keyword and meaning search agree. A logistic regression maps them to a probability, fitted on the dev question sets (`kb_benchmark.py --fit`) and checked on test:

| Mode | Test answers | AUROC | Calibration error (ECE) | "high" (≥ 0.7): right in top 3 | "medium": right in top 3 |
|---|---|---|---|---|---|
| hybrid (with the model) | 741 | 0.72 | 0.04 | 83% (76% of answers) | 53% (24%) |
| keywords only (`KB_EMBEDDINGS=0` image) | 739 | 0.69 | 0.06 | 83% (54% of answers) | 58% (44%) |

"low" (< 0.4) is rare (under 2% of answers, right 0-36% of the time); the answer then starts "Not sure; the closest match:". The Ask panel shows the label, the percentage, and a one-line reason ("67% of your question's key words appear in the sources; keyword and meaning search agree").

**Citations** (`4_qa/answer/compose_answer.py`): up to 3, numbered `[1]`... Each has the meeting title and date, the time (`at`, `span`), the quoted line and speaker, **why it was picked** (matched words, its rank in the keyword and meaning searches), the approved item said there if any, and the trace: the knowledge-base `chunk_id` and the transcript `line_ids` it came from. In the Ask panel: "Show in transcript" (same meeting) or "Open meeting" (organizer; `/live/<id>#line=<line id>` jumps to the line).

## 4.8 Question sets (AMI + synthetic) and Storyboard B

`5_data/qa/` (README there): natural questions with answers and evidence, AMI dev/eval (347/332) and synthetic dev/test (413/409), synthetic rows tagged with the Storyboard B groups. `6_evaluation/qa/kb_benchmark.py` asks each question the day after its meeting, over the team's meetings up to it ("team"), or over every meeting of the split ("corpus"). Test split, hit@5 (two-stage team by group: hit@3):

| | BM25 | hybrid | two-stage | two-stage, keywords only |
|---|---|---|---|---|
| AMI eval, team | 0.690 | **0.726** | **0.726** | 0.690 |
| AMI eval, corpus | 0.319 | **0.349** | **0.349** | 0.319 |
| synthetic test, team | 0.905 | **0.944** | 0.936 | 0.897 |
| synthetic test, corpus | **0.785** | 0.751 | 0.746 | 0.770 |

Storyboard B, synthetic test, two-stage team, right moment in the top 3: **Time 0.93** (46), **People 0.85** (53), **Intent 0.98** (45), not B 0.83 (276). By answer type: unagreed proposals 0.98, plan changes 1.00, decisions 0.89, action items 0.83, "last time" references 0.66, absences 0.70 (10).

**What changed because of these sets (decided on dev):** the people filter kept only meetings the named person *attended*, so "what was Tom asked to do while he was away?" dropped exactly the meeting it was about (14 of the 16 synthetic dev questions where two-stage lost to hybrid). It now also counts people mentioned in a meeting. Synthetic test two-stage team hit@5 went 0.883 → 0.936, People 0.55 → 0.85, absences 0.10 → 0.70; AMI unchanged (AMI questions name no one). Both test runs are kept in `6_evaluation/qa/results/kb_benchmark/` (`test_20261206T012905Z` before, `test_20261206T013149Z` after). Also: BM25 now uses Lucene's always-positive IDF (`bm25.py`), because with rank_bm25's IDF a word in half the chunks scored 0, and a knowledge base of one or two meetings returned nothing.

## 4.9 Answer LLM and answer accuracy

Flow: question → two-stage search over approved meetings → top 5 moments (+ approved items said there) → the answer LLM (`4_qa/answer/llm_answer.py`) writes 1-3 sentences **only from those sources**, citing `[n]`, or says the approved minutes don't say (`answerable: false`; then no citations are shown, so an off topic answer never sits next to a meeting). In the app it uses the live notes' provider and key; without one, or on any error, the extractive answer is shown. The Ask panel says which ("Written by AI from the sources below" / "Quoted from the best matching moment"). Off topic questions ("what is 2+2?"): 0 of 20 answered with the release prompt, 1 of 20 with a plain one ([THREAT_MODEL.md section 4](../THREAT_MODEL.md#4-tested-defense-off-topic-questions-in-ask-13), `6_evaluation/qa/off_topic_probe.py`).

Two metrics per question (`6_evaluation/qa/answer_eval.py`): **search** hit@3 / hit@5, and **answer accuracy**, 1 or 0: a second, larger LLM compares the answer with the dataset's known answer (given the meeting's name-to-role list); correct only if it states the key fact without contradicting it; "don't know" = 0. Because a confident answer can still be wrong, **every answer in the sample was also audited** in a second, LLM-assisted pass, not a human check (`results/answer_eval/human_audit_dev.json`; the file name predates this wording); the grader agreed with the audit on 95% (72 of 76).

Dev sample (40 questions per set, 76 answered; Qwen 3.8 27B answers, GPT-OSS 120B grades, both on Groq; `results/answer_eval/summary_dev_audited.json`):

| | Right moment in top 5 | LLM answer correct (audited) | Correct when hit@5 | Correct when miss | Answered but wrong | Said "not in the minutes" |
|---|---|---|---|---|---|---|
| Synthetic | 92% | **89%** (34/38) | 97% | 0% (3) | 3% | 8% |
| AMI | 66% | **39%** (15/38) | 52% | 15% | 29% | 32% |

The extractive answer (quote the best line) is correct 22% of the time (grader only). AMI is harder: its references are short general summary sentences, and search finds the moment less often. The full test sets are next (the sample was limited by Groq's rate limit).

## 4.10 Known gaps / next

- Use the 👍 / 👎 feedback (section 4.6): today it's only kept and counted, with no alarm on the share of 👎.
- Stronger vector side: a larger embedding model or a cross-encoder / LightGBM reranker (`4_qa/retrieval/reranker/`).
- Card summaries outside the app: the app's cards already use the approved summary (section 4.6), but the CLIs and the AMI benchmark still use TextRank (BART or the LLM could replace it there). LLM extraction of decisions/actions (Feature 2).
- Human-reviewed live-question set (planned; not built yet). The current sets in `5_data/qa/` are generated, not reviewed.
