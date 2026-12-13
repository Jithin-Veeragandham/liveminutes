# Hyperparameter search (TextRank and BART)

Finds better settings for the two non-LLM summarizers. Everything the search produces is logged in this folder
(`results/`), and nothing here writes to `6_evaluation/summarization/results/`.

**No test leakage.** The searches only score the **dev** splits of both datasets (AMI and synthetic). The test
splits are scored once at the end, with the default settings and with the best settings side by side, by
`run.py --results-dir 2_summarization/tuning/results/eval`.

**Objective.** For each dataset, the mean over its dev meetings of (ROUGE-1 + ROUGE-2 + ROUGE-L) / 3. Then the
mean of the two datasets, so each counts equally.

## Files

| File | What it does |
|---|---|
| `common.py` | Dev meetings of both datasets, scoring, and the trial log (resumable: done trials are skipped) |
| `tune_textrank.py` | Full grid in full mode, plus random recursive-mode trials. Parallel, a few minutes |
| `tune_bart.py` | Staged search on 5 + 5 dev meetings, with every BART generation cached in `cache/` (gitignored). Takes hours on a CPU |
| `all_models_table.py` | Test-split table of every model, full vs live, with the B slice, feature tiers and AMI gender groups, read from the logs |
| `configs/llm_live_120s.json` | LLM in live mode, notes updated every 120 s (the release setup) |
| `configs/textrank_default_live_120s.json` | Default TextRank in live mode, 120 s: the baseline |
| `scripts/tune_and_eval_textrank_bart.sh` | TextRank test evals (default vs tuned, both modes), then the BART search, then BART test evals |
| `scripts/eval_llm_live.sh` | LLM live-mode test eval, 5 seeds, one results folder per seed. Retries after a quota stop; every call is saved, so it resumes |
| `scripts/eval_update_intervals.sh` | Every model at the same update intervals (30–300 s), test split |
| `scripts/eval_textrank_capped.sh` | TextRank with summaries capped at the human length, both modes and every interval |
| `prompt_archive/` | The LLM prompt variants that lost, their params and the small paired dev comparison. See "Prompt tuning (Gemini, live mode)" below |

**Renamed on 2026-12-03** (older log entries and run files still show the old paths):

| Old path (in `2_summarization/tuning/`) | New path |
|---|---|
| `llm_120s.json` | `configs/llm_live_120s.json` |
| `textrank_live_120s.json` | `configs/textrank_default_live_120s.json` |
| `overnight.sh` | `scripts/tune_and_eval_textrank_bart.sh` |
| `llm_recursive.sh` | `scripts/eval_llm_live.sh` (now: current prompt, 5 seeds, `results/eval_band/seed<N>/`) |
| `interval_sweep.sh` | `scripts/eval_update_intervals.sh` |
| `textrank_capped_eval.sh` | `scripts/eval_textrank_capped.sh` |
| `final_table.py` | `all_models_table.py` |
| `prompt/*.json`, `prompt_dev_eval.py`, `prompt_dev_table.py` | `prompt_archive/` |

## What is logged (`results/`)

