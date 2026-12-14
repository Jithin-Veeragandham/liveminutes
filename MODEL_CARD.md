# Model card: LiveMinutes live notes (final model)

Sections follow Mitchell et al. (2019), “Model Cards for Model Reporting”. Every number here comes from a logged run in this repo; the source is named next to it. Nothing was re-run for this card.

The knowledge base (Ask) has its own section at the end (section 10).

---

## 1. Model details

- **What it is.** One LLM call writes the **live summary and the action items together**, every 120 seconds of a meeting.
  - Model: **`gemini-3.5-flash-lite`** (Google, through its API). Pretrained only; we did no training or fine-tuning.
  - Each call gets the newest 120 s of transcript, 6 lines of earlier context, and the minutes so far. The reply is forced JSON: summary points, and action items with task, owner and due date (`2_summarization/llm/summarizer.py`).
  - **Update interval: only 120 s was scored.** The app also offers 30 s (picked per meeting in Send bot, and the app's default, `1_ingestion/settings.py`); 30 s is unscored. **120 s is recommended.**
  - Prompt: the `band` prompt, the only prompt in the pipeline since Dec 2026 ([RELEASE_PLAN.md, section 6](RELEASE_PLAN.md#6-update-after-week-11-gemini-prompt-tuned-2026-12-03)).
- **Fallback.** The **baseline engine**: TextRank writes the summary and phrase rules write the action items (each item shows “Owner unclear”). It makes no API calls. A team member with write access switches to it by hand (GitHub Actions, “Notes engine”), and the drift monitor can switch to it automatically ([deploy/README.md](deploy/README.md), [MONITORING.md](MONITORING.md)).
- **Scoring judge (not part of the product).** `gemini-3.6-flash` (version 3.6-flash-07-2026, prompt sha `9afa2b753c7e`) decides whether a predicted action item matches a gold one.
- **Version.** Action items generated at commit `1aee9b0` (`eval_band_rerun/`) and scored at `d31c962`; summary scores from the runs at `2f1b6bc` (`eval_band/`); all with no uncommitted changes. The demo build is the `week13-demo` tag.
- **Runs.** Gemini is sent no seed, so the 5 “seeds” (42 to 46) are 5 reruns of the same setup. The seed only sets `pythonhashseed` and the results folder.
- **Who built it.** The LiveMinutes team (Aatmaj Amol Salunke, Ashmit Gupta, Jithin Veeragandham) for the originator, Ashmit Gupta ([docs/course/SPECIFICATION.md](docs/course/SPECIFICATION.md)).

## 2. Intended use

- **Use it for:** live notes in meetings where **every participant has accepted recording** in the chat (the consent gate), with participants **reviewing and approving** the notes before they are saved. Approved notes feed the knowledge base (Ask). The drift monitor can fall back to the baseline engine.
- **Out of scope:**
  - recording anyone without consent;
  - evaluating or monitoring employees (ruled out in the proposal’s governance plan, [docs/course/GOVERNANCE.md](docs/course/GOVERNANCE.md));
  - using the notes as the official record without human review;
  - production use (this is a course prototype);
  - meetings not in English.
- **The notes are not a complete task list.** Gemini misses tasks, especially on AMI (section 7, case 3). The “Add” button and review are the fallback.

## 3. Factors

- **Dataset:** AMI (real role-play meetings, mostly non-native speakers) vs our synthetic meetings (written by an LLM, [docs/course/DATASHEET.md](docs/course/DATASHEET.md)).
- **Storyboard B groups** on synthetic test, by the edge cases each meeting contains (a meeting is in a group if any of its 2 edge-case tags is in it):
  - **Time:** plans changed, self-corrections, interleaved topics, tasks reassigned or dropped, actions removed;
  - **People:** someone absent discussed, tasks given to someone absent, offered tasks taken by another, vague tasks with no owner (this is the decision-rule slice);
  - **Intent:** sarcasm, unagreed decisions, off-topic tangents.
- **Speaker groups on AMI:** gender mix of the meeting, and native vs non-native English. Most of these groups are too small to read (section 6.4).
- **Not covered:** speech recognition errors (the evaluation uses manual transcripts), real browser-call audio, absent owners on AMI (AMI never assigns a task to someone absent).

## 4. Metrics

- **Summary:** ROUGE-1, and BERTScore F1 (raw, not rescaled, pinned `roberta-large`), against AMI’s human abstractive summary (or the synthetic gold summary). Averaged over seeds per meeting, then over meetings.
- **Action items:** precision, recall and F1 against the gold items, with **one gold item per task** (“split gold”) and the **LLM judge** deciding matches. Gemini’s 5 runs are pooled per meeting.
- **Wrong owner rate:** among matched items whose gold names an owner, the share where the predicted owner is someone else or nobody (`6_evaluation/action_items/owner_slice.py`). There is no confidence score, so “among confident items” in the experiment card became **every matched item**.
- **Intervals:** 95% bootstrap over meetings (B = 2000, `default_rng(0)`). The repo calls a group “too small” at 4 meetings or fewer.
- **Judge check:** 14 of 15 hand labels agree (93.3%); 362 of 396 dev pairs agree with the earlier cosine matching (91.4%). Caveats in section 8.
- **Decision rule** (experiment card, F2, field 10, as submitted): “(1) Keep the architectures that beat the baseline on action-item F1. (2) Pick the one with the lowest wrong-owner rate among confident items on the slice. (3) The LLM wins only if it beats both others on the slice. Rows within one standard deviation are tied, and a tie goes to the cheaper, more inspectable row.”

## 5. Evaluation data

- **AMI eval:** the 20 predefined evaluation meetings (5 series), never used for tuning. 31 gold action items per run. All 20 are scored, including 3 with no gold action items (ES2004c, IS1009b, IS1009d).
- **Synthetic test:** 20 meetings, 5 series of 4 (SY0103, SY0110, SY0202, SY0209, SY0304). 112 gold action items per run.
- **Input:** manual transcripts, not speech recognition output. On synthetic meetings, speakers are given to Gemini by **role** (“Marketing Expert: …”), not by name; the live bot uses display names.

## 6. Training data

None: no model was trained or fine-tuned. The prompt was chosen on **development meetings only** (AMI dev and synthetic dev subsets), then scored on test once ([RELEASE_PLAN.md, section 6](RELEASE_PLAN.md#6-update-after-week-11-gemini-prompt-tuned-2026-12-03)).

## 7. Quantitative analyses

### 7.1 Main results (test splits, n = 20 meetings per dataset)

| | AMI eval | Synthetic test |
|---|---|---|
| Summary, Gemini (5 runs): ROUGE-1 / BERTScore | 0.416 / 0.863 | 0.497 / 0.876 |
| Action items, Gemini (5 runs pooled): precision / recall / F1 [95% CI] | 0.34 / 0.21 / 0.26 [0.09, 0.40] | 0.93 / 0.81 / 0.86 [0.82, 0.91] |
| Action items, rules (baseline) | 0.07 / 0.19 / 0.10 [0.03, 0.16] | 0.62 / 0.80 / 0.70 [0.63, 0.76] |
| Action items, zero-shot (`bart-large-mnli`) | 0.09 / 0.23 / 0.12 [0.06, 0.17] | 0.53 / 0.43 / 0.48 [0.42, 0.53] |
| Wrong owner on the People slice, Gemini | n/a | 2.3% [0.0, 5.7] (7 of 304) |

Sources: [README.md, “The numbers on the slides”](README.md); `deploy/gate/gate.py --engine llm --no-record`; `6_evaluation/action_items/results/results_log.jsonl`; `owner_slice.py --report`.

**The decision rule picks Gemini.** (1) Gemini beats the rules on F1 on AMI (0.26 vs 0.10) and synthetic (0.86 vs 0.70); zero-shot beats the rules on AMI (0.12) but not synthetic (0.48), so it is dropped. (2) Gemini has the lowest wrong-owner rate on the slice, 2.3% (7 of 304). (3) The rules (11.5%, 7 of 61) and zero-shot (9.1%, 3 of 33) are more than 1 SD (1.5 points) above Gemini. **But** Gemini’s interval [0.0, 5.7] overlaps zero-shot’s [0.0, 17.9].

### 7.2 Action items by group, Gemini

| Group | Meetings | Gold tasks (per run / pooled) | Precision [95% CI] | Recall [95% CI] | F1 [95% CI] | F1 per run (mean ± SD) | Wrong owner [95% CI] (wrong / named) | Read as |
|---|---|---|---|---|---|---|---|---|
| AMI eval (all) | 20 | 31 / 155 | 0.34 [0.13, 0.49] | 0.21 [0.07, 0.36] | 0.26 [0.09, 0.40] | 0.26 ± 0.07 | 40.7% [0.0, 61.5] (11 / 27) | F1 OK to report, wide interval. **Owner rate too small to conclude:** only 5 meetings have a matched item with a named owner; all 11 wrong owners come from 2 meetings |
| Synthetic test (all) | 20 | 112 / 560 | 0.93 [0.88, 0.97] | 0.81 [0.74, 0.88] | 0.86 [0.82, 0.91] | 0.86 ± 0.00 | 1.6% [0.0, 4.0] (7 / 438) | OK. All 7 wrong owners come from 3 meetings |
| Time | 13 | 70 / 350 | 0.90 [0.85, 0.95] | 0.76 [0.68, 0.83] | 0.82 [0.77, 0.87] | 0.82 ± 0.01 | 1.1% [0.0, 2.9] (3 / 265) | OK (lowest recall of the three) |
| People (decision-rule slice) | 14 | 80 / 400 | 0.94 [0.90, 0.98] | 0.80 [0.71, 0.88] | 0.86 [0.79, 0.92] | 0.86 ± 0.01 | 2.3% [0.0, 5.7] (7 / 304) | OK |
| Intent | 7 | 39 / 195 | 0.91 [0.83, 0.98] | 0.89 [0.79, 0.98] | 0.90 [0.83, 0.97] | 0.90 ± 0.01 | 2.3% [0.0, 8.0] (4 / 174) | **Borderline small:** 7 meetings from only 3 series |

**Only the gold tasks inside the tagged (hard) lines**, recall only:

| Group | Meetings with gold in the tagged lines | Gold tasks (per run / pooled) | Recall [95% CI] | Read as |
|---|---|---|---|---|
| People | 14 | 30 / 150 | 0.69 [0.57, 0.83] (104 / 150) | OK. Lower than on whole meetings (0.80): tasks in the hard lines are found less often |
| Time | 5 | 7 / 35 | 0.86 [0.63, 1.00] (30 / 35) | **Too small** |
| Intent | 0 | 0 | — | **Can’t be scored:** Intent lines hold no gold tasks by design |

There is no precision on the tagged lines: Gemini’s offline items have no `source_line_ids` (the meeting page adds them live), so its predictions can’t be placed on lines.

**Baselines on the same groups** (whole meetings, one run each):

| Group | Rules: F1 [95% CI]; wrong owner (n) | Zero-shot: F1 [95% CI]; wrong owner (n) |
|---|---|---|
| AMI eval | 0.10 [0.03, 0.16]; 25.0% (1/4), **too small** | 0.12 [0.06, 0.17]; 80.0% (4/5), **too small** |
| Synthetic test | 0.70 [0.63, 0.76]; 14.0% [7.1, 20.6] (12/86) | 0.48 [0.42, 0.53]; 6.2% [0.0, 12.7] (3/48) |
| Time | 0.69 [0.60, 0.77]; 15.8% (9/57) | 0.48 [0.39, 0.55]; 3.3% (1/30) |
| People | 0.70 [0.61, 0.77]; 11.5% [5.0, 17.9] (7/61) | 0.47 [0.39, 0.55]; 9.1% [0.0, 17.9] (3/33) |
| Intent | 0.63 [0.55, 0.72]; 17.9% (5/28) | 0.48 [0.41, 0.54]; 10.5% (2/19), small |

**Caveat for every synthetic group:** the 20 test meetings are 5 series of 4, with the same people and product within a series, and the groups overlap (every meeting has 2 tags). The bootstrap treats meetings as independent, so the intervals are optimistic; the effective sample is closer to 5 series than to 20 meetings.

### 7.3 Summary by group, Gemini (ROUGE-1 / BERTScore, mean of 5 runs)

From `2_summarization/tuning/all_models_table.py` (reads the logged test runs; row “Gemini, band prompt (new)”, live 120 s). This script gives means only, so these rows have **no intervals**.

| Group | Meetings | ROUGE-1 / BERTScore | Read as |
|---|---|---|---|
| AMI eval (all) | 20 | 0.416 / 0.863 | OK |
| Synthetic test (all) | 20 | 0.497 / 0.876 | OK |
| Synthetic, Time | 13 | 0.497 / 0.874 | OK |
| Synthetic, People | 14 | 0.502 / 0.877 | OK |
| Synthetic, Intent | 7 | 0.497 / 0.875 | Borderline small |
| AMI, all-male meetings | 8 | 0.415 / 0.861 | Small |
| AMI, all-female meetings | 4 | 0.425 / 0.867 | **Too small** (one series) |
| AMI, mixed meetings | 8 | 0.412 / 0.864 | Small |

### 7.4 Speaker groups (native vs non-native)

Logged in every AMI run record (`breakdowns.speakers`), but **too small to read**: for example, “all native” is 4 meetings, flagged `too_small` (`6_evaluation/action_items/results/runs/20261208T005745Z_llm_seed42_ami_eval.json`).

### 7.5 Cost and time

- **Generation** (summary and items in one call), 5 runs: AMI 1,670 calls, $1.89; synthetic 470 calls, $0.61; **$2.50 total, about $0.50 per run**.
- **Judge** to score Gemini: AMI $0.021 (57 calls) + synthetic $0.145 (313 calls) = **$0.166**. Rules: $0.099. Zero-shot: $0.045. The judge agreement check: $0.158. All work after Week 11, dev runs included: **$6.19**.
- **Time:** 83.4 s per AMI meeting and 23.4 s per synthetic meeting, in paced live mode (at least 5 s between calls).
- Prices: `gemini-3.5-flash-lite` $0.30 / $2.50 and `gemini-3.6-flash` $0.75 / $3.75 per 1M tokens in / out, Standard tier, Google’s pricing page on 2026-12-07 ([docs/ACTION_ITEMS.md](docs/ACTION_ITEMS.md)).

### 7.6 Failure cases

Three for the action items, then three for the summary.

**Action items**

1. **SY0110a (synthetic test, People and Time): the absent Marta’s task given to Priya.** Priya, the project manager, says: “I’ll ask her to talk to cafe owners at the fair, see if they’d join a deposit system…”, then “I’ll do it, I’m writing up the minutes anyway, so I’ll send them to her with the task.” Gold: the cafe-owner task belongs to **Marta** (absent), and sending her the minutes and task belongs to Priya. Gemini (run 44) wrote “Ask Marta to talk to cafe owners…” with owner **Priya**. Across 5 runs the Marta task was right once, wrong once, and missed 3 times; Priya’s relay task was missed in all 5. **Cause:** a task for an absent person said as the speaker’s own first-person action. The rules and zero-shot made the same mistake. **Implication:** tasks for absent people are where owner errors and misses concentrate, and the “assigned in their absence, pending” marking from the proposal is not built.
2. **SY0304a (synthetic test, People and Intent): Priya and Tom swapped.** Priya (marketing) offers a survey; Tom (UI) says he’ll sketch screen layouts. In runs 42 and 46 Gemini gave the survey to Tom and the sketches to Priya; runs 44 and 45 were right, and run 43 used role names (counted right). This one meeting is **4 of Gemini’s 7 wrong owners** on synthetic test. **Cause:** Gemini saw only role labels on the task lines; names were tied to roles once, about 4.5 minutes earlier. **Implication:** the synthetic wrong-owner rate partly measures role-to-name mapping. It may overstate errors for live meetings with named speakers and understate them for rooms or phone lines with generic labels.
3. **TS3007d (AMI eval): “I’m going to finish my end report” missed.** The project manager says it in the last 14 seconds of a 46-minute meeting, over another speaker’s question. Runs 42 to 45 listed **no action items at all**; run 46 listed 3, none a match. Missed in 5 of 5 runs; the rules baseline found it. **Cause:** Gemini seems to read it as ongoing work or wrap-up talk, and it is conservative on AMI (19.2 items per run against 81 to 91 for the baselines; in 60 of its 122 AMI misses it listed no items for that meeting at all). **Implication:** the notes are not a complete task list.

Details, with the transcript lines: [docs/ACTION_ITEMS.md](docs/ACTION_ITEMS.md) and [6_evaluation/action_items/ami_missed_examples.md](6_evaluation/action_items/ami_missed_examples.md).

**Summary** (synthetic test, live 120 s; ROUGE-1 is the mean of the 5 runs, with their range; the summaries are in `2_summarization/tuning/results/eval_band/seed<N>/runs/`)

4. **SY0209d, absent owner and reassigned task (People and Time; ROUGE-1 0.452, 0.401 to 0.479).** Gold: the toy safety check was first given to Priya, then reassigned to Ben, who was absent. In runs 42 and 45 the summary reassigns the toy safety check to Ben without saying he was absent and drops the first assignment. Run 43 notes his absence but still drops the first assignment, run 46 leaves the check out, and only run 44 has both. **Implication:** the summary can't be trusted to say a task went to someone who wasn't there (as in action item case 1).
5. **SY0110b, plan change with interleaved topics (Time; ROUGE-1 0.413, 0.336 to 0.482, the lowest synthetic score).** Every run gives the final plan (polypropylene, counter returns, a week in Café Lindner's dishwasher), but drops the rejected options and their reasons: no run gives the prices of stainless steel (3.80 euros) or silicone (2.60 euros), and only run 46 says why silicone was dropped (hard to clean, the rim doesn't hold a lid). **Implication:** the summary keeps what was decided but not why the alternatives lost.
6. **SY0209a, task offered by one person and claimed by another (People; ROUGE-1 0.553, 0.517 to 0.595).** Gold: Priya and Ben both offer to look into drop tests, and Ben gets it. Run 42 writes “the project manager assigned team members to investigate market costs, drop test standards, user preferences, and functional usability”; runs 43 and 45 also list the tasks with no owner, while runs 44 and 46 name Ben. The reference abstract names no owners either (“The project manager then assigned the preparation tasks”), so **the owner is lost despite a high ROUGE**. **Implication:** ROUGE can't see owners; the action items carry them.

### 7.7 Against the specification’s targets (Section 4)

From [docs/course/SPECIFICATION.md](docs/course/SPECIFICATION.md), Section 4. The specification scores on AMI’s evaluation meetings; synthetic results are shown apart.

| Metric | Target | Result | Met? |
|---|---|---|---|
| Action item F1 | at least 0.70 | AMI eval: 0.26 [0.09, 0.40] (n = 20 meetings). Synthetic test: 0.86 [0.82, 0.91] (n = 20) | **No** on AMI. Yes on synthetic, which the target does not cover |
| Decision F1 | at least 0.70 | Not measured: decisions were dropped from F1 in Week 7 (experiment card, F1, field 1) | **Not measured** |
| LLM judge agreement | at least 80% vs team hand labels | 93.3% (14 of 15 hand labels); 91.4% (362 of 396 dev pairs, vs the cosine matching, not people) | Yes on the numbers, but the hand labels are 15 items from **one** labeller, not team labels |
| Word error rate | 19% or lower | Not measured: the evaluation uses manual transcripts; live meetings use Groq Whisper, unscored | **Not measured** |
| Summary quality | at or above BERTScore 64.98 and ROUGE-1 39.76 | AMI eval: ROUGE-1 41.6, BERTScore 86.3 (n = 20) | ROUGE-1 above. BERTScore above on the number, but ours is raw (not rescaled) `roberta-large`, so the two are **not directly comparable** |
| Native vs non-native gap in action-item F1 | 5 points or less | Groups too small (e.g. “all native” is 4 meetings, flagged `too_small`) | **Not measurable** |

## 8. Ethical considerations

- **Still true from the Week 9 card:** no private or live meeting data is used in evaluation; the bot records nothing until every participant agrees (the consent gate, `1_ingestion/bridge.py`).
- **No longer true:** “the summary is extractive … can’t invent facts.” That held for TextRank. Gemini writes new text, so it can state things nobody said.
- **People most exposed:** someone named as a task owner in a meeting they did not attend. They can’t correct the item before it is approved, and the “assigned in their absence, pending” marking is not built (case 1).
- **Overtrust:** the notes look polished and approval takes one click, so wrong items can be approved without a check.
- **Fairness:** the groups needed to check native vs non-native speakers are too small (section 7.4).
- **Data:** the synthetic meetings were written by `claude-opus-5-5` on 2026-10-31. Reviewed by one person, Aatmaj Amol Salunke, the meeting, summary abstract, action items and edge case tags (what the scores use) were all checked properly, and nothing was changed, so scores use `data/raw/`; transcripts, the other summary sections and Q&A facts were not reviewed, and with one reviewer there is no agreement score ([REVIEW_NOTES.md](5_data/synthetic/review/REVIEW_NOTES.md)).

## 9. Caveats and recommendations

- **Manual transcripts only** in the evaluation; live meetings use Groq Whisper, so speech errors are not measured.
- **Role-to-name mapping** (case 2): owners depend on a mapping the model has to remember when speaker labels are generic.
- **Tasks for absent people** (case 1) are the weakest spot.
- **Gemini under-lists AMI tasks** (case 3); recall on AMI is 0.21.
- **No confidence score and no “owner unclear” threshold:** the owner is empty when unclear.
- **Nondeterministic:** Gemini takes no seed; F1 varies by run (SD 0.07 on AMI).
- **Small, clustered test sets:** 20 meetings per dataset, in 5 series each; the intervals are optimistic.
- **Differences from the experiment card:** 5 reruns instead of 3 seeds; LLM judge added after Week 11 with the professor’s permission; no Whisper + pyannote run; no calibration; the slice is on synthetic data rather than AMI. Full list: [docs/ACTION_ITEMS.md](docs/ACTION_ITEMS.md).
- **Recommendation:** keep human review on every item, and treat the notes as a draft, not a record.

---

## 10. Knowledge base (Ask)

Ask answers a typed question from the approved minutes of earlier meetings. Full reference: [docs/QA.md](docs/QA.md). Every number below comes from a file in `6_evaluation/qa/results/`; intervals are 95% Wilson intervals over questions, computed from the counts in those files.

### 10.1 Model details

- **What it is.** Search, then an LLM answer. Nothing was trained except a small logistic regression for the confidence score.
  - **Index:** approved transcripts are cut into ~60 s chunks (at most 220 words) and stored in Postgres + pgvector (`4_qa/knowledge/`). A meeting is removed if its approval is withdrawn.
  - **Search (deployed):** the two-stage retriever (`4_qa/retrieval/two_stage/`). It reads dates, people and "last time" from the question (no LLM), then runs BM25 (Lucene IDF) plus vector search with `BAAI/bge-small-en-v1.5` (revision `5c38ec7c`), merged by reciprocal rank fusion (k = 60). Settings: `4_qa/qa_settings.py`.
  - **Answer:** an LLM writes 1 to 3 sentences from the top 5 moments only, citing them, or says the approved minutes don't say (`4_qa/answer/llm_answer.py`). In the app it uses the live notes' model (`gemini-3.5-flash-lite`); without a key, or on an error, the best line is quoted instead.
  - **Confidence score:** a logistic regression on search features (word overlap, BM25 score, agreement between keyword and meaning search), fitted on dev and checked on 741 test questions: AUROC 0.72, calibration error (ECE) 0.04 (`4_qa/answer/confidence.py`, [docs/QA.md 4.7](docs/QA.md#47-confidence-score-and-citations)).
- **Baseline:** BM25 alone over the same chunks, first logged 19 Nov 2026 at `234cc44`.
- **Not built:** the LightGBM reranker and the Neo4j graph from the Week 7 card.
- **Who built it:** Ashmit Gupta; the off-topic defense (section 10.6) by Aatmaj Amol Salunke.

### 10.2 Intended use

- **Use it for:** finding what earlier approved meetings said, with the source line shown so the user can check it.
- **Out of scope:** treating an answer as the record without opening the cited line; questions about meetings that were never approved; any use where the asker must not see other teams' meetings (section 10.6); general questions not about meetings.

### 10.3 Metrics and decision rule

- **Hit rate@5:** the right moment is among the 5 the LLM reads. Chosen because in Storyboard B the evidence never reaches the top results, so a wrong answer still looks sourced. hit@1, hit@10 and MRR are logged too.
- **Answer accuracy:** 1 or 0, judged by `gpt-oss-120b` (Groq) against the dataset's known answer; "don't know" counts as 0.
- **Decision rule** (experiment card, F3, as submitted): "(1) Keep rows with hit rate@k of at least 75%. (2) Pick the highest answer correctness on the slice. (3) Vector or graph wins only if it beats BM25 and the reranker on the slice. (4) Rows within one seed standard deviation are tied, and a tie goes to the cheaper, more inspectable row."
- **How it was applied:** as written, it picks no row, because no retriever reaches 75% on AMI. After seeing results we changed it (disclosed in the final report, Section 7): keep retrievers at 75% or more on synthetic team questions, then pick the best AMI hit rate, ties going to the one with date and people filters. That picks two-stage.

### 10.4 Evaluation data

- **Questions** (`5_data/qa/`): AMI dev/eval 347/332, built from AMI's links between summary sentences and transcript lines; synthetic dev/test 413/409, from the synthetic meetings' gold facts, tagged with the Storyboard B groups. Generated, not reviewed by a person.
- **Splits:** the same whole-series splits as sections 5 and 6. Settings were tuned on dev; test was run once, plus once more after the people-filter fix found on dev (both runs kept).
- **Scope:** each question is asked over the team's own meetings up to that day ("team"), and over every meeting of the split ("all teams", the card's cross-team slice).
- **Input:** manual transcripts, not speech recognition output.

### 10.5 Results

Search, test splits, hit@5 [95% CI] (`results/kb_benchmark/test_20261206T013149Z.json`, all questions):

| Retriever | AMI team (332) | AMI all teams (332) | Synthetic team (409) | Synthetic all (409) | Search time |
|---|---|---|---|---|---|
| BM25 (baseline) | 0.690 [0.64, 0.74] | 0.319 | 0.905 [0.87, 0.93] | 0.785 | 0.4 ms |
| Hybrid | 0.726 [0.68, 0.77] | 0.349 | 0.944 | 0.751 | ~13 ms |
| **Two-stage (deployed)** | **0.726 [0.68, 0.77]** | **0.349 [0.30, 0.40]** | **0.936 [0.91, 0.96]** | **0.746 [0.70, 0.79]** | ~13 ms |
| Two-stage, keywords only | 0.690 | 0.319 | 0.897 | 0.770 | 0.4 ms |

By group, synthetic test, two-stage, team, right moment in the top 3: Time 0.93 [0.82, 0.98] (n = 46), People 0.85 [0.73, 0.92] (53), Intent 0.98 [0.88, 1.00] (45), "last time" questions 0.66 [0.52, 0.78] (47), absences 0.70 [0.40, 0.89] (10, too small). AMI decisions are the weakest AMI section: 0.46 [0.36, 0.57] (78).

Answers, **dev sample only** (38 answered questions per dataset; `qwen3.8-27b` on Groq; `results/answer_eval/summary_dev_audited.json`):

| | Right moment in top 5 | Answer correct | Answered but wrong | Said "not in the minutes" |
|---|---|---|---|---|
| Synthetic | 35/38 | **0.89 [0.76, 0.96]** (34/38) | 1/38 | 3/38 |
| AMI | 25/38 | **0.39 [0.26, 0.55]** (15/38) | 11/38 | 12/38 |

Quoting the best line instead of an LLM answer is correct for 17 of 76 (0.22 [0.14, 0.33]). Answer accuracy on the full test sets was **not measured**: Groq's limit of 200,000 tokens a day stopped the test runs after a few questions. The "correct" column is from a second, LLM-assisted audit of every answer, not a human check; it agreed with the judge on 72 of 76.

### 10.6 Failure cases

1. **Plan changed (Time).** "What finish will the birch veneer front panel have?" The final decision ranked 9th, so the answer gave the earlier proposal. In the chunk-size test (AMI eval, [docs/QA.md 4.5](docs/QA.md#45-chunk-size-ablation-are-2--or-4-minute-chunks-better)), also returning each match's neighbouring chunks raised hit@5 from 0.79 to 0.84, at 3 times the reading; it is not deployed.
2. **Absent person (People).** "Who is emailing Tom the decisions and his tasks?" Tom never speaks, so only other people's words point to the moment, which ranked 6th. The answer said the minutes don't say, which can hide a real task for an absent colleague.
3. **Confident wrong answer (AMI).** "When will we evaluate the product?" The right moment ranked 1st, but the LLM picked a nearby schedule remark. A high confidence score can sit on a wrong answer, because it scores the sources, not the answer.

### 10.7 Ethical considerations

- **Cross-team disclosure (THREAT_MODEL.md #7).** Ask searches every approved meeting, and anyone with a meeting code can ask, so a guest can read another team's lines. There is no access control yet; limiting answers to the asker's meetings needs a real sign-in. This also breaks the specification's AC5.
- **Off-topic questions (#13), tested defense.** With the release prompt, 0 of 20 off-topic questions were answered from the model's own knowledge, against 1 of 20 with a plain prompt; such answers show no citations.
- **Errors become sources.** An approved mistake in the minutes is served back later as a cited fact.
- **Absent people** are the most exposed again: a question about them is the most likely to miss (failure case 2).
- **Overtrust:** every answer is labelled "Written by AI from the sources below" and shows the quoted line, one click from the transcript.

### 10.8 Caveats and recommendations

- AMI questions are summary sentences, not real questions, and never name dates or people, so the filters are tested only on synthetic data.
- The answer model in the evaluation (`qwen3.8-27b`) is not the app's (`gemini-3.5-flash-lite`); the app's answers were not scored.
- One answer run (the card planned three seeds); the question sets were generated and not checked by a person; questions cluster in 5 series per dataset, so the intervals are optimistic.
- **Recommendation:** read the cited line before acting on an answer, and keep Ask to trusted users until it is limited to each person's own meetings.
