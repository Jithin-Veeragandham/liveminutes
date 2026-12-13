# Release plan

Section 0 is the final release. Sections 1 to 5 are the Week 11 plan as handed in, with dated updates; sections 6 and 7 are the changes after Week 11.

Test split: 20 AMI and 20 synthetic meetings. Every summary number is live mode (`recursive`) unless its row says full. The runs are logged in `2_summarization/tuning/results/`: `eval/` (Week 11), `eval_band/seed<N>/` (the `band` prompt's summary scores) and `eval_band_rerun/seed<N>/` (its action-item scores), each with a `results_log.jsonl` and full details in `runs/<run id>.json`.

## 0. Final release (Dec 2026)

- **Final model:** Gemini `gemini-3.5-flash-lite` with the **`band` prompt, for both the summary and the action items**: one call writes both (`2_summarization/llm/summarizer.py`), every 120 s of meeting. Scores: section 6 (summary), section 7 (action items), [MODEL_CARD.md](MODEL_CARD.md).
- **Update interval:** only 120 s was scored. The app also offers 30 s (its default, picked per meeting in Send bot), which is unscored; 120 s is recommended.
- **Fallback:** the baseline engine, tuned TextRank + the phrase rules (`1_ingestion/notes_baseline.py`), with no API calls (section 3).
- **Build:** the `week13-demo` tag.

**Release stages**

| Stage | Who | Status |
|---|---|---|
| 0. Offline evaluation | The team, on the AMI and synthetic test splits | Done (sections 2, 6 and 7) |
| 1. Local and Demo mode | The team, on laptops; Demo mode needs no meeting | Done |
| 2. Closed pilot | Organizers on the sign in allow list (`allowed_emails`, [deploy/README.md](deploy/README.md)) plus the participants they invite | Live since early December |
| 3. Wider use | Anyone | Not started. Needs a score at 30 s and transcription error tests on real calls |

**Promotion gate.** Every deploy (`deploy/scripts/deploy.sh` or the Deploy action) first runs `deploy/gate/gate.py` on the logged test runs of the engine being deployed; nothing is re-run. Thresholds are in `deploy/gate/gate.json`. The deploy is blocked unless every check passes, or someone overrides it with a reason after approval in the `gate-override` environment (recorded in `deploy/gate/overrides.jsonl`). "At least" means ≥.

- **Gemini engine** (`--engine llm`, 27 checks). Candidate: "Gemini, band prompt (new)", live 120 s.
  - **fresh** (2): the prompt, schema and settings have the fingerprint the runs were measured on (`ab4f1207c692851e`), and the VM deploys the model they were measured with (`deploy/vm/up.sh`).
  - **summary** (4): ROUGE-1 and BERTScore at least the TextRank default baseline's (live 120 s), AMI and synthetic.
  - **storyboard** (12): on the B slice (Time / People / Intent), ROUGE-1 and BERTScore at least TextRank tuned's and BART tuned's, both live 120 s, tolerance 0.
  - **regression** (4): ROUGE-1 and BERTScore at most 0.005 below the previous release, "Gemini, v0 prompt (release)", AMI and synthetic.
  - **fairness** (1): AMI ROUGE-1 gap between all-male, all-female and mixed meetings at most 0.05.
  - **action items** (4): mean F1 over seeds (newest run per seed) at least the rules' and zero-shot's, AMI eval and synthetic test.
- **Baseline engine** (`--engine baseline`, 10 checks). Candidate: "TextRank tuned", full mode (what the live engine ends with).
  - **fresh** (1): the TextRank and rules code and settings have the measured fingerprint (`ce59af68bd8398f1`).
  - **summary** (4): ROUGE-1 and BERTScore at least the TextRank default's (live 120 s), AMI and synthetic.
  - **storyboard** (3): B slice ROUGE-1 at least the TextRank default's.
  - **action items** (2): rules F1 at least 0.05 (AMI) and 0.6 (synthetic).

The Gemini checks are section 2's decision rule, with three differences: ROUGE-1 and BERTScore must both hold (section 2 let BERTScore decide; with `band`, Gemini leads on both, section 6); the BART rival is BART tuned at 120 s, not 180 s; and the fresh, regression, fairness and action-item checks are added. More: [deploy/README.md, "The deploy gate"](deploy/README.md#the-deploy-gate).

## 1. Release candidate

- **Model:** Gemini `gemini-3.5-flash-lite`, live mode, notes updated every 120 s of meeting.
- **Prompt and pipeline:** `2_summarization/llm/summarizer.py`. The calls are in `2_summarization/llm/providers.py`.
- **Config:**
  - `LLM` in `2_summarization/settings.py`: 6 context lines, effort `medium`, `max_tokens` 16000. Summary length is the train split's average: 160 words for AMI, 199 for synthetic. *Update (Dec 2026): superseded by the `band` prompt's length range (section 6).*
  - Overridden by `2_summarization/tuning/configs/llm_live_120s.json`: `chunk_seconds` 120, `min_seconds_between_calls` 5.
  - Provider and model come from `.env`: `LIVEMINUTES_LLM_PROVIDER=gemini`, `LIVEMINUTES_LLM_MODEL=gemini-3.5-flash-lite`, `GEMINI_API_KEY=...`. The code's default is Anthropic.
- **Commit:** the `week11-release` tag. *Update (Dec 2026): the final build is the `week13-demo` tag (section 0).*
- **Prompt caveat:** the Gemini numbers were measured with the prompt at `ab5eaff`. The tagged prompt has one reworded instruction about `<earlier_lines>` (the split-task fix from #13). The reworded prompt hasn't been scored yet. *Update (Dec 2026): replaced by the `band` prompt, scored at `2f1b6bc` (section 6).*
- **Interval caveat:** the meeting bot's live notes update every 30 s (`NOTES_INTERVAL_S` in `1_ingestion/settings.py`). Only 120 s was scored with Gemini. *Update (Dec 2026): the organizer now picks 30 s (the default) or 120 s per meeting in Send bot.*
- **Fallback:** the default TextRank baseline with `2_summarization/tuning/configs/textrank_default_live_120s.json` (the slide 3 baseline). *Update (Dec 2026): the deployed fallback is the baseline engine, tuned TextRank + the phrase rules (section 3).*
  - The tuned TextRank row below is shown for comparison only.

## 2. Why

> Decision rule (Week 7 card, written before any run): 1) Filter: keep the architectures that beat the baseline on the summary metrics. 2) Pick: the one with the fewest incorrect summaries on the Storyboard B slice. 3) Check: the LLM wins only if it beats both other architectures on that slice. Fallback, if no architecture qualifies: the TextRank baseline. Changed at reporting time, and disclosed: BERTScore is the deciding summary metric, and the B slice is measured with ROUGE-1 and BERTScore instead of a count of incorrect summaries.

