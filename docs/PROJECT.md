# LiveMinutes: project plan and layout

The parts of the old README that cover the whole project: the pipeline, folder layout, team conventions, and a short overview of each part. All of them are built. The walkthrough is in the [README](../README.md); the details are in the docs listed under [Docs](#docs).

## Pipeline

A meeting flows top to bottom. Each step reads what the step above it writes.

```
        Meet / Teams meeting
                │
                ▼
   ┌─────────────────────────┐
   │ 1  Ingestion            │  bot joins, asks consent, transcribes live
   └─────────────────────────┘
                │  transcript.txt   "[mm:ss] Name: text"
                ▼
   ┌─────────────────────────┐
   │ 2  Summarization        │  live summary while the meeting runs
   └─────────────────────────┘
                │
                ▼
   ┌─────────────────────────┐
   │ 3  Action items         │  task · owner · due date
   └─────────────────────────┘
                │  transcripts + summaries, indexed per meeting
                ▼
   ┌─────────────────────────┐
   │ 4  Q&A                  │  ask questions about past meetings
   └─────────────────────────┘

   Supporting:   5 Data (test meetings) · 6 Evaluation (scores 2–4) · Infra (Google Cloud, deploy/)
```

| Step | In | Out | How |
|---|---|---|---|
| [1. Ingestion](INGESTION.md) | Live meeting audio | `sessions/<bot_id>/transcript.txt` | Attendee bot, consent gate, Groq Whisper |
| [2. Summarization](SUMMARIZATION.md) | Transcript | Running summary | TextRank and BART baselines; Gemini rolling notes (the live engine) |
| [3. Action items](ACTION_ITEMS.md) | Transcript | Tasks with owner and due date | Phrase rules, zero-shot classifier, LLM (Gemini) |
| [4. Q&A](QA.md) | Approved minutes of past meetings | Answers with citations | Two-stage hybrid retrieval (BM25 + embeddings), Postgres + pgvector, answer LLM |
| [5. Data](#5-data) | | Test meetings | AMI Meeting Corpus + synthetic meetings (LLM-written; reviewed by one person with an AI assisted first pass, [REVIEW_NOTES.md](../5_data/synthetic/review/REVIEW_NOTES.md)) |
| [6. Evaluation](#6-evaluation) | Outputs of 2–4 | Scores | ROUGE / BERTScore (2), P/R/F1 + owner/due accuracy with an LLM judge (3), retrieval metrics + answer accuracy (4) |
| [7. Infra](#7-infra) | | Deployment | Google Cloud ([deploy/](../deploy/README.md)) |

**The meeting app** ties 1 to 4 together ([UI.md](UI.md)): a shared live page per meeting (link + access code) with the transcript, the live summary and action items (Gemini, or the deterministic baseline as the rollback), inline editing with an append-only edit log, an approval flow where every attendee approves the minutes, and the Ask panel, which answers from approved minutes only. It runs live at the site in [deploy/README.md](../deploy/README.md).

## Layout

Folders are numbered in pipeline order, and each has the matching section below.

| Folder | What |
|---|---|
| [1_ingestion/](../1_ingestion/) | Attendee meeting bot → `bridge.py` → Groq Whisper. Consent gate, Meet per-speaker audio, Teams speaker labels. Also the live notes (`notes.py`, `notes_baseline.py`) and the meeting app (`ui/`) |
| [2_summarization/](../2_summarization/) | Feature 1: live summarization (`baselines/` TextRank + BART, `llm/` the Gemini summarizer, `tuning/`) |
| [3_action_items/](../3_action_items/) | Feature 2: action items (`baselines/` rules + zero-shot, `llm/`, `tuning/`) |
| [4_qa/knowledge/](../4_qa/knowledge/) | F3: chunking, decisions/action items, meeting cards, embeddings, the store (Postgres + pgvector, or memory) |
| [4_qa/retrieval/](../4_qa/retrieval/) | F3: `bm25/`, `vector/` and `two_stage/` (the retriever the app uses) |
| [4_qa/answer/](../4_qa/answer/) | F3: answer with citations, confidence score, answer LLM |
| [4_qa/service.py](../4_qa/service.py) | F3: the knowledge base as the meeting app calls it (`1_ingestion/ui/knowledge.py`) |
| [5_data/](../5_data/) | AMI scripts, synthetic meetings, Q&A sets |
| [6_evaluation/](../6_evaluation/) | Metrics + judge harness for F1–F3 (`summarization/`, `action_items/`, `qa/`) |
| [deploy/](../deploy/) | Google Cloud deployment: Terraform, the VM's scripts, the deploy gate |
| [monitoring/](../monitoring/) | The daily drift check ([MONITORING.md](../MONITORING.md)) |

Empty placeholders from the first plan, not used: `4_qa/retrieval/reranker/`, `4_qa/retrieval/graph/` and `7_infra/aws/`.

## Docs

| Doc | What |
|---|---|
| [INGESTION.md](INGESTION.md) | 1: the meeting bot, consent, transcription, setup |
| [SUMMARIZATION.md](SUMMARIZATION.md) | 2: summarization baselines, LLM rolling notes, results |
| [ACTION_ITEMS.md](ACTION_ITEMS.md) | 3: action-item systems and their evaluation |
| [QA.md](QA.md) | 4: the knowledge base, retrieval and answer results |
| [UI.md](UI.md), [UI_CONTRACT.md](UI_CONTRACT.md), [INTEGRATION.md](INTEGRATION.md) | The meeting app, its data contract, and how the parts plug into it |
| [deploy/README.md](../deploy/README.md), [MONITORING.md](../MONITORING.md) | The cloud deployment and the drift check |

## Conventions

- **One short README** at the repo root: what the project is, and the walkthrough from a fresh clone. Longer per-component docs live in `docs/` ([Docs](#docs)).
- **Shared at the repo root:** one `requirements.txt` (Python packages for every component) and one `.env` (all secrets, copied from `.env.example`). Each component keeps its own `settings.py` (settings, committed).
- Secrets only in `.env`, never in code. Meeting audio/transcripts, `5_data/raw/` and `5_data/processed/` are gitignored. Never commit real people's voices or transcripts.
- Shared interchange format between components: the ingestion transcript line `[mm:ss] Name: text` (see [1.3 Output](INGESTION.md#13-output-what-downstream-components-read)).

## 3. Action items

Folder: [3_action_items/](../3_action_items/). Feature 2: from a transcript, extract each action item: **task**, **owner**, **due date**, and the line it came from. Full reference: [ACTION_ITEMS.md](ACTION_ITEMS.md).

- **Systems:** rule-based phrase patterns (`baselines/rules.py`), a zero-shot classifier (`baselines/zeroshot.py`), and the LLM (Gemini, part of the rolling notes; scored by `llm/score_llm.py`).
- **In the meeting app:** the LLM's items; the rules are the baseline engine's items (the rollback), with the owner left for people to assign.
- **Metrics:** item precision / recall / F1, owner and due-date accuracy, with an LLM judge deciding matches ([6](#6-evaluation)).
- **Data:** gold action items from the AMI annotations and from each synthetic meeting's `action_items`.

## 4. Q&A (knowledge base)

Folder: [4_qa/](../4_qa/). Feature 3: question → retrieve moments from past meetings → answer with cited meeting and time. Full reference: [QA.md](QA.md).

| Approach | Folder | What |
|---|---|---|
| BM25 (baseline) | `4_qa/retrieval/bm25/` | Lexical baseline over transcript chunks |
| Vector retrieval | `4_qa/retrieval/vector/` | Dense embeddings (bge-small) over transcript chunks |
| Two-stage hybrid | `4_qa/retrieval/two_stage/` | Rank meetings first (with date and people filters), then hybrid BM25 + vector search inside them. The one the app uses |
| Knowledge base | `4_qa/knowledge/` | Chunks, decisions and action items, meeting cards, embeddings; stored in Postgres + pgvector (the cloud) or in memory |
| Answer generation | `4_qa/answer/` | Citations, a confidence score, and the answer LLM; without it the best line is quoted |

It is live in the meeting app: it indexes **approved minutes only** (and labelled demo meetings), through `4_qa/service.py` and `1_ingestion/ui/knowledge.py`.

Evaluation: the AMI benchmark and LLM-generated, checked question sets (`5_data/qa/`), scored in `6_evaluation/qa/` (retrieval metrics, answer accuracy).

## 5. Data

Folder: [5_data/](../5_data/).

| Folder | Contents | In git? |
|---|---|---|
| `ami/` | AMI scripts: download + hash check (`fetch_data.py`), split (`split.py`), reader (`ami.py`), manifest, licence, split file. See [2](SUMMARIZATION.md) | Yes |
| `raw/` | AMI Meeting Corpus downloads (transcripts, summaries, annotations) | No |
| `synthetic/` | The synthetic meeting generator (`src/`, `prompts/`, `schema/`, `scenarios/`; its own README) | Yes |
| `synthetic/data/raw/` | 100 LLM-generated edge-case meetings (AMI is too clean), one JSON each with transcript, summary, gold `action_items` and `qa_facts` | Yes |
| `synthetic/data/reviewed/`, `synthetic/data/splits/` | Reviewed releases, made by `python -m synthetic review-apply` (none: the review edited nothing, so the folder holds only `.gitkeep`); the fixed train/dev/test split (`synthetic_splits.json`) | Yes |
| `qa/` | Question sets for Feature 3: `questions/`, `ami/` and `synthetic/` splits, built by `build_qa.py` | Yes |

Rules:
- Every synthetic meeting records its generator model and prompt (`provenance`). The review forms (`synthetic/review/forms/`) have fields for each reviewer's name, decision and comment. Reviewed Dec 13, 2026 by one person, Aatmaj Amol Salunke, with an AI assisted first pass (Claude): the meeting, summary abstract, action items and edge case tags (what the scores use) were all accepted and nothing was edited, so scores use `data/raw/`; transcripts, the other summary sections and Q&A facts were not reviewed, and with one reviewer there is no agreement score ([REVIEW_NOTES.md](../5_data/synthetic/review/REVIEW_NOTES.md)).
- Keep fixed train/dev/test splits by meeting ID, so nothing leaks between tuning and evaluation. (No model is trained: the reranker is a placeholder.)
- Real recorded meetings (from `1_ingestion/sessions/`) never go in here without everyone's consent.

## 6. Evaluation

Folder: [6_evaluation/](../6_evaluation/).

- `summarization/`: ROUGE + BERTScore for Feature 1 (`metrics.py`), and the results log (`results/results_log.jsonl`). See [2](SUMMARIZATION.md).
- `action_items/`: item P/R/F1, owner and due accuracy, an LLM judge for matches, breakdowns and error reviews. See [ACTION_ITEMS.md](ACTION_ITEMS.md).
- `qa/`: retrieval metrics (Recall@k, MRR, nDCG) per retriever, the chunk-size ablation, and answer accuracy. See [QA.md](QA.md).

Every approach is run through the same script on the same split, and the results go into one comparison table.

## 7. Infra

Folder: [deploy/](../deploy/) ([deploy/README.md](../deploy/README.md)). LiveMinutes is deployed on **Google Cloud**, not AWS (`7_infra/aws/` is an empty placeholder):

- A main VM runs the same Docker stack as a laptop (Attendee, the bridge), with Caddy for HTTPS and oauth2-proxy for Google sign-in in front of the organizer pages. Participant pages are public, protected by each meeting's access code.
- Attendee's database and the knowledge base are on Cloud SQL (Postgres + pgvector). `sessions/` is on the VM's data disk.
- Meeting bots (one Chrome each) run on bot servers that are added and removed with the number of meetings.
- Every cloud resource is Terraform; secrets are in Secret Manager, never in the image. A person always starts a deploy.

## Origin

`1_ingestion/` is the `attendee-groq-bridge/` system from [aatmaj28/ai-capstone](https://github.com/aatmaj28/ai-capstone) (commit `1854b3b`), since extended here (Docker image, consent vouching, transcript merging). The Vexa prototype from that repo was not carried over. `2_summarization/`, `5_data/ami/` and `6_evaluation/summarization/` come from that repo's `f1-summarization-baseline` branch, extended here with multi-seed runs.