| File | Contents |
|---|---|
| `textrank_trials.jsonl`, `bart_trials.jsonl` | One line per trial: params, objective, and per dataset the ROUGE-1/2/L/SU4 means, summary length, **every meeting's scores**, **scores per group** (AMI gender / non-native mix; synthetic feature tier / scenario) and the gap between groups. BART trials also keep every summary |
| `textrank_best.json`, `bart_best.json` | Best settings per mode, read by `run.py --params` |
| `textrank_best_capped.json`, `textrank_report*.json` | Capped variant of the best TextRank settings; default vs best trial per mode |
| `interval_params/` | Params written by `scripts/eval_update_intervals.sh` (each model's tuned settings, interval changed) |
| `*.log` | Console output of the scripts. Gitignored |
| `eval/results_log.jsonl`, `eval/runs/` | Test-split runs of `run.py` (default and tuned TextRank and BART, the Week 11 LLM runs): the same record as the main results log, with seeds, hashes and groups |
| `eval_band/seed<N>/` | The LLM's live-mode test runs with the current prompt, one folder per seed |
| `eval_band_rerun/seed<N>/` | The final rerun of the same setup (Dec 2026, commit `1aee9b0`): its action items are the final action-item scores ([docs/ACTION_ITEMS.md, 9.4](../../docs/ACTION_ITEMS.md#94-test-scored-once)) |
| `dev_actions/band/`, `dev_actions/rolelist/` | Dev runs comparing the release prompt with a prompt that hands out tasks as a list (not kept; [docs/ACTION_ITEMS.md, 9.3](../../docs/ACTION_ITEMS.md#93-change-3-geminis-prompt-tasks-handed-out-as-a-list-not-kept)) |
| `prompt_dev/<variant>/` | Dev results of the prompt comparison (`small_ami.json`, `small_synthetic.json`) |
| `gemini_seed_spread.md` | Spread of the Week 11 LLM runs across seeds 42–46 |
| `**/llm_cache.jsonl` | Every LLM call (prompt and reply), for resuming and replaying. Gitignored |

## Commands (from the repo root)

```
python 2_summarization/tuning/tune_textrank.py
bash 2_summarization/tuning/scripts/tune_and_eval_textrank_bart.sh          # Git Bash on Windows
python 2_summarization/run.py --model textrank --split eval --params 2_summarization/tuning/results/textrank_best.json
bash 2_summarization/tuning/scripts/eval_llm_live.sh                        # LLM, live 120 s, 5 seeds (~430 calls each)
python 2_summarization/tuning/all_models_table.py
```

## Search spaces

**TextRank:**
- `words_scale`: summary budget × the train split's average summary length.
- `min_line_words`: shortest line kept.
- `clean`: drop fillers and stutters.
- `speaker_names`: prefix lines with the role.
- Recursive only: `chunk_seconds` and `buffer`.

**BART** (defaults are today's behaviour; see `baselines/bart.py`):
- Full mode:
  1. `window_seconds` × `window_max_tokens`;
  2. `final_max_tokens` × `final_min_tokens`;
  3. `length_penalty`.
- Recursive mode:
  1. `window_seconds`;
  2. `rec_max_tokens`, `floor_ratio`, `floor_cap` and `length_penalty`.

## Results

Run on 2026-11-19/20, from commit 7cea72e plus uncommitted changes. The best settings are in
`results/textrank_best.json` and `results/bart_best.json`.

### Best settings

| Model, mode | Best settings | Dev objective (default → best) |
|---|---|---|
| TextRank, full | `words_scale` 1.5, `min_line_words` 16, `clean`, `speaker_names` | 0.167 → 0.207 (192-trial grid) |
| TextRank, recursive | same, plus `chunk_seconds` 120, `buffer` 1.0 | 0.152 → 0.199 (310 trials) |
| BART, full | `window_seconds` 60, `window_max_tokens` 100, `final_max_tokens` 150, `final_min_tokens` 120, `length_penalty` 2.0 | 0.213 → 0.266 (23 trials) |
| BART, recursive | `window_seconds` 180, `rec_max_tokens` 300, `floor_ratio` 1.0, `floor_cap` 150 | 0.182 → 0.224 (8 trials) |

What made the difference:
- **Longer summaries.** Both models' default summaries were shorter than the human ones.
- **TextRank:** dropping short lines (under 16 words), which are mostly backchannel and filler.
- **BART:** a much higher minimum length for the final summary (120 tokens, up from 60).

**Caveat on `speaker_names`.** Prefixing lines with the role ("Project Manager: …") helps partly because the
human summaries name the roles too, so the role words add ROUGE overlap. Without it, the best dev objective is
0.192 in full mode and 0.191 in recursive mode, still well above the defaults.

### Test split (scored once, after the search)

TextRank was scored over 20 seeds; it is deterministic, so std = 0. BART was scored with 1 seed, as beam search
is deterministic, and with BERTScore. Each cell is ROUGE-1 / ROUGE-2 / ROUGE-L.

| Model, mode, dataset | Default | Tuned | BERTScore F1 (default → tuned) |
|---|---|---|---|
| TextRank, recursive, AMI | 0.232 / 0.030 / 0.126 | **0.312 / 0.055 / 0.162** | – |
| TextRank, recursive, synthetic | 0.330 / 0.079 / 0.177 | **0.417 / 0.115 / 0.218** | – |
| TextRank, full, AMI | 0.238 / 0.027 / 0.129 | **0.321 / 0.058 / 0.162** | – |
| TextRank, full, synthetic | 0.368 / 0.092 / 0.194 | **0.419 / 0.116 / 0.220** | – |
| BART, recursive, AMI | 0.244 / 0.063 / 0.145 | **0.350 / 0.088 / 0.191** | 0.850 → 0.852 |
| BART, recursive, synthetic | 0.311 / 0.113 / 0.189 | **0.355 / 0.134 / 0.216** | 0.855 → 0.859 |
| BART, full, AMI | 0.304 / 0.084 / 0.178 | **0.386 / 0.095 / 0.206** | 0.854 → 0.853 |
| BART, full, synthetic | 0.320 / 0.123 / 0.210 | **0.387 / 0.139 / 0.233** | 0.859 → 0.859 |

Every ROUGE score improves on the test split. BERTScore stays flat, so the gain comes mostly from length and
coverage rather than from different content. Tuned BART in full mode is now the best non-LLM model on ROUGE-1
for AMI (0.386). On synthetic, TextRank scores higher on ROUGE-1 and ROUGE-L, and BART scores higher on ROUGE-2.

### Groups (test, ROUGE-1)

Small groups (fewer than 2 meeting series) are indicative only.

| Model, mode | AMI: gender-mix gap (default → tuned) | AMI: non-native gap (default → tuned) | Synthetic: feature-tier gap (default → tuned) |
|---|---|---|---|
| TextRank, recursive | 0.087 → 0.031 | 0.054 → 0.050 | 0.032 → 0.055 |
| TextRank, full | 0.024 → 0.037 | 0.009 → 0.051 | 0.022 → 0.049 |
| BART, recursive | 0.031 → 0.051 | 0.034 → 0.035 | 0.020 → 0.053 |
| BART, full | 0.013 → 0.014 | 0.018 → 0.010 | 0.034 → 0.030 |

- **Tuning raises every group's score.** In some runs the gaps widen, because some groups gain more than others.
- **Tuned BART, full mode, is the most even:** all gaps are 0.03 or less.
- **The non-native comparison is weak.** Only `all_native` has 2 or more series in the test split, so the other
  non-native groups are small and the comparison is only indicative.
- **Synthetic tiers:** F3 (one series) scores highest in the tuned runs.
- **Per-meeting detail** for every run (scores, summaries, groups) is in `eval/runs/*.json` under
  `per_seed_runs[0]`.

### Comparison with the LLM (test, not tuned)

Gemini 3.5 Flash-Lite, scored the same way (1 seed, BERTScore). Full mode is one call per meeting (40 calls in
total). Recursive mode updates the notes every **120 s** (428 calls), not the live bot's 30 s, to fit the free tier's
500 requests a day. This also matches tuned TextRank's 120 s; tuned BART uses 180 s. Each cell is
ROUGE-1 / ROUGE-2 / ROUGE-L; BERTScore is rescaled with the RoBERTa-large baseline 0.831.
This table is seed 42 only, with rescaled BERTScore, unlike the raw BERTScore means over 5 seeds in the
"Prompt tuning" tables below.

| Model, mode | AMI | AMI BERTScore | Synthetic | Synthetic BERTScore |
|---|---|---|---|---|
| TextRank tuned, full | 0.321 / 0.058 / 0.162 | – | 0.419 / 0.116 / 0.220 | – |
| BART tuned, full | 0.386 / 0.095 / 0.206 | 0.129 | 0.387 / 0.139 / 0.233 | 0.166 |
| **Gemini, full** | **0.389** / 0.093 / **0.217** | **0.222** | **0.445 / 0.181 / 0.287** | **0.260** |
| TextRank tuned, recursive | 0.312 / 0.055 / 0.162 | – | 0.417 / 0.115 / 0.218 | – |
| BART tuned, recursive | 0.350 / 0.088 / 0.191 | 0.123 | 0.355 / 0.134 / 0.216 | 0.162 |
| Gemini, recursive (120 s) | 0.305 / 0.071 / 0.179 | 0.166 | 0.381 / 0.140 / 0.243 | 0.207 |

- **Full mode:** Gemini is best on every metric except AMI ROUGE-2, where it ties tuned BART. On BERTScore it is
  the only model above ~0.20, the score another meeting's human summary already gets (one AMI meeting checked).
- **Recursive mode:** Gemini loses ROUGE when it rewrites its notes chunk by chunk. Its summaries are shorter
  (AMI 77 words vs 100 in full mode; target 160) and its ROUGE-1 falls below tuned BART's. Its BERTScore stays
  above BART's. Gemini was not tuned, unlike BART and TextRank. Its prompt and summary length are the obvious
  next things to try (done: see "Prompt tuning" below).
- **Groups (Gemini, recursive):**
  - AMI gender-mix gap 0.042 (all-male lowest, 0.281); non-native gap 0.028.
  - On synthetic, F3 is the weakest tier (0.309; one series, indicative only): F3_TASK_TO_ABSENT 0.288 and
    F3_ACTION_REMOVED 0.314. Notes that are rewritten often seem to drop removed or reassigned items.

## Prompt tuning (Gemini, live mode)

Run on 2026-12-02/03, code at commit `2f1b6bc`. Goal: the release plan's "tune Gemini's prompt on the dev split,
then re-score on test". Live mode (`recursive`, notes updated every 120 s), Gemini `gemini-3.5-flash-lite`, seed 42.

**The problem.** Live summaries were far shorter than the human ones: 77 words on AMI against a 160-word target
(train-split average), 90 against 199 on synthetic. The prompt said "stay under {words} words", which the model read
as a reason to write little. It also lost facts when it rewrote the notes (who is absent, which plan was replaced).

**Variants** (all in [`prompt_archive/variants.py`](prompt_archive/variants.py); length statistics come from the
**train** split only). The pipeline now has only the winner, `band`, as `SYSTEM` in `llm/summarizer.py`:

| Variant | Change from `v0` (the release prompt) |
|---|---|
| `cap` | "use at most {median} words: fewer when the meeting so far doesn't need that many" |
| `cap_p75` | `cap`, with the 75th percentile as the maximum |
| `band` | "aim for {p25} to {p75} words once the meeting has covered enough to fill them (it can be shorter early on); never go over {p75}" |
| `caplight` | `cap` + "when you shorten, cut wording, not facts" |
| `keep`, `capkeep`, `detail`, `ledger` | rules that keep facts across rewrites (absences, replaced plans, open proposals, removed tasks); `detail` asks for specifics; `ledger` adds a `key_facts` list carried between updates |

Train-split lengths (words): AMI median 164, 25th–75th percentile 132–191; synthetic median 200, 173–221.

**Dev results** (`prompt_archive/prompt_dev_eval.py`, the same meetings for every variant, compared meeting by meeting). Small
subsets to save API calls (the free tier allows about 500 calls a day): 4 AMI meetings of one team first, then 8 more
from the other 4 dev teams for the finalists; 10 synthetic meetings, 2 from each dev series, so every edge case is in.

| Variant | AMI R-1 / BERTScore / words | Synthetic R-1 / BERTScore / words | Beats v0 on R-1 (AMI, synthetic) |
|---|---|---|---|
| v0 | 0.323 / 0.8626 / 80 (12 meetings) | 0.390 / 0.8648 / 97 | – |
| **band** | **0.426 / 0.8661 / 177** (12) | **0.489 / 0.8751 / 170** | **10/12, 9/10** |
| cap_p75 | 0.387 / 0.8666 / 110 (12) | 0.468 / 0.8724 / 134 | 10/12, 9/10 |
| cap | 0.352 / 0.8644 / 102 (4) | 0.399 / 0.8636 / 107 | 4/4, 6/10 |
| caplight | 0.330 / 0.8556 / 178 (4) | 0.373 / 0.8631 / 93 | 2/4, 3/10 |
| capkeep | 0.337 / 0.8505 / 366 (4) | – | 4/4 |
| ledger | 0.299 / 0.8464 / 415 (4) | – | 1/4 |
| detail | 0.272 / 0.8405 / 523 (4) | – | 1/4 |

- **Length was the lever.** A target range gives summaries close to the human length; "stay under N" gives half that.
- **Fact-keeping rules backfired.** With any "every fact must survive" rule, flash-lite ignored the word limit
  (366–523 words against 164, even with "the limit wins" stated), and BERTScore fell. Prompt rules alone don't fix
  the facts lost between updates on this model; that needs code (e.g. a structured memory or a second, shortening call).
- **A hard trim in code doesn't help.** Cutting `band` summaries at the 75th percentile, at a sentence boundary,
  changed ROUGE-1 by +0.003 on AMI and -0.001 on synthetic, and it cuts the newest part of the meeting. Not used.
- **`band` won:** best ROUGE-1 on both datasets, best synthetic BERTScore, best in every B slice group.

**Test split, scored once** (all 20 + 20 test meetings, 5 seeds 42–46, the release setup; runs in
`results/eval_band/seed<N>/`, one folder per seed because the call cache ignores the seed):

| Live 120 s, test | AMI R-1 | AMI BERTScore | Synthetic R-1 | Synthetic BERTScore |
|---|---|---|---|---|
| Gemini v0 (release, mean of 5 seeds) | 0.305 | 0.859 | 0.375 | 0.866 |
| **Gemini band (mean of 5 seeds)** | **0.416 ± 0.011** | **0.863 ± 0.001** | **0.497 ± 0.005** | **0.876 ± 0.001** |

B slice (synthetic, ROUGE-1 / BERTScore): Time 0.363 / 0.8645 → **0.497 / 0.874**, People 0.391 / 0.8675 →
**0.502 / 0.877**, Intent 0.352 / 0.8644 → **0.497 / 0.875**. Every seed beats v0's mean. Live `band` also beats
v0's *full*-meeting ROUGE-1 (0.383 / 0.434), which needs the meeting to be over. All models: `all_models_table.py`.

Caveats:
- Part of the ROUGE gain is length: ROUGE rewards matching the reference length. BERTScore rose too, by less.
- The facts lost between updates are still lost (e.g. a task offered by one person and taken by another).
- The release numbers used the prompt at `ab5eaff`; `v0` here includes the later `<earlier_lines>` rewording (#13).

Reproduce (the call caches are gitignored, so a fresh run calls Gemini: about 430 calls, ~$0.50 per seed). `band`
is now the pipeline's only prompt, so the standard 120 s params give the same prompt, byte for byte:
```
.venv/bin/python 2_summarization/run.py --model llm --split eval --mode recursive --params 2_summarization/tuning/configs/llm_live_120s.json --tag band --seed N --bertscore --results-dir 2_summarization/tuning/results/eval_band/seedN
.venv/bin/python 2_summarization/tuning/all_models_table.py
```
The logged runs used `prompt/band.json` at commit `2f1b6bc` (the variants were still in the pipeline then). They
were first made from uncommitted code, then replayed from that commit with the saved calls
(0 API calls, identical summaries, `--no-wait` so the logged config has `min_seconds_between_calls` 0), so
every log line traces to that commit.