**How Gemini passes each step, with BERTScore deciding:**
1. **Filter.** The baseline (TextRank default) scores 0.806 on AMI and 0.829 on synthetic. All three architectures beat it on both datasets: TextRank tuned 0.818 / 0.839, BART tuned 0.852 / 0.859, Gemini 0.859 / 0.866. So all three are kept.
2. **Pick.** On the B slice, Gemini has the highest BERTScore in every group:

   | Group | Gemini | BART tuned | TextRank tuned |
   |---|---|---|---|
   | Time | **0.8645** | 0.8580 | 0.8360 |
   | People | **0.8675** | 0.8620 | 0.8399 |
   | Intent | **0.8644** | 0.8520 | 0.8390 |

3. **Check.** So the LLM beats both other architectures on that slice, and Gemini is the release candidate. The fallback isn't needed.

The BART and TextRank slice numbers come from their seed-42 synthetic runs (`20261120T095825Z`, `20261121T153923Z`), grouped as in the B slice table below.

| Live mode, test split | AMI ROUGE-1 | AMI BERTScore | Synthetic ROUGE-1 | Synthetic BERTScore |
|---|---|---|---|---|
| TextRank, default (baseline, 120 s) | 0.229 | 0.806 | 0.334 | 0.829 |
| TextRank, tuned (120 s) | 0.312 | 0.818 | 0.417 | 0.839 |
| BART, tuned (180 s) | 0.350 | 0.852 | 0.355 | 0.859 |
| **Gemini (120 s), mean of seeds 42–46** | 0.305 | **0.859** | 0.375 | **0.866** |

