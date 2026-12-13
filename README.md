# LiveMinutes

CS6170 AI Capstone, Northeastern. LiveMinutes is a meeting bot that writes the minutes live: a summary and the action items. This README goes from a fresh clone to the smoke tests and the unit tests (sections 4 and 5), the meeting bot on your own computer (section 7), the action items (section 8), and the final demo on the deployed app with the final numbers ([section 9](#9-final-demo-the-deployed-app)). Details are in [`docs/`](docs/): [SUMMARIZATION.md](docs/SUMMARIZATION.md), [ACTION_ITEMS.md](docs/ACTION_ITEMS.md), [INGESTION.md](docs/INGESTION.md) (the meeting bot) and [PROJECT.md](docs/PROJECT.md) (the pipeline, layout and conventions).

**Release:** [RELEASE_PLAN.md](RELEASE_PLAN.md) has the final model, the release stages, the promotion gate, the fallback, and how to reproduce each reported number. How to roll back the deployed app: [deploy/README.md, Rollback](deploy/README.md#rollback).
**Final demo (Week 13):** [section 9](#9-final-demo-the-deployed-app): the deployed app, sign-in, sending the bot, the live notes, approving the minutes, the rollback, and the numbers on the slides.

## 1. What LiveMinutes is

- **Meeting bot** ([`1_ingestion/`](1_ingestion/)): the open-source [Attendee](https://github.com/attendee-labs/attendee) bot joins the call. Our `bridge.py` keeps no audio until everyone has said yes in chat, then transcribes with Groq Whisper.
- **Summarization** ([`2_summarization/`](2_summarization/)): turns a meeting transcript into a short summary. We measure it on the AMI meeting corpus against human-written summaries.
- **Action items** ([`3_action_items/`](3_action_items/)): finds each task, its owner and its due date in a transcript. Two baselines (rules, and a zero-shot classifier) and the LLM (the release), all scored on AMI and on the synthetic meetings ([section 8](#8-action-items-feature-2-baselines-and-the-llm)).
- **Layout of each feature folder** (`2_summarization/`, `3_action_items/`): `baselines/` (the comparison systems), `llm/` (the release system: one LLM call writes the summary and the action items), `tuning/` (dev-split tuning and its results), shared code (`run.py`, `settings.py`) on top.
- **Q&A over past meetings** ([`4_qa/`](4_qa/README.md)): the Ask panel answers from approved minutes (and 20 demo meetings), with citations and a confidence score. People rate each answer 👍 / 👎. On the live site the index is Postgres + pgvector on Cloud SQL ([docs/QA.md](docs/QA.md)).
- **Deployment:** on Google Cloud ([`deploy/README.md`](deploy/README.md)), live at https://liveminutes.duckdns.org/live ([section 9](#9-final-demo-the-deployed-app)). The AWS folder (`7_infra/aws/`) is empty: AWS was not used.

## 2. Data

| | |
|---|---|
| Corpus | [AMI Meeting Corpus](https://groups.inf.ed.ac.uk/ami/corpus/), manual annotations: transcripts (words + dialogue acts), human-written summaries, speaker info |
| Source | `https://groups.inf.ed.ac.uk/ami/AMICorpusAnnotations/ami_public_manual_1.6.2.zip` (23 MB, public, no account) |
| License | **CC BY 4.0**. Full text in [`5_data/ami/LICENSE_AMI.txt`](5_data/ami/LICENSE_AMI.txt). Credit: the AMI Consortium. Carletta et al., *The AMI Meeting Corpus: A Pre-announcement*, MLMI 2005. We don't change the files; our code only reads them. |
| How it's downloaded | Automatically, the first time you run the baseline (or with `.venv/bin/python 5_data/ami/fetch_data.py`). It goes to `5_data/raw/ami/`, which is gitignored and never committed. |
| Manifest | [`5_data/ami/MANIFEST.json`](5_data/ami/MANIFEST.json): URL, retrieval date (2026-11-07), size, the zip's SHA-256, and one `data_hash` over every extracted file we use. **Every run checks both hashes and stops if either is different.** |
| Split | AMI's official scenario-only split, **by team**: each team of 4 people recorded 4 meetings (a to d), and a team's meetings all go to one split, so no person is in both train and test. 98 train / 20 dev / 20 eval meetings. Smoke test = 3 dev meetings. Rule: [`5_data/ami/split.py`](5_data/ami/split.py) (`THE SPLIT IS MADE HERE`). Result: [`5_data/ami/ami_scenario_split.json`](5_data/ami/ami_scenario_split.json). |
| Synthetic data | [`5_data/synthetic/`](5_data/synthetic/README.md): 100 LLM-generated meetings (25 series of 4, AMI's format and schema) built around 13 hand-written edge cases that AMI's clean role-play meetings lack, e.g. a plan changed mid-meeting, a task given to someone absent, a proposal nobody agreed to ([`scenarios.yaml`](5_data/synthetic/scenarios/scenarios.yaml)). Each meeting is checked manually to give it a more human touch and eyes to ensure fair and accurate checks. Reviewed by one person, Aatmaj Amol Salunke, the meeting, summary abstract, action items and edge case tags (what the scores use) were all checked and verified and nothing was changed, so scores use `data/raw/`; transcripts, the other summary sections and Q&A facts were not reviewed, and with one reviewer there is no agreement score ([REVIEW_NOTES.md](5_data/synthetic/review/REVIEW_NOTES.md)). The raw LLM responses are committed in `cache/`, so `python -m synthetic build` rebuilds the dataset byte for byte with no API calls. Its own split: [`synthetic_splits.json`](5_data/synthetic/data/splits/synthetic_splits.json). |

## 3. Baseline and metric

| | What | Why |
|---|---|---|
| **Baseline: TextRank** ([Mihalcea & Tarau 2004](https://aclanthology.org/W04-3252/); [`baselines/textrank.py`](2_summarization/baselines/textrank.py), `summa` 1.2.0) | Builds a graph of transcript lines linked by shared words, ranks them with PageRank, and keeps the top lines (in meeting order) up to 160 words. 160 = the average length of the **train** summaries. | No training (nothing can leak, no GPU). Fast. Only copies real lines, so it can't make things up. A standard published AMI baseline, so we can compare. |
| **Deep model: BART** ([`baselines/bart.py`](2_summarization/baselines/bart.py), `philschmid/bart-large-cnn-samsum`, pinned revision) | Summarizes every 60 s of meeting, then summarizes those summaries. | Writes new sentences, like a person would. Trained on chat summaries (SAMSum), never on AMI. Tuned and logged: [tuning/README.md](2_summarization/tuning/README.md). |
| **LLM: rolling notes** ([`llm/summarizer.py`](2_summarization/llm/summarizer.py), Claude `claude-sonnet-5-5` by default, Gemini `gemini-3.5-flash-lite` in the release (set in `.env`), provider-agnostic via [`llm/providers.py`](2_summarization/llm/providers.py)) | Sends the transcript ~30 s at a time (at most one call per 30 s), each time with the notes so far, and gets back updated notes as structured JSON: a summary plus action items (task, owner's name if said, due date). Run: `run.py --model llm` (AMI, scored) or `llm/summarizer.py <transcript.txt>` (a live meeting). Needs `ANTHROPIC_API_KEY` (Claude) or `GEMINI_API_KEY` (Gemini) in `.env`. | Shows what an LLM adds over TextRank and BART, and produces the action items. The rolling setup is how notes would update during a live meeting. Details: [docs/SUMMARIZATION.md 2.12](docs/SUMMARIZATION.md#212-llm-rolling-notes-summary--action-items). **The release candidate** (Gemini, live, 120 s): ROUGE-1 0.416 (AMI) / 0.497 (synthetic) on test, [RELEASE_PLAN.md section 6](RELEASE_PLAN.md#6-update-after-week-11-gemini-prompt-tuned-2026-12-03). |
| **Metric: ROUGE-1 / 2 / L** (+ ROUGE-SU4) ([`metrics.py`](6_evaluation/summarization/metrics.py), Google `rouge-score` 0.1.2, stemming on) | Word overlap between our summary and AMI's human summary. F-measure, 0 to 1, averaged over meetings. | The standard metric in AMI summarization papers, so our numbers are comparable. Cheap and deterministic. |
| **Metric: BERTScore** (`bert-score` 0.3.13, `roberta-large`, pinned revision) | Meaning overlap, using a language model's embeddings. | ROUGE gives no credit for paraphrases. BERTScore does, which is fair to BART. |

**Baseline result** (TextRank, 20 seeds, logged at commit `a43e185`):

| Split | ROUGE-1 | ROUGE-2 | ROUGE-L | Std over seeds | Time per meeting |
|---|---|---|---|---|---|
| smoke (3 dev meetings) | 0.260 | 0.040 | 0.150 | 0 | 0.05 s |
| **eval (20 test meetings)** | **0.238** | **0.027** | **0.129** | 0 | 0.2 s |

TextRank has no randomness, so every seed gives the same summary (std 0). The seeds start to matter for BART and later models. The published TextRank ROUGE-1 on AMI is 35.25 ([Zhu et al. 2020](https://aclanthology.org/2020.findings-emnlp.19/), Table 2). Possible reasons ours is lower (not checked yet): we compare against the abstract part of the human summary only, we use a 160-word budget, and the ROUGE implementation differs.

## 4. Quick start: fresh clone to the smoke-test number

**You need:** macOS, Linux or Windows, `git`, internet access, about 1.1 GB of disk, and [uv](https://docs.astral.sh/uv/getting-started/installation/) (check with `uv --version`). Install uv with `brew install uv` (macOS), `curl -LsSf https://astral.sh/uv/install.sh | sh` (Linux) or `winget install astral-sh.uv` (Windows, then open a new terminal). uv downloads **Python 3.12** for you if you don't have it. Any 3.12.x works; the logged runs used 3.12.16. **No GPU, no accounts, no API keys.**
Tested on macOS 27 (Apple M5) with uv 0.12, and on Windows 11 (PowerShell, Python 3.12.10): same scores and hashes.
`requirements.txt` includes torch for the optional BART model, so the install downloads about 900 MB on macOS. On Linux x86_64 it's about 3 GB, because torch also pulls in NVIDIA GPU libraries, which `requirements.txt` doesn't pin and the baseline doesn't use.

**macOS / Linux** (Terminal):

```bash
git clone https://github.com/Jithin-Veeragandham/liveminutes.git
cd liveminutes
uv venv --python 3.12 .venv
uv pip install --python .venv/bin/python -r requirements.txt
```

**Windows** (PowerShell):

```powershell
git clone https://github.com/Jithin-Veeragandham/liveminutes.git
cd liveminutes
uv venv --python 3.12 .venv
uv pip install --python .venv\Scripts\python.exe -r requirements.txt
```

The only difference is where the environment keeps Python: `.venv/bin/python` on macOS/Linux, `.venv\Scripts\python` on Windows. **Every command in this README uses `.venv/bin/python`: on Windows, type `.venv\Scripts\python` instead.** There's no need to activate the environment (uv suggests it): every command calls that Python directly. On Windows, keep the repo outside a OneDrive folder; installs there are much slower.

**The one command** (runs the baseline on the smoke-test subset of both datasets, AMI and synthetic):

macOS / Linux:

```bash
.venv/bin/python 2_summarization/run.py --model textrank --split smoke
```

Windows (PowerShell):

```powershell
$env:PYTHONHASHSEED = "42"
.venv\Scripts\python 2_summarization\run.py --model textrank --split smoke
```

First run: 30 to 40 s, mostly the 23 MB download. Later runs: about 5 s. For each dataset it checks the data's hashes and the split, then summarizes the 3 smoke meetings recursively (the way the live bot does) once per seed (20 seeds), scores them, and breaks the scores down by group. Each dataset is logged as its own run. You should see (shortened):

```
============================== dataset 1 of 2: ami ==============================
downloading https://groups.inf.ed.ac.uk/ami/AMICorpusAnnotations/ami_public_manual_1.6.2.zip (23 MB) ...
AMI data OK  (data_hash 1ce0450de10c...)
ami: data OK, split OK; smoke: 3 meetings; mode recursive
seeds: 20 (42..61)
  seed 42: rouge1 0.2460  rouge2 0.0421  rougeL 0.1427  rougeSU4 0.0702
  ... (the same line for seeds 43 to 61)

mean over 20 seeds:  rouge1 0.246 (±0.0)  rouge2 0.0421 (±0.0)  rougeL 0.1427 (±0.0)  rougeSU4 0.0702 (±0.0)
seconds_per_meeting 0.1  identical_across_seeds True
seed variation: Nothing changed: all 20 seeds produced identical summaries for all 3 meetings, so every metric has std 0.
  ...
scores by group (mean over seeds; n = meetings, ser = series, i.e. different groups of people):
  by gender_mix:
    group       n ser     rouge1     rouge2     rougeL   rougeSU4
    all_male    2   2     0.2091     0.0291     0.1248     0.0533
    mixed       1   1     0.3200     0.0681     0.1785     0.1042  (1 series: indicative only)
    gap                   0.1109     0.0390     0.0537     0.0509
  by non_native:
    ...
logged <run_id>  commit <current commit>  data 1ce0450de10c  config d4429ae20744

============================== dataset 2 of 2: synthetic ==============================
synthetic: data OK, split OK; smoke: 3 meetings; mode recursive
  ...
mean over 20 seeds:  rouge1 0.3207 (±0.0)  rouge2 0.0731 (±0.0)  rougeL 0.1704 (±0.0)  rougeSU4 0.0996 (±0.0)
  ... (then scores by feature tier F1/F2/F3 and by edge-case scenario)
logged <run_id>  commit <current commit>  data f2af2f66b099  config cda0f4840ca0
```

`seconds_per_meeting`, `<run_id>` and the commit will differ on your machine. The scores, the data hashes and the config hashes must match exactly. One dataset only: add `--dataset ami` or `--dataset synthetic`. The older logged numbers (ROUGE-1 0.26 on smoke) are `--mode full`, which gives the whole transcript at once; `--dataset ami --mode full` reproduces them.

**Run it again:** you get the same numbers (no download this time). To compare your runs with the committed ones, print every smoke line in the results log:

macOS / Linux:

```bash
grep '"split": "smoke"' 6_evaluation/summarization/results/results_log.jsonl | .venv/bin/python -c "import sys, json; [print(d['run_id'], d['commit'][:7], d['metrics_mean']) for d in map(json.loads, sys.stdin)]"
```

Windows (PowerShell):

```powershell
.venv\Scripts\python -c "import json; [print(d['run_id'], d['commit'][:7], d['metrics_mean']) for d in map(json.loads, open('6_evaluation/summarization/results/results_log.jsonl')) if d['split'] == 'smoke']"
```

Good to know:
- **Each run adds a line to `results_log.jsonl` and a file in `results/runs/`**, which are committed files, so `git status` shows them afterwards. Add `--no-log` for a run you don't want to keep. To undo every run you haven't committed:
  `git checkout -- 6_evaluation/summarization/results/results_log.jsonl && git clean -f 6_evaluation/summarization/results/runs/`
  (`git clean` there only deletes run files that aren't committed.)
- The script **restarts itself once** at the start, to fix Python's hash seed (`PYTHONHASHSEED`). That's expected. On Windows a restart starts a new process, so its output can appear after the prompt returns; setting `$env:PYTHONHASHSEED = "42"` first (as above) avoids the restart. It lasts until you close that PowerShell window.
- Undo command on Windows: the same two `git` commands, run one after the other (Windows PowerShell has no `&&`).
- If the download fails, check you can reach `groups.inf.ed.ac.uk`. If you delete `5_data/raw/ami/`, the next run downloads the same files again and checks them against the manifest.

## 5. Full run

From the repo root, after the quick start. Times measured on the macOS machine above. **Windows:** type `.venv\Scripts\python` in place of `.venv/bin/python` (and `\` in paths is fine too).

| Stage | Command | Time |
|---|---|---|
| Set up the environment | `uv venv` + `uv pip install` (quick start) | about 5 s here from an empty cache: a 900 MB download, mostly torch for BART (about 3 GB on Linux x86_64), so longer on a slow connection |
| Download + check data (first run only) | runs automatically, or `.venv/bin/python 5_data/ami/fetch_data.py` | 10 to 30 s (network) |
| Baseline, smoke (3 meetings of each dataset × 20 seeds) | `.venv/bin/python 2_summarization/run.py --model textrank --split smoke` | about 5 s |
| **Baseline, eval (20 test meetings of each dataset × 20 seeds)** | `.venv/bin/python 2_summarization/run.py --model textrank --split eval` | about 3 min (not re-timed on the macOS machine) |
| Baseline, dev (20 meetings of each dataset × 20 seeds) | `.venv/bin/python 2_summarization/run.py --model textrank --split dev` | about 3 min (not re-timed on the macOS machine) |
| Optional: BART + BERTScore | `.venv/bin/python 2_summarization/run.py --model bart --split smoke --seeds 3 --bertscore` | about 8 min the first time: a one-time download of about 3 GB of models (BART 1.6 GB, RoBERTa-large for BERTScore 1.4 GB), then about 30 s per meeting per seed on CPU |

Useful flags: `--dataset ami` / `--dataset synthetic` (one dataset; default both), `--mode full` (whole transcript at once; default recursive), `--seeds 5` (5 seeds), `--seed 7` (exactly one seed), `--no-log`. Checks on their own: `.venv/bin/python 5_data/ami/fetch_data.py --verify` (data) and `.venv/bin/python 5_data/ami/split.py --check` (split). More in [docs/SUMMARIZATION.md](docs/SUMMARIZATION.md).

**Unit tests.** From the repo root, after the quick start. No API keys and no Docker. Run each line on its own: several folders have their own `settings.py`, so one `pytest` over all of them fails to collect. The results are from a fresh clone on the macOS machine above:

| What | Command | Result |
|---|---|---|
| Summarization | `.venv/bin/python -m pytest 2_summarization/tests` | 27 passed, 2 s |
| Action items | `.venv/bin/python -m pytest 3_action_items 6_evaluation/action_items` | 164 passed, 6 s |
| Meeting bot and meeting page (API, UI contract, live notes, rollback switch) | `.venv/bin/python -m pytest 1_ingestion/tests` | 210 passed, 50 s (the browser tests are left out by default) |
| Q&A | `.venv/bin/python -m pytest 4_qa/tests` | 101 passed, 9 skipped (those need a Postgres test database, [docs/QA.md](docs/QA.md)), 5 s |
| Deploy autoscaler | `.venv/bin/python -m pytest deploy/tests` | 8 passed, under 1 s |
| Browser tests (Demo, two participants, approving the minutes, force approve, switching to the baseline and back, export, print, accessibility) | once: `.venv/bin/python -m playwright install chromium`, then `.venv/bin/python -m pytest 1_ingestion/tests -m e2e` | 23 passed, 6 min |

GitHub runs the bot, autoscaler and deploy-gate checks on every push (`.github/workflows/checks.yml`).

## 6. Where things are recorded

| What | Where |
|---|---|
| **Environment** | [`.python-version`](.python-version) (3.12), [`requirements.txt`](requirements.txt) (one file in six sections: ingestion, the summarization baseline, BART + BERTScore, tests, the Anthropic SDK for the LLM, and the Q&A knowledge base; every summarization package pinned with `==`). Each run also logs its Python version, package versions and hardware. |
| **Seeds** | Top of [`2_summarization/run.py`](2_summarization/run.py): `N_SEEDS = 20`, `FIRST_SEED = 42`. Python `random`, NumPy and torch are seeded again for every seed, and `PYTHONHASHSEED` is fixed. Each run records what changed between seeds and why (`seed_variation`, see [docs/SUMMARIZATION.md](docs/SUMMARIZATION.md#22-seeds)). |
| **Data version + hashes** | [`5_data/ami/MANIFEST.json`](5_data/ami/MANIFEST.json): URL, retrieval date, zip SHA-256 `b56e5bab…`, `data_hash` `1ce0450de10c…`. Checked on every run by [`fetch_data.py`](5_data/ami/fetch_data.py). |
| **Split** | Rule in [`5_data/ami/split.py`](5_data/ami/split.py), result in [`ami_scenario_split.json`](5_data/ami/ami_scenario_split.json). Paths and hashes are also in [`MANIFEST.json`](5_data/ami/MANIFEST.json) under `split` (the file's SHA-256 `09e6d3ee…`, and one SHA-256 per train/dev/eval meeting list). Every run rebuilds the split, compares it with the file and the manifest, and checks that no person or meeting is in two splits. Each log line records the split file's SHA-256 (`split_file_sha256`). |
| **Results log** | [`6_evaluation/summarization/results/results_log.jsonl`](6_evaluation/summarization/results/results_log.jsonl), one line per run: the scores (mean, std and per seed), `commit` + `uncommitted_changes`, `config` + `config_hash`, `data_hash`, `split_file_sha256`, the meetings, the seeds, Python, packages and hardware. `results/runs/<run_id>.json` has the same plus every summary written. |

The current baseline is lines 5 and 6 of the log (smoke and eval, 20 seeds). They were made at commit `a43e185` with no uncommitted changes, `data_hash 1ce0450de10c…`, `config_hash f92e56918eb9`, on arm64 macOS with 14 CPUs and Python 3.12.16. Line 7 is the eval split again with one seed (42), at commit `fb7907f` (same code), and has the same scores. Its `config_hash` (`692b39f49764`) differs only because the seed list is part of the config.

## 7. Meeting bot (optional demo)

**In the cloud:** the same stack runs on Google Cloud, with Google sign-in for organizers, manual deploys (from a computer or GitHub Actions), a deploy gate on the test metrics, and a rollback to the baseline notes. A daily drift check watches how much of the live summaries people correct; on an alarm it falls back to the baseline notes by itself and emails the alert address ([MONITORING.md](MONITORING.md)). Using it: [section 9](#9-final-demo-the-deployed-app). Running it: [`deploy/README.md`](deploy/README.md).

Not needed for the baseline. It needs Docker with Compose (Docker Desktop, or Colima on macOS), about 15 GB of disk, and a free [Groq API key](https://console.groq.com/keys) for speech-to-text. The Groq key goes in `.env` at the repo root. That file is gitignored: never commit it. **With Colima, keep the clone inside your home folder:** Colima shares only that folder with Docker by default. Elsewhere (in `/tmp`, for example), Attendee stops right after it starts with `can't open file '/attendee/manage.py'`. Run everything from `1_ingestion/`:

```bash
cd 1_ingestion
dc() { (cd attendee && docker compose -f dev.docker-compose.yaml -f ../compose.local.yaml "$@"); }

# once per machine (the first build takes 10-20 min)
git clone -c core.autocrlf=false https://github.com/attendee-labs/attendee.git attendee
git -C attendee checkout eaacec16f2939b595f196b3957a717bbb0ed23e9
for p in patches/*.patch; do git -C attendee apply "../$p"; done   # our 2 fixes (docs/INGESTION.md); git -C attendee status then lists 1 changed file
[ -f ../.env ] || cp ../.env.example ../.env    # must exist before any dc command (compose.local.yaml reads it)
grep -v '^ATTENDEE_API_KEY=' ../.env > ../.env.tmp && mv ../.env.tmp ../.env
dc build
dc run --rm -T attendee-app-local python init_env.py > attendee/.env
bash make_certs.sh
dc up -d postgres redis attendee-app-local attendee-worker-local attendee-scheduler-local
dc exec -T attendee-app-local python manage.py migrate
bash make_account.sh you@example.com      # writes ATTENDEE_API_KEY to ../.env, prints a local login
```

Then open `../.env` in an editor and set `GROQ_API_KEY=gsk_...` (your key). Start everything and check:

```bash
dc up -d                                   # starts all 6 services, including postgres and redis
curl -s -o /dev/null -w "%{http_code}\n" http://localhost:8000/accounts/login/    # -> 200 (can take 30 to 60 s)
dc ps                                      # 6 services Up; liveminutes-bridge (healthy) after about 30 s
curl http://127.0.0.1:8776/health          # -> ok
```

If `dc ps` shows the bridge `Restarting`, read `dc logs liveminutes-bridge`: `GROQ_API_KEY is missing` means `../.env` has no Groq key yet. **After pulling new code**, rebuild only the bridge: `dc build liveminutes-bridge && dc up -d`. Attendee reads its code from `attendee/` directly, so it doesn't need a new build.

**Demo:** open http://localhost:8776/live, press **Send bot to a meeting**, paste a Google Meet link and press **Send bot**. Admit "LiveMinutes" from the lobby (it takes 20 to 60 s), and everyone types `yes` in the chat. The transcript then appears live. **Stop:** `dc down` (keeps the database and transcripts). **Start again later:** `dc up -d`.

**Participants' live view.** Once everyone has said yes, the bot posts one chat message with a link and a 6-character access code.
- **Joining:** participants open the link, type the code and pick their name. That's name selection, not a login.
- **What they can do:** follow the live transcript, summary and action items; edit and approve them (every change goes into an append-only edit log); pause LiveMinutes to go off the record; approve and export the minutes; ask about past meetings and rate each answer 👍 / 👎.
- **Organizer:** your own view of a meeting is on http://localhost:8776/live (click the meeting). It's the only UI: the old pages are gone.

**Live summary and action items (LLM).** With a free Gemini key, the summary and action items are written by the LLM during the meeting (Jithin's live notes). Add three lines to `../.env`, then run `dc up -d` (it restarts the bridge with them):

```bash
GEMINI_API_KEY=...                         # https://aistudio.google.com/apikey -> Create API key
LIVEMINUTES_LLM_PROVIDER=gemini
LIVEMINUTES_LLM_MODEL=gemini-3.5-flash-lite
```

- **How often:** every 30 s by default, or every 120 s (recommended: what the test evals measured, a quarter of the calls), picked per meeting in **Send bot**. Each time, the bridge sends Gemini the lines said since the last update plus the notes so far, and gets the updated notes back. The first update comes one interval after people start talking. Lines from the last 5 s wait for the next update, and there is one last update when the meeting ends. At most 10 calls a minute.
- **The countdown:** under **Summary** and **Action items**, "Updated 20 s ago · next in 10 s". The thin bar fills up until the next update. While Gemini answers it says "Updating the summary…".
- **When it's slow or fails:** "Summary update delayed" shows when an update takes over 20 s, fails (a rate limit, a network error) or is held back by the 10-a-minute cap. The page keeps the last notes and tries again at the next update, with the same lines. In the organizer view, the **Activity** tab lists every update with how long it took, its tokens, and the exact text sent.
- **Edits are safe:** once someone edits, approves or deletes an item, later updates don't change it. Approved minutes stay as approved.
- **Labels:** with real notes, there's no "Sample data" label. Ask shows sample answers only while the knowledge base starts, or when it's off (`LIVEMINUTES_KB=0`).
- **No key:** the page shows sample data, labelled, as before. The organizer sees "Live summary is off" and why.

**Share outside this computer** with a free Cloudflare quick tunnel (no account). Without it, links point to localhost and only open on this computer; the organizer view says so. Through the tunnel, only the participant pages answer. Quick tunnels don't pass the live stream on, so pages opened through one update by polling ("Live · polling" in the header).

```bash
brew install cloudflared      # macOS; other systems: docs/UI.md
bash tunnel.sh                # starts `cloudflared tunnel --url http://localhost:8776` and gives its address to the bridge
```

Or put `PUBLIC_BASE_URL=https://...` in `../.env` and run `dc up -d`.

**Demo mode** needs no meeting and makes no Groq calls. The bridge still won't start with an empty `GROQ_API_KEY`: for Demo mode alone, any placeholder works (`GROQ_API_KEY=demo-only` in `../.env`, then `dc up -d`). It plays a scripted, invented 5-minute product meeting through the real consent flow, with a late joiner, a plan change, summary updates and two action items. Start it with **Start demo meeting** on http://localhost:8776/live, or:

```bash
curl -s -X POST "http://localhost:8776/live/api/demo?wait=1"    # prints the organizer link, the participant link and the code
```

Add `&speed=5` to run 5× faster. Demo meetings are folders named `sessions/demo_*`; delete them any time.

The full guide (features, keyboard shortcuts, tests, security, limits) is in [docs/UI.md](docs/UI.md). Plugging the LLM summary and the knowledge base into it: [docs/INTEGRATION.md](docs/INTEGRATION.md).

Notes:
- **Windows:** run this whole section in **Git Bash** (installed with Git for Windows), not PowerShell: the commands then work exactly as written, including `dc up -d`, the `curl` checks and `dc restart attendee-app-local`. In PowerShell, `bash` starts WSL instead of Git Bash, and `>` writes files in UTF-16, which breaks `attendee/.env`. Start Docker Desktop first.
- Run the scripts with `bash` (they aren't marked executable in git).
- The repo's `.env` must exist before the first `dc` command: `compose.local.yaml` loads it for the bridge, and `docker compose exec` (the `migrate` step) fails with `env file .../.env not found` without it.
- The `grep` line lets `make_account.sh` write the key on macOS. Its `sed -i` only works with GNU sed.
- Port 8000 (Attendee) must be free.
- If the page says 'Attendee is not reachable', run `dc restart attendee-app-local` and wait for 200 again. It happens if the database wasn't up when Attendee started.
- Attendee's database volume is shared by every clone on a computer. If you set Attendee up before in another clone, copy that clone's `attendee/.env` here instead of running `init_env.py`.

Full guide (consent rules, settings, troubleshooting): [docs/INGESTION.md](docs/INGESTION.md). Code comments that say "README section 1.x" mean section 1.x of that file.

## 8. Action items (Feature 2): baselines and the LLM

From a transcript, find each action item: **task, owner, due date**, and the lines it came from. Output is the UI contract's action-item format (`text`, `owner`, `due`, `source_line_ids`), so the baselines plug into the meeting page and every system, including the LLM, is scored the same way. Full details: [docs/ACTION_ITEMS.md](docs/ACTION_ITEMS.md). Errors read by hand: [ERRORS.md](6_evaluation/action_items/ERRORS.md).

| | What | Why |
|---|---|---|
| **Rules** ([`baselines/rules.py`](3_action_items/baselines/rules.py), no model) | Finds commitment and request phrases ("I'll", "can you", "Priya, could you", "let's", "we need to", "someone should") followed by a verb of work. Owner: the speaker for "I"; the person named or who answers for a request; nobody for "we". Due dates: today, tomorrow, end of day, next week, the next meeting, weekdays, real dates, "by 3 pm". Merges repeats, drops "forget that". | Readable, fast, no training. The floor any model must beat. |
| **Zero-shot** ([`baselines/zeroshot.py`](3_action_items/baselines/zeroshot.py), `facebook/bart-large-mnli`, pinned revision) | Asks an NLI model, line by line, whether "someone commits to doing a task or is asked to do one". Wording, context and threshold chosen on dev. Owner and due date from the rules. MPS or CPU; scores cached. | A learned model with no training data of ours. |
| **Ground truth** | AMI: the actions section of the human summaries (role owners mapped to speakers). Synthetic: its gold action items (`5_data/synthetic`, read from git at `d0cbb4b`, read only), its own split. | AMI is the public benchmark; the synthetic meetings test edge cases (offered and taken by someone else, reassigned, absent owner, vague). |
| **Metric** | Predicted and gold items matched one to one by meaning (`bge-small-en-v1.5` embeddings, pinned; threshold 0.70 chosen on dev; since December 2026 an LLM judge decides the matches, [docs/ACTION_ITEMS.md section 9](docs/ACTION_ITEMS.md#9-changes-after-week-11)). Item precision / recall / F1, owner accuracy and due accuracy on matched items. 95% bootstrap intervals over meetings. | Predicted tasks are worded differently from the gold ones, so exact text matching would score almost nothing. |

**Result** (Week 11; the numbers after the changes made since are in [docs/ACTION_ITEMS.md section 9.4](docs/ACTION_ITEMS.md#94-test-scored-once). Final splits; baselines logged at commit `e293eea`, the LLM at `e70c34f`; LLM rows are the mean ± std over seeds 42–46, the baselines are deterministic):

| System | Data | Meetings | Gold | Predicted | Matched | Precision | Recall | F1 | Owner acc. (n) | Due acc. (n) |
|---|---|---|---|---|---|---|---|---|---|---|
| **llm** (Gemini, 5 seeds) | ami eval | 20 | 30 | 15.6 | 3.8 | 0.23 ± 0.08 | 0.13 ± 0.05 | **0.16 ± 0.07** | 0.64 ± 0.21 | n/a (0) |
| rules | ami eval | 20 | 30 | 91 | 5 | 0.05 [0.01, 0.09] | 0.17 [0.04, 0.33] | **0.08 [0.02, 0.14]** | 0.40 [0.00, 1.00] (5) | n/a (0) |
| zeroshot | ami eval | 20 | 30 | 81 | 5 | 0.06 [0.02, 0.10] | 0.17 [0.05, 0.31] | **0.09 [0.03, 0.15]** | 0.40 [0.00, 1.00] (5) | n/a (0) |
| **llm** (Gemini, 5 seeds) | synthetic test | 20 | 112 | 97.8 | 91.4 | 0.94 ± 0.02 | 0.82 ± 0.01 | **0.87 ± 0.01** | 0.98 ± 0.01 | 0.62 ± 0.09 |
| rules | synthetic test | 20 | 112 | 146 | 85 | 0.58 [0.53, 0.64] | 0.76 [0.71, 0.81] | **0.66 [0.61, 0.71]** | 0.88 [0.82, 0.94] (85) | 0.80 [0.50, 1.00] (10) |
| zeroshot | synthetic test | 20 | 112 | 90 | 40 | 0.44 [0.35, 0.53] | 0.36 [0.27, 0.44] | **0.40 [0.31, 0.47]** | 0.95 [0.88, 1.00] (40) | 0.83 [0.00, 1.00] (6) |

Precision, recall and F1 side by side, with Gemini's seeds pooled and 95% bootstrap intervals over meetings for every system: [docs/ACTION_ITEMS.md, section 7.4](docs/ACTION_ITEMS.md#74-precision-recall-and-f1-of-every-system).

Of the two baselines, rules are clearly better on synthetic. On AMI both are near zero: AMI's actions are summary sentences about whole discussions, said indirectly in the meeting. Why AMI is low for every system, with examples: [docs/ACTION_ITEMS.md, section 7](docs/ACTION_ITEMS.md#7-why-ami-scores-are-low). Breakdowns (all groups small): [docs/ACTION_ITEMS.md](docs/ACTION_ITEMS.md#breakdowns).

**Setup:** the quick start (section 4). The synthetic data's commit is in main's history. Both models download on the first run (about 1.7 GB).

**The one command** (smoke test: both baselines on 2 AMI dev meetings and 1 synthetic dev meeting, scored, under 2 minutes; 20 s on an Apple M5 after the download, 9 s cached):

```bash
.venv/bin/python 3_action_items/run.py --smoke
```

You should see these F1 scores, the same on Apple MPS and on CPU: rules 0.333 and zero-shot 0.200 on the AMI smoke meetings, rules 0.600 and zero-shot 0.182 on the synthetic one. Matching uses the LLM judge's saved verdicts ([`results/judge_cache.jsonl`](6_evaluation/action_items/results/judge_cache.jsonl)), so no API key is needed. Only items that aren't in that file yet (from a changed baseline or new data) need `GEMINI_API_KEY` in `.env`. Each run prints `WARNING: N uncommitted file(s)`, and the files it lists are the log lines of your own earlier runs (section 4, "Good to know").

**Full runs** (Apple M5, MPS; first time / cached):

| Stage | Command | Time |
|---|---|---|
| Final numbers: both baselines, AMI eval + synthetic test | `.venv/bin/python 3_action_items/run.py --split final` | 4.5 min / 12 s |
| One baseline, one split | `.venv/bin/python 3_action_items/run.py --baseline rules --data ami --split eval` | rules about 1 s; zero-shot 205 s (AMI eval), 49 s (synthetic test) |
| Dev runs | `.venv/bin/python 3_action_items/run.py --split dev` | about 4 min / 11 s |
| Tuning (dev only) | `.venv/bin/python 3_action_items/tuning/tune.py rules` and `... tuning/tune.py zeroshot` | 45 s; zero-shot 85 min / 51 s |
| Match threshold (dev only) | `.venv/bin/python 6_evaluation/action_items/calibrate.py` | about 5 s |
| Tables from the log | `.venv/bin/python 6_evaluation/action_items/report.py` | instant |
| Tests | `.venv/bin/python -m pytest 3_action_items 6_evaluation/action_items` (run apart from `1_ingestion/tests`: both folders have a `settings.py`) | about 11 s with caches (includes the timed smoke test) |

Add `--no-log` to keep a run out of the log. Every run logs commit, data hashes, config and config hash, model revisions, hardware, Python and package versions, and the metrics with breakdowns: [`6_evaluation/action_items/results/results_log.jsonl`](6_evaluation/action_items/results/results_log.jsonl). Per-meeting matches are in `results/runs/`, and the predicted items are in `results/predictions/`.

**The LLM** writes its action items together with the summary, in the same call (`2_summarization/llm/summarizer.py`, the band prompt, live mode, 120 s). Its test runs keep every meeting's items, so scoring them needs no API calls:

```bash
.venv/bin/python 3_action_items/llm/score_llm.py --runs-dir 2_summarization/tuning/results/eval_band_rerun --no-log   # the final runs: 5 seeds x (AMI eval, synthetic test), about 10 s
```

It ends with the mean over seeds: `ami eval (5 seeds): precision 0.343  recall 0.213  f1 0.256` and `synthetic test (5 seeds): precision 0.929  recall 0.809  f1 0.864`. Leave out `--no-log` to log the runs like the baselines. Leave out `--runs-dir` to score the Week 11 runs (`eval_band/`, the table above), but then logging them makes them the newest lines, which the deploy gate reads.

The LLM is best on both datasets. Final numbers ([section 9](#9-final-demo-the-deployed-app)): F1 0.86 vs 0.70 for rules on synthetic, and 0.26 vs 0.12 (zero-shot) and 0.10 (rules) on AMI, where every system is low. In Week 11 (the table above) the numbers were 0.87 vs 0.66, and 0.16 vs 0.09. Its edge-case breakdown is empty: that needs `source_line_ids`, which only the meeting page adds.

**Scoring any other system the same way:**
1. Export the exact transcripts the baselines read, with the same line ids:
   `.venv/bin/python 6_evaluation/action_items/export_meetings.py --data ami --split eval --out 5_data/processed/ami_eval.json`
2. Write `{"meetings": {"<meeting id>": {"items": [{"text": ..., "owner": ..., "due": ...}]}}}` (`task` works in place of `text`).
3. Score it: `.venv/bin/python 6_evaluation/action_items/score.py --data ami --split eval --predictions my_system.json --name my_system`, and the same for `--data synthetic --split test`. Then `report.py` adds its rows.

Details: [docs/ACTION_ITEMS.md section 5](docs/ACTION_ITEMS.md#5-scoring-another-system-eg-the-llm).

## 9. Final demo (the deployed app)

The deployed app runs the last commit someone deployed. Nothing deploys by itself; **Actions → Ops → status** shows which commit runs. How it's built and deployed: [`deploy/README.md`](deploy/README.md).

**1. Open it:** https://liveminutes.duckdns.org/live. To check that it's up without signing in, run `curl https://liveminutes.duckdns.org/health`, which should print `ok`.

**2. Sign in:** `/live` sends you to Google sign-in.
- Only the Google accounts on the team's list (`allowed_emails`) can sign in. Others get "403 Forbidden": ask the team to add yours.
- Participants never sign in (step 4).

**3. Send the bot:** on `/live`, press **Send bot to a meeting** and paste the meeting link (Google Meet or Teams). Then pick:
- **Gemini key:** **Paid** (the default) or **Free** (about 500 updates a day).
- **Live notes update every:** **30 seconds** (the default) or **120 seconds** (what the test numbers below measured, and a quarter of the Gemini calls).

Press **Send bot**. Admit "LiveMinutes" from the lobby (20 to 60 s), and everyone types `yes` in the meeting chat. Nothing is kept until everyone has said yes.

**4. See the live notes:**
- **Organizer:** click the meeting on `/live`, which opens your organizer view (`/live/<meeting>`). The transcript appears as people talk.
- **Updates:** the summary and action items update once per interval, starting one interval after people start talking. A countdown under **Summary** shows when, and the model chip reads `Model: gemini-3.5-flash-lite`.
- **Participants:** the bot posts one chat message with a link and a 6-character code. Participants open the link, type the code and pick their name.

**5. Approve the minutes.** Approval opens once the meeting has ended and its last notes update is done (a few seconds).
- **End the meeting:** the organizer's **Stop LiveMinutes** button in the meeting header makes the bot leave. Ending the call works too.
- **Approve:** each attendee presses **Approve minutes** in the minutes bar ("Approved by 2 of 4 · waiting for …"). After the last one it turns green, **Approved by everyone**, and the minutes lock.
- **Force approve:** the organizer can close the approval early with whoever approved so far.
- **Export and print:** **Export** downloads Markdown, and **Print or save as PDF** prints the minutes.

All the approval rules: [docs/UI.md section 3.3](docs/UI.md).

**No meeting at hand:** **Start demo meeting** on `/live` plays a scripted 5-minute meeting, with consent, the live transcript and notes updates, without a bot.

**6. Roll back to the baselines, and back to Gemini.** You need write access to the GitHub repo. The switch changes every meeting running at that moment, so warn anyone else who is in one.
1. **Switch:** on GitHub, go to **Actions → Notes engine → Run workflow**, pick engine **`baseline`**, and press **Run workflow**. The run's log (the switch step) shows the server's answer: `{"engine": "baseline", "enabled": true, "model": "baseline:TextRank + rules", ...}`.
2. **What changes:** on a running meeting, the model chip turns amber, **Fallback: TextRank + rules**, within a second and with no reload.
   - From the next update, TextRank writes the summary and the phrase rules write the action items. Each item shows **Owner unclear**, and participants set the owner with Edit.
   - No Gemini calls are made. A demo meeting shows the baseline notes too, so a demo shows the rollback.
3. **Switch back:** run the same workflow with **`llm`**. The answer is `{"engine": "llm", "enabled": true, "model": "gemini:gemini-3.5-flash-lite", ...}`. Gemini continues from the notes as they are, the baseline's: the action items Gemini wrote before the switch don't come back (a known limitation). Items someone already edited, approved or deleted are kept.

From a computer with `gcloud` signed in: `deploy/scripts/notes_engine.sh baseline` and `deploy/scripts/notes_engine.sh llm`. With no argument, it shows which engine runs. Details: [deploy/README.md, Rollback](deploy/README.md#rollback). The same switch is tested on a local meeting page by the browser tests (section 5, "Unit tests").

**The numbers on the slides** (test splits; n = 20 meetings per dataset; the brackets are 95% bootstrap intervals over meetings):

| | AMI eval | Synthetic test |
|---|---|---|
| Summary, Gemini (5 runs): ROUGE-1 / BERTScore | 0.416 / 0.863 | 0.497 / 0.876 |
| Action items, Gemini (5 seeds pooled): precision / recall / F1 | 0.34 / 0.21 / 0.26 [0.09, 0.40] | 0.93 / 0.81 / 0.86 [0.82, 0.91] |
| Action items, rules | 0.07 / 0.19 / 0.10 [0.03, 0.16] | 0.62 / 0.80 / 0.70 [0.63, 0.76] |
| Action items, zero-shot | 0.09 / 0.23 / 0.12 [0.06, 0.17] | 0.53 / 0.43 / 0.48 [0.42, 0.53] |
| Wrong owner on the Storyboard B People slice, Gemini (5 seeds) | n/a | 2.3% [0.0%, 5.7%] |

**Where they come from** (all logged in the repo; checking them runs no model and calls no API):
- **Summaries:** the release runs in [`2_summarization/tuning/results/eval_band/`](2_summarization/tuning/results/eval_band/) ([RELEASE_PLAN.md section 6](RELEASE_PLAN.md#6-update-after-week-11-gemini-prompt-tuned-2026-12-03)).
  - `.venv/bin/python deploy/gate/gate.py --engine llm --no-record` prints the summary scores it reads (0.416, 0.863, 0.497, 0.876).
  - It also prints the action-item F1 as the mean over seeds (0.256, 0.864).
- **Action items:** the newest lines of [`6_evaluation/action_items/results/results_log.jsonl`](6_evaluation/action_items/results/results_log.jsonl), scored with the split gold and the LLM judge ([docs/ACTION_ITEMS.md section 9.4](docs/ACTION_ITEMS.md#94-test-scored-once)). Pooled over the 5 seeds, Gemini matched 33 of 155 gold items on AMI and 453 of 560 on synthetic. `score_llm.py` above prints the means over seeds.
- **Wrong owner:** run `.venv/bin/python 6_evaluation/action_items/owner_slice.py --report`.
- **AMI:** why its scores are low, with examples of the tasks Gemini missed: [ami_missed_examples.md](6_evaluation/action_items/ami_missed_examples.md).

**The same table on the smoke subset, in one command** (no API key or `.env` needed; nothing is logged):

```bash
.venv/bin/python 6_evaluation/smoke_table.py
```

- **What it runs** ([`6_evaluation/smoke_table.py`](6_evaluation/smoke_table.py)), all on dev meetings, live mode (120 s pieces), seed 42:
  - **Summaries** (3 AMI + 3 synthetic smoke meetings): Gemini, TextRank and BART, ROUGE-1 and BERTScore.
  - **Action items** (2 AMI + 1 synthetic smoke meetings, the LLM judge): Gemini, rules and zero-shot, and Gemini's wrong-owner rate on the People slice. Gemini's items come from the same calls as its summaries.
  - **Knowledge base** (the 3 AMI smoke meetings; that benchmark is AMI only): every retriever.
- **No key:** Gemini is replayed from its committed calls ([`2_summarization/tuning/results/smoke_band/seed42/llm_cache.jsonl`](2_summarization/tuning/results/smoke_band/seed42/llm_cache.jsonl), made once with the paid key: 41 calls, about 5 cents). A call missing from that file stops the run instead of calling the API. The judge's verdicts come from its committed cache.
- **Time:** about 2.5 min on the macOS machine once the models are downloaded; BART is most of it. The first run also downloads AMI (23 MB) and the models (BART, RoBERTa-large for BERTScore, the zero-shot classifier and bge-small: several GB, section 5).
- **Expected output** (checked from a fresh clone with no API keys; every number must match):

| | AMI smoke | Synthetic smoke |
|---|---|---|
| Meetings: summaries / action items / knowledge base | 3 / 2 / 3 | 3 / 1 / n/a |
| Summary, Gemini (seed 42): ROUGE-1 / BERTScore | 0.375 / 0.865 | 0.515 / 0.883 |
| Summary, TextRank (baseline) | 0.262 / 0.811 | 0.310 / 0.823 |
| Summary, BART | 0.298 / 0.858 | 0.311 / 0.862 |
| Action items, Gemini (seed 42): precision / recall / F1 | 0.29 / 0.40 / 0.33 [0.00, 0.40] | 1.00 / 0.83 / 0.91 [0.91, 0.91] |
| Action items, rules | 0.29 / 0.40 / 0.33 [0.00, 0.40] | 0.75 / 0.50 / 0.60 [0.60, 0.60] |
| Action items, zero-shot | 0.13 / 0.40 / 0.20 [0.00, 0.22] | 0.20 / 0.17 / 0.18 [0.18, 0.18] |
| Wrong owner on the Storyboard B People slice, Gemini (seed 42) | n/a | 0.0% (0 of 5; SY0201a) |
| Knowledge base, BM25: hit@1 / hit@5 / MRR (40 questions) | 0.475 / 0.775 / 0.607 | n/a |
| Knowledge base, vector | 0.375 / 0.550 / 0.487 | n/a |
| Knowledge base, hybrid | 0.425 / 0.875 / 0.592 | n/a |
| Knowledge base, two-stage (the app's) | 0.425 / 0.875 / 0.592 | n/a |

These are 1 to 3 meetings and one seed: a check that a clone runs and gets the same numbers, not results. The brackets are bootstrap intervals over those 1 to 3 meetings, kept only for the layout. The results are the test-split table above.