- **Gemini passes with BERTScore deciding.** It has the highest BERTScore on both datasets.
- **It is below tuned TextRank on ROUGE-1** on both (0.305 vs 0.312, and 0.375 vs 0.417). With ROUGE-1 deciding instead, tuned TextRank would win the Pick step: its B slice ROUGE-1 is 0.413 / 0.423 / 0.413 (Time / People / Intent), against Gemini's 0.363 / 0.391 / 0.352. Gemini does beat the default TextRank baseline on both metrics.
- **Gemini's row is preliminary** until its prompt is tuned. TextRank and BART were tuned on the dev split; Gemini wasn't.
- **B slice** (Gemini, synthetic, mean of 5 seeds), ROUGE-1 / BERTScore:

  | Group | Edge cases in it | Meetings | Score |
  |---|---|---|---|
  | Time | plan change, self-correction, interleaved topics, reassigned or dropped, action removed | 13 | 0.363 / 0.8645 |
  | People | absent person discussed, task to an absent person, offered then taken by someone else, vague owner | 14 | 0.391 / 0.8675 |
  | Intent | sarcasm as fact, unagreed decision, off-topic tangent | 7 | 0.352 / 0.8644 |

  Each meeting has two edge-case labels, so the groups overlap.

## 3. Rollback

- **Meeting bot:** set `LIVE_NOTES=0` in `.env`, then run `dc up -d` from `1_ingestion/` (README section 7). The live notes stop, and new meetings show the labelled sample data instead. The bot has no TextRank path.
  - *Update (Dec 2026): replaced.* The bot now has a baseline engine (tuned TextRank + the phrase rules, `1_ingestion/notes_baseline.py`). The rollback switches the live notes to it with no restart: `deploy/scripts/notes_engine.sh baseline`, the "Notes engine" GitHub Action, or `POST /live/api/notes-engine` (`deploy.sh --engine baseline` at deploy time). A daily drift check also switches to it by itself on an alarm, and emails the alert address (`MONITORING.md`). The code rolls back with `deploy/scripts/deploy.sh --ref <commit>`. Details: `deploy/README.md`, "Rollback".
- **Scored summaries:** `.venv/bin/python 2_summarization/run.py --model textrank --params 2_summarization/tuning/configs/textrank_default_live_120s.json`

## 4. Before the Final Showcase

- **Tune Gemini's prompt** on the dev split, then re-score on test to complete its row. **Done 2026-12-03: see section 6.**
- **Carry earlier facts forward between updates in live mode.** Today, later rewrites drop facts like who is absent or which plan was replaced.
- **Dropped:** more Gemini seeds. The spread over 5 seeds is already about ±0.01 ROUGE-1 (`2_summarization/tuning/results/gemini_seed_spread.md`).

## 5. Reproduce

**How to run:**
- Run from the repo root.
- Add `--results-dir <a new folder>` to keep the committed log unchanged. The logged runs used `--results-dir 2_summarization/tuning/results/eval`.
- TextRank, BART and Gemini seed 42 ran on Windows. On macOS, TextRank's AMI ROUGE-1 comes out about 0.002 lower (3 of 20 meetings differ).

**TextRank default, 120 s** (`20261123T013608Z`, `20261123T013638Z`):
```
.venv/bin/python 2_summarization/run.py --model textrank --split eval --mode recursive --params 2_summarization/tuning/configs/textrank_default_live_120s.json --tag default_every120s --seed 42 --bertscore
```

**TextRank tuned, 120 s** (`20261121T153848Z`, `20261121T153923Z`). The earlier best settings aren't in a params file, so the command writes one first:
```
echo '{"recursive": {"words_scale": 1.5, "min_line_words": 16, "clean": true, "speaker_names": true, "chunk_seconds": 120, "buffer": 1.0}}' > /tmp/textrank_tuned_120s.json && .venv/bin/python 2_summarization/run.py --model textrank --split eval --mode recursive --params /tmp/textrank_tuned_120s.json --seed 42 --bertscore
```

**BART tuned** (`20261120T093839Z`, `20261120T095825Z`). This takes hours on a CPU:
```
.venv/bin/python 2_summarization/run.py --model bart --split eval --mode recursive --params 2_summarization/tuning/results/bart_best.json --seed 42 --bertscore
```

**Gemini, one seed.** Run it for N = 42 to 46; seed 42's runs are `20261121T090614Z` and `20261121T091951Z`.
- Use a new `--results-dir` for each seed. run.py's call cache (`llm_cache.jsonl`) ignores the seed, so seeds that share a folder reuse each other's answers.
- Each seed costs about $0.40.
- Gemini is sent no seed, so reruns vary by about ±0.01.
- To score the exact prompt that was measured, first run `git checkout ab5eaff`.
```
.venv/bin/python 2_summarization/run.py --model llm --split eval --mode recursive --params 2_summarization/tuning/configs/llm_live_120s.json --tag 120s --seed N --bertscore --results-dir /tmp/gemini_seedN
```

**Gemini mean of 5 seeds**, from the log:
```
.venv/bin/python -c "import json,statistics as s; r=[json.loads(l) for l in open('2_summarization/tuning/results/eval/results_log.jsonl')]; [print(d, *['%.3f' % s.mean(x['metrics_mean'][k] for x in r if x['model']=='llm' and x['mode']=='recursive' and x['dataset']==d) for k in ('rouge1','bertscore_f1')]) for d in ('ami','synthetic')]"
```

**B slice**, from the 5 synthetic run files:
```
.venv/bin/python - <<'EOF'
import glob, json, statistics as s
G = {"Time": {"PLAN_CHANGE", "SELF_CORRECTION", "INTERLEAVED_TOPICS", "REASSIGNED_OR_DROPPED", "ACTION_REMOVED"},
     "People": {"ABSENT_DISCUSSED", "TASK_TO_ABSENT", "OFFERED_TAKEN_BY_OTHER", "VAGUE_NO_OWNER"},
     "Intent": {"SARCASM_AS_FACT", "UNAGREED_DECISION", "OFF_TOPIC_TANGENT"}}
runs = [json.load(open(f)) for f in glob.glob("2_summarization/tuning/results/eval/runs/*_llm_120s_synthetic_eval_recursive_1seeds.json")]
pm = [list(r["per_seed_runs"].values())[0]["per_meeting"] for r in runs]
for g, tags in G.items():
    ms = [m for m, v in runs[0]["meeting_groups"].items() if {t.split("_", 1)[1] for t in v["scenario"]} & tags]
    print(g, len(ms), *["%.4f" % s.mean(s.mean(p[m][k] for m in ms) for p in pm) for k in ("rouge1", "bertscore_f1")])
EOF
```

## 6. Update after Week 11: Gemini prompt tuned (2026-12-03)

The Week 11 decision above is unchanged; this section adds the tuned prompt. Details, every variant and the dev
results: [`2_summarization/tuning/README.md`, "Prompt tuning"](2_summarization/tuning/README.md#prompt-tuning-gemini-live-mode).

- **What changed:** the `band` prompt, now the pipeline's only prompt (scored at `2f1b6bc`; the variants that lost
  are in `2_summarization/tuning/prompt_archive/`). Instead of "stay under 160 words", it asks for the train
  split's 25th–75th percentile of human summary length (AMI 132–191 words, synthetic 173–221), shorter early in the
  meeting. Live summaries went from about 77 words to about 165 on AMI.
- **How it was chosen:** 8 prompt variants on small dev subsets (12 AMI + 10 synthetic meetings, compared meeting by
  meeting); `band` beat the Week 11 (v0) prompt on ROUGE-1 in 10 of 12 and 9 of 10 meetings. Then scored on test once.
- **Release candidate:** Gemini `gemini-3.5-flash-lite`, live 120 s, `band` prompt. The bot uses it after
  `dc up -d --build liveminutes-bridge` on a laptop. On Google Cloud it ships with `deploy/scripts/deploy.sh` (or the
  Deploy action), which first runs the deploy gate (`deploy/gate/gate.py`: section 2's decision rule on the
  logged test runs; section 0 and `deploy/README.md`). Live meetings have no train split, so they use AMI's range, 132–191 words.

All models, test split, 5 seeds for Gemini (ROUGE-1 / BERTScore; `2_summarization/tuning/all_models_table.py`):

| Model | Mode | AMI | Synthetic | B: Time | B: People | B: Intent |
|---|---|---|---|---|---|---|
| TextRank default (baseline) | live 120 s | 0.229 / 0.806 | 0.334 / 0.829 | 0.333 / 0.828 | 0.334 / 0.829 | 0.321 / 0.826 |
| TextRank tuned | live 120 s | 0.312 / 0.818 | 0.417 / 0.839 | 0.413 / 0.836 | 0.423 / 0.840 | 0.413 / 0.839 |
| BART tuned | live 120 s | 0.370 / 0.850 | 0.355 / 0.856 | 0.355 / 0.857 | 0.357 / 0.857 | 0.358 / 0.853 |
| BART tuned | live 180 s | 0.350 / 0.852 | 0.355 / 0.859 | 0.350 / 0.858 | 0.366 / 0.862 | 0.348 / 0.852 |
| Gemini, v0 prompt (Week 11 release) | live 120 s | 0.305 / 0.859 | 0.375 / 0.866 | 0.363 / 0.864 | 0.391 / 0.868 | 0.352 / 0.864 |
| **Gemini, band prompt** | **live 120 s** | **0.416 / 0.863** | **0.497 / 0.876** | **0.497 / 0.874** | **0.502 / 0.877** | **0.497 / 0.875** |
| TextRank tuned | full | 0.321 / 0.820 | 0.419 / 0.840 | 0.415 / 0.837 | 0.424 / 0.841 | 0.411 / 0.839 |
| BART tuned | full | 0.386 / 0.853 | 0.387 / 0.859 | 0.383 / 0.858 | 0.393 / 0.861 | 0.392 / 0.856 |
| Gemini, v0 prompt (Week 11 release) | full | 0.383 / 0.868 | 0.434 / 0.874 | 0.426 / 0.873 | 0.448 / 0.876 | 0.442 / 0.874 |

- **The decision rule now holds with either metric.** Section 2's caveat was that with ROUGE-1 deciding, tuned
  TextRank would win. With `band`, Gemini is best on ROUGE-1 too: 0.416 vs 0.312 (AMI), 0.497 vs 0.417 (synthetic),
  and 0.497–0.502 vs 0.413–0.423 on the B slice.
- **Live now matches or beats the full-meeting run on ROUGE-1** (0.416 vs 0.383, 0.497 vs 0.434). On AMI BERTScore,
  full mode is still higher (0.868 vs 0.863).
- **Seeds:** ± 0.011 (AMI) and ± 0.005 (synthetic) ROUGE-1; every seed beats the v0 prompt's mean.
- **Caveats:** part of the ROUGE gain is length. Facts can still be lost between updates (a task offered by one
  person and taken by another, for example); prompt rules that tried to keep them made the model ignore the word
  limit, so that is the next fix, in code. Gemini wasn't scored with `band` in full mode.

**Reproduce** one seed (N = 42 to 46; a fresh run calls Gemini, about 430 calls):
```
.venv/bin/python 2_summarization/run.py --model llm --split eval --mode recursive --params 2_summarization/tuning/configs/llm_live_120s.json --tag band --seed N --bertscore --results-dir 2_summarization/tuning/results/eval_band/seedN
```


## 7. Update after Week 11: action items scored again (2026-12-07 and 08)

Sections 1 to 6 have no action-item numbers; the Week 11 ones are in [docs/ACTION_ITEMS.md](docs/ACTION_ITEMS.md). After Week 11, three changes were made to how action items are scored, and the final numbers come from a new 5-seed run. Details and every number: [docs/ACTION_ITEMS.md, section 9](docs/ACTION_ITEMS.md#9-changes-after-week-11).

- **What changed:** one gold item per task (“split gold”), and matching by an LLM judge (`gemini-3.6-flash`) instead of cosine similarity. A third change, a new Gemini prompt for tasks, was tried on dev and not kept.
- **Final runs:** Gemini with the final (`band`) prompt, live 120 s, 5 seeds (42–46), in `2_summarization/tuning/results/eval_band_rerun/seed<N>/` (run at `1aee9b0`, scored at `d31c962`).
- **Final action-item F1 (test, 5 seeds pooled):** 0.26 [0.09, 0.40] on AMI and 0.86 [0.82, 0.91] on synthetic; wrong owner on the People slice 2.3% [0.0%, 5.7%]. These are the numbers in the [README, section 9](README.md#9-final-demo-the-deployed-app).
- **Reproduce** (no API calls; reads the saved runs and the judge’s saved answers):
  ```
  .venv/bin/python 3_action_items/llm/score_llm.py --runs-dir 2_summarization/tuning/results/eval_band_rerun --no-log
  .venv/bin/python 6_evaluation/action_items/owner_slice.py --report
  ```
