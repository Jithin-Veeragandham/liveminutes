# Action items (Feature 2): two baselines and their evaluation

From a meeting transcript, find each action item: the **task**, its **owner** and its **due date**, plus the line(s) it came from. Output is the UI contract's action-item format ([UI_CONTRACT.md](UI_CONTRACT.md) on the `ui-shared-view-and-editing` branch): `text`, `owner`, `due`, `source_line_ids` (plus `id`, `status`, `version`). So the baselines can plug into the meeting page, and any system, including the LLM, is scored by the same code.

Code: [`3_action_items/`](../3_action_items/) (baselines) and [`6_evaluation/action_items/`](../6_evaluation/action_items/) (data, matching, metrics, breakdowns, results). Settings: [`3_action_items/settings.py`](../3_action_items/settings.py). Errors read by hand: [`6_evaluation/action_items/ERRORS.md`](../6_evaluation/action_items/ERRORS.md).

## Results

**Final numbers** (AMI eval = 20 meetings, synthetic test = 20 meetings; nothing was tuned on them). 95% bootstrap intervals over meetings. Logged at commit `e293eea` with no uncommitted changes, on an Apple M5 (MPS), Python 3.12.14, torch 2.14.1, transformers 5.20.2.

| System | Data | Meetings | Gold | Predicted | Matched | Precision | Recall | F1 | Owner acc. (n) | Due acc. (n) |
|---|---|---|---|---|---|---|---|---|---|---|
| rules | ami eval | 20 | 30 | 91 | 5 | 0.05 [0.01, 0.09] | 0.17 [0.04, 0.33] | **0.08 [0.02, 0.14]** | 0.40 [0.00, 1.00] (5) | n/a (0) |
| zeroshot | ami eval | 20 | 30 | 81 | 5 | 0.06 [0.02, 0.10] | 0.17 [0.05, 0.31] | **0.09 [0.03, 0.15]** | 0.40 [0.00, 1.00] (5) | n/a (0) |
| rules | synthetic test | 20 | 112 | 146 | 85 | 0.58 [0.53, 0.64] | 0.76 [0.71, 0.81] | **0.66 [0.61, 0.71]** | 0.88 [0.82, 0.94] (85) | 0.80 [0.50, 1.00] (10) |
| zeroshot | synthetic test | 20 | 112 | 90 | 40 | 0.44 [0.35, 0.53] | 0.36 [0.27, 0.44] | **0.40 [0.31, 0.47]** | 0.95 [0.88, 1.00] (40) | 0.83 [0.00, 1.00] (6) |

- **Synthetic: the rules are clearly better** (F1 0.66 vs 0.40, intervals apart). The zero-shot classifier finds only about a third of the tasks at the threshold dev chose. When it does, its owners are right more often (0.95 vs 0.88), because the lines it keeps are the explicit ones.
- **AMI: both are near zero and can't be told apart** (F1 0.08 and 0.09, intervals overlapping). AMI's actions are summary sentences about whole discussions ("The Industrial Designer will prepare the working design"), said indirectly in the meeting, and 3 of the 20 eval meetings have none. Only 5 of 30 gold items are matched by either system, so owner accuracy (n = 5) can't be read. The LLM (Gemini) gets 0.16 here against 0.87 on synthetic. Why, with examples: [section 7](#7-why-ami-scores-are-low).
- AMI dev was higher than AMI eval for both (F1 0.21 and 0.23 on dev), so the eval drop isn't from overfitting one baseline. The gold differs a lot between the two sets of meetings.
- **Due dates**: neither dataset labels them. On the few matched items whose gold text names a time (10 and 6 on synthetic), most due dates agree; too few to read.
- **Dev numbers** for comparison: rules AMI 0.21 / synthetic 0.66, zero-shot AMI 0.23 / synthetic 0.42 (`report.py --split dev`).

### Breakdowns

Groups were fixed before any eval or test run. **Every group here has 8 or fewer meetings (or 4 or fewer edge-case instances), so none can be read with confidence**; groups with n ≤ 4 are marked "too small". On AMI, a team's 4 meetings share one speaker group, so "all native" is one team.

**ami breakdowns** (F1 and owner accuracy, 95% bootstrap intervals over meetings or instances)

| speakers | n | Gold | rules F1 | rules owner | zeroshot F1 | zeroshot owner |
|---|---|---|---|---|---|---|
| all native (too small) | 4 | 6 | 0.00 [0.00, 0.00] | n/a | 0.16 [0.00, 0.26] | 0.50 [0.00, 1.00] |
| all non-native | 8 | 13 | 0.14 [0.04, 0.25] | 0.50 [0.00, 1.00] | 0.10 [0.03, 0.19] | 0.33 [0.00, 1.00] |
| mixed | 8 | 11 | 0.05 [0.00, 0.13] | 0.00 [0.00, 0.00] | 0.00 [0.00, 0.00] | n/a |

| gender | n | Gold | rules F1 | rules owner | zeroshot F1 | zeroshot owner |
|---|---|---|---|---|---|---|
| all female (too small) | 4 | 7 | 0.00 [0.00, 0.00] | n/a | 0.00 [0.00, 0.00] | n/a |
| all male | 8 | 13 | 0.14 [0.04, 0.25] | 0.50 [0.00, 1.00] | 0.10 [0.03, 0.19] | 0.33 [0.00, 1.00] |
| mixed | 8 | 10 | 0.04 [0.00, 0.12] | 0.00 [0.00, 0.00] | 0.10 [0.00, 0.19] | 0.50 [0.00, 1.00] |

| type | n | Gold | rules F1 | rules owner | zeroshot F1 | zeroshot owner |
|---|---|---|---|---|---|---|
| a (kickoff) | 5 | 10 | 0.16 [0.00, 0.33] | 0.50 [0.00, 1.00] | 0.06 [0.00, 0.14] | 0.00 [0.00, 0.00] |
| b+c (middle) | 10 | 15 | 0.00 [0.00, 0.00] | n/a | 0.09 [0.00, 0.18] | 0.00 [0.00, 0.00] |
| d (final) | 5 | 5 | 0.19 [0.08, 0.26] | 0.33 [0.00, 1.00] | 0.12 [0.00, 0.24] | 1.00 [1.00, 1.00] |


**synthetic breakdowns** (F1 and owner accuracy, 95% bootstrap intervals over meetings or instances)

| feature | n | Gold | rules F1 | rules owner | zeroshot F1 | zeroshot owner |
|---|---|---|---|---|---|---|
| F1 | 8 | 43 | 0.68 [0.64, 0.72] | 0.84 [0.73, 0.94] | 0.40 [0.27, 0.51] | 0.94 [0.79, 1.00] |
| F2 | 8 | 46 | 0.71 [0.63, 0.79] | 0.87 [0.78, 0.95] | 0.36 [0.28, 0.45] | 1.00 [1.00, 1.00] |
| F3 (too small) | 4 | 23 | 0.53 [0.50, 0.57] | 1.00 [1.00, 1.00] | 0.45 [0.15, 0.58] | 0.91 [0.67, 1.00] |

| edge case | n | Gold | rules F1 | rules owner | zeroshot F1 | zeroshot owner |
|---|---|---|---|---|---|---|
| F1_ABSENT_DISCUSSED (too small) | 3 | 7 | 0.43 [0.00, 0.57] | 0.67 [0.00, 1.00] | 0.60 [0.00, 1.00] | 0.67 [0.50, 1.00] |
| F1_INTERLEAVED_TOPICS (too small) | 3 | 2 | 0.00 [0.00, 0.00] | 1.00 [1.00, 1.00] | 0.00 [0.00, 0.00] | 1.00 [1.00, 1.00] |
| F1_OFF_TOPIC_TANGENT (too small) | 2 | 0 | no gold; 1 predicted | n/a | no gold; 0 predicted | n/a |
| F1_PLAN_CHANGE (too small) | 2 | 1 | 0.67 [0.00, 0.67] | 1.00 [1.00, 1.00] | 0.67 [0.00, 0.67] | 1.00 [1.00, 1.00] |
| F1_SARCASM_AS_FACT (too small) | 3 | 0 | no gold; 0 predicted | n/a | no gold; 1 predicted | n/a |
| F1_SELF_CORRECTION (too small) | 3 | 0 | no gold; 0 predicted | n/a | no gold; 0 predicted | n/a |
| F2_OFFERED_TAKEN_BY_OTHER (too small) | 4 | 4 | 0.73 [0.67, 0.89] | 0.50 [0.00, 1.00] | 0.00 [0.00, 0.00] | n/a |
| F2_REASSIGNED_OR_DROPPED (too small) | 4 | 5 | 0.46 [0.15, 0.80] | 0.33 [0.00, 1.00] | 0.25 [0.00, 0.55] | 1.00 [1.00, 1.00] |
| F2_TASK_TO_ABSENT (too small) | 4 | 9 | 0.58 [0.51, 0.67] | 0.71 [0.40, 1.00] | 0.31 [0.00, 0.50] | 1.00 [1.00, 1.00] |
| F2_VAGUE_NO_OWNER (too small) | 4 | 4 | 1.00 [1.00, 1.00] | 1.00 [1.00, 1.00] | 0.00 [0.00, 0.00] | n/a |
| F3_ACTION_REMOVED (too small) | 2 | 0 | no gold; 2 predicted | n/a | no gold; 0 predicted | n/a |
| F3_TASK_TO_ABSENT (too small) | 3 | 6 | 0.57 [0.40, 1.00] | 1.00 [1.00, 1.00] | 0.55 [0.00, 1.00] | 1.00 [1.00, 1.00] |
| F3_UNAGREED_DECISION (too small) | 3 | 0 | no gold; 0 predicted | n/a | no gold; 1 predicted | n/a |

For edge cases with no gold items in their lines (an off-topic tangent, sarcasm, a self-correction, a removed action, an unagreed decision), what counts is how many items were predicted there; each is a false alarm. The rules predicted the **2 removed actions** (`F3_ACTION_REMOVED`) as tasks: their drop rule needs the task's words repeated.

### Time (Apple M5, MPS)

| Run | First time | From cache |
|---|---|---|
| Smoke test, both baselines (2 AMI dev + 1 synthetic dev meetings) | 20 s (plus the one-time model download, about 1.7 GB) | 9 s |
| Rules, 20 meetings | about 1 s | the same |
| Zero-shot, AMI eval (6,742 lines scored, 33 lines/s incl. loading) | 205 s | under 1 s |
| Zero-shot, synthetic test (1,818 lines) | 49 s | under 1 s |
| All final runs (`--split final`) | 4.5 min | 12 s |
| Zero-shot dev tuning (16 settings, about 159,000 line scores) | 85 min | 51 s |

On CPU the zero-shot scoring is about twice as slow (26 vs 54 lines per second measured on this machine).


## 1. Data and ground truth

| | AMI | Synthetic |
|---|---|---|
| Source | `5_data/ami` (read only): transcripts as `ami.py` builds them, one line per dialogue act | `5_data/synthetic`, read from git at commit `d0cbb4b` (read only, never checked out or changed). Main has the same files since `562983e`, so a clone of main has the commit. |
| Gold | the **actions** section of each human summary (`abstractive/<meeting>.abssumm.xml`); `*NA*` (or `NA.`) = none | `action_items` with status `active` or `reassigned`. A **dropped** task is not an action item at the end of the meeting, so it is left out (predicting it is an error). |
| Owner | AMI actions name roles: "The Industrial Designer will ..." (also "interface specialist", "industrial specialist", "marketing manager", "the ID", "the ME"). The roles in the subject become the owners, mapped to the meeting's speakers (AMI speakers are their roles). Also: "X instructed Y to ..." → Y; "... and the Industrial Designer will ..." adds ID; "He will also ..." → the owner of the sentence before. No role ("The team", "All participants"): unassigned. | the final owner's label; `null` / `owner_unclear` → unassigned |
| Due | not labelled. Taken from the gold sentence with the same date parser (`common/due.py`): "at the next meeting" → `next_meeting`. | not labelled; taken from the description the same way ("for the next meeting", "tonight", "Thursday") |
| Lines each item came from | the extractive summary links (`extractive/<meeting>.summlink.xml`, read from the downloaded zip, whose SHA-256 is checked against MANIFEST.json) | `evidence_segments` + `history` segments |
| Splits | dev 20 meetings (tuning), **eval 20 meetings (reported)** | its own split: dev 20 (tuning), **test 20 (reported)**; train is not used |
| Gold items | dev 41, eval 30 | dev 117, test 112 |

Line ids follow the UI contract: `"t" + start in ms` (+1 ms if two lines start in the same millisecond). AMI line starts count from the start of the recording; synthetic ones from the start of the meeting.

**Not checked by a person:** the synthetic data has no human-reviewed release yet (`data/reviewed/` is empty), so its gold is the generator's own labels.

## 2. The baselines

### Rules ([`baselines/rules.py`](../3_action_items/baselines/rules.py), no model)

1. **Clean** the line: lower case, no "um"/"uh", "gonna" → "going to", "I I'll" → "I'll".
2. **Trigger** + **task verb**. A trigger is a commitment or a request phrase; it counts only if a verb of work follows it (after at most 3 small words like "just", "also"):
   - first person ("I'll", "I will", "I can", "I'm going to", "let me", "should I") → owner: the speaker;
   - request ("can you", "could you", "you'll", "you need to", "please", "Priya, ...") → owner: who is asked;
   - third person ("Marcus will", "ask Priya to") → that person;
   - group ("let's", "we need to", "we should", "someone should", "everyone's going to") → unassigned. Only with verbs of work done after the meeting (send, check, research, contact, ...): "we have to make the buttons bigger" is talk about the product.
   - Not "you can / you could / you have to": in meetings that is mostly the generic "you" of a design idea ("you can make them red").
   - Verbs also done in the meeting itself (present, show, discuss, look at) count only with a later time ("next time", "tomorrow"), or when someone is named for them ("Rafael, you'll look at the working design").
   - Explicit non-tasks: "I'll be honest", "can you hear me", "let's move on", "you'll get an email", "do you want to go first", ...
3. **Owner**: the person named in a request; else whoever answers "Sure" / "I can do that" in the next 3 lines; else the next person to speak. "I'll take that" after an offer, a request or "we need to" moves the task to whoever said it. "Put that on Tom", "ask Priya to", "add it to his list" (the person named just before, or the one absent participant) name the owner.
4. **Due**: the first due phrase in the line or the answer (`common/due.py`): today, tonight, end of day, tomorrow, this week, next week, the next meeting, weekdays, real dates ("November 21", "21st of November", "11/21", ISO), "by 3 pm", "by noon". With the meeting date, it becomes `YYYY-MM-DD`; without one (AMI, synthetic), `due` stays empty and the phrase is in `due_text`.
5. **Merge** near duplicates: the owner answering a request in the next line ("Tom, you'll do the interface?" / "Yeah, I'll write out the commands"), or two items anywhere whose content words overlap by Jaccard ≥ 0.4.
6. **Drop**: "forget that", "no need to ...", "scratch that" about an earlier task removes it.

Item text: from the task verb to the end of its sentence, as said.

### Zero-shot classifier ([`baselines/zeroshot.py`](../3_action_items/baselines/zeroshot.py))

`facebook/bart-large-mnli` at revision `d7645e12…`, through the transformers zero-shot pipeline. For each line of 3+ words and 2+ content words (with the line before it as context, if chosen), the pipeline gives the probability that the text entails a hypothesis such as "In this text, someone commits to doing a task or is asked to do one." (`multi_label=True`: entailment vs contradiction for that one hypothesis). Lines at or above the threshold are tasks. Owner, due date and merging are the rules' (`rules.item_for_line`, `rules.merge`); a chosen line with no rule trigger keeps the whole line as its text, and its owner comes from "I" (speaker), a name, "you" (who answers) or nobody.

Batched (32), on Apple's MPS if available, else CPU. Scores are cached on disk by model, revision, hypothesis and the exact input (`3_action_items/cache/`, gitignored), so a rerun only scores new lines.

## 3. Evaluation ([`6_evaluation/action_items/`](../6_evaluation/action_items/))

1. **Embed** every predicted text and every gold text with `BAAI/bge-small-en-v1.5` at revision `5c38ec7c…` (CLS vector, L2-normalized). For AMI, the gold text is compared without its owner and modal ("The Marketing Expert will prepare a report" → "Prepare a report"), since predictions are task phrases and the owner is scored on its own.
2. **Match one to one, best first**: take the most similar (predicted, gold) pair, remove both, repeat, while the cosine similarity is at least **0.70**.
3. **Count**, summed over meetings (micro):
   - precision = matched / predicted, recall = matched / gold, F1;
   - **owner accuracy** on matched pairs: the predicted owner (a display name, role, first name or label; "", "team", "everyone" = unassigned) is one of the gold owners, or both are unassigned;
   - **due accuracy** on matched pairs whose gold names a time: the same due key.
4. **95% intervals**: bootstrap over meetings, B = 2000, `numpy.random.default_rng(0)`, percentile method.

**The match threshold** was chosen on dev only, without any baseline output ([`calibrate.py`](../6_evaluation/action_items/calibrate.py), [`results/tuning/match_threshold.json`](../6_evaluation/action_items/results/tuning/match_threshold.json)): for every gold item and every transcript line in its meeting, a pair is "the same task" if the line is one the item was written from. 0.70 separates those pairs best (F1, mean of AMI dev and synthetic dev).

### Breakdowns (fixed before any eval or test result: [`breakdowns.py`](../6_evaluation/action_items/breakdowns.py), commit `137639f`)

- **AMI**, per meeting:
  - speakers: all native English / mixed / all non-native;
  - gender: all male / mixed / all female;
  - meeting type: a (kickoff) / b+c / d (final).
  A team's 4 meetings share the speaker groups. Native language comes from `participants.xml` where it has the person, else from the AMI participant id (`MEO015`: male, Edinburgh, Other language). No Week 9 grouping existed in the repo.
- **Synthetic**:
  - by **edge case type** (13 types), scored on the items in the tagged lines (gold whose evidence is there, predictions whose source lines are there);
  - by the series' target feature (F1 / F2 / F3).
- Every group has its n; **groups with n ≤ 4 are flagged "too small to read"**. With 20 meetings per split, most are.

## 4. Tuning (dev only)

[`3_action_items/tuning/tune.py`](../3_action_items/tuning/tune.py), objective: the mean of item F1 on AMI dev and synthetic dev (each dataset counts the same). Results in [`results/tuning/`](../6_evaluation/action_items/results/tuning/).

| Baseline | Grid (dev) | Chosen | Dev mean F1 |
|---|---|---|---|
| Rules | `merge_jaccard` 0.3 to 0.7, `lookahead_lines` 2 to 4, item text to the end of the sentence or of the line | 0.4, 3, sentence | 0.435 (AMI 0.21, synthetic 0.66) |
| Zero-shot | 2 scoring modes x 4 hypothesis wordings x context (line alone / with the line before) x 35 thresholds (0.50 to 0.9998) | entailment, "In this text, someone commits to doing a task or is asked to do one.", line alone, 0.9994 | 0.326 (AMI 0.23, synthetic 0.42) |
| Matching | cosine threshold 0.50 to 0.90 | 0.70 | (calibration F1, not item F1) |

Changes made to the zero-shot grid after its first dev run, and why (dev only):
- **Finer thresholds above 0.999.** The first run peaked at 0.999, the top of the grid. The single-hypothesis score is above 0.9 for 81% of AMI dev lines.
- **A second scoring mode** (task hypothesis vs "small talk, a question or a discussion, not a task"). It didn't win.
- **Lines with fewer than 2 content words aren't scored.** Dev errors: fragments like "Okay so this we had" passed the classifier.

All three are in `settings.py` with comments.

The rules themselves (trigger lists, exclusions, owner rules) were written by reading dev transcripts and dev errors only.

## 5. Scoring another system (e.g. the LLM)

1. Get the exact transcripts the baselines read (same lines, same line ids):
   ```bash
   .venv/bin/python 6_evaluation/action_items/export_meetings.py --data ami --split eval --out 5_data/processed/ami_eval.json
   .venv/bin/python 6_evaluation/action_items/export_meetings.py --data synthetic --split test --out 5_data/processed/synthetic_test.json
   ```
   Each meeting has `people` (display names) and `lines` (`id`, `speaker`, `start`, `text`).
2. Run the system on each meeting and write one JSON file:
   ```json
   {"meetings": {"ES2004a": {"items": [
     {"text": "Prepare a report on trendwatching", "owner": "Marketing Expert", "due": "next meeting", "source_line_ids": ["t1234567"]}
   ]}}}
   ```
   Only `text` is required. `task` is accepted for `text` (the LLM summarizer's field), and `{"ES2004a": [items]}` works too. `owner`: a display name, role, first name or label; `""` = unassigned. `due`: a date or a phrase. `source_line_ids` are only used by the synthetic edge-case breakdown.
3. Score it, and log it next to the baselines:
   ```bash
   .venv/bin/python 6_evaluation/action_items/score.py --data ami --split eval --predictions llm_ami_eval.json --name llm
   .venv/bin/python 6_evaluation/action_items/score.py --data synthetic --split test --predictions llm_synthetic_test.json --name llm
   .venv/bin/python 6_evaluation/action_items/report.py      # the tables, with the LLM's rows
   ```
   Or, from Python, with the same loaders (run from the repo root):
   ```python
   import json, sys
   for folder in ["3_action_items", "6_evaluation/action_items", "5_data/ami"]:
       sys.path.insert(0, folder)
   import data
   meetings, info = data.load("ami", "eval")     # m.lines (contract lines), m.names() (display names)
   out = {"meetings": {m.id: {"items": my_llm(m.lines, m.names())} for m in meetings}}
   json.dump(out, open("llm_ami_eval.json", "w"))
   ```

Tune the LLM's prompt on dev (`--split dev`), not on eval or test.

## 6. Results log

[`6_evaluation/action_items/results/results_log.jsonl`](../6_evaluation/action_items/results/results_log.jsonl), one line per run, like the summarization log:
- `commit` + `uncommitted_changes`;
- `data_hashes`: AMI `data_hash`, the zip's SHA-256 and the extractive links' hash; or the synthetic commit and the hash of the files read;
- `config` + `config_hash`, `model_versions` (classifier and embedder, with revisions);
- `metrics` (with intervals), `breakdowns`, `timing`;
- Python, package versions and hardware (chip, device).

`results/runs/<run_id>.json` adds every matched pair and every miss per meeting. `results/predictions/<run_id>.json` has the predicted items in the contract format.

The wrong owner numbers of [section 8](#8-week-7-decision-rule-wrong-owners-on-the-storyboard-b-slice) are logged the same way in `results/owner_slice/` (`results_log.jsonl` and `runs/`), one line per scored run, each naming the run whose predictions it read (`source_run`).

## 7. Why AMI scores are low

AMI eval F1 is 0.08 (rules), 0.09 (zero-shot) and 0.16 (LLM, mean of 5 seeds), against 0.66 / 0.40 / 0.87 on synthetic test. Checked in December 2026 on main at `3217015`: **it is not a bug in the matching.** Both ground truths load (AMI from `5_data/raw/ami`, data_hash `1ce0450de10c`; synthetic from commit `d0cbb4b`), and a rerun gives exactly the logged numbers (LLM seeds 0.049 / 0.182 / 0.200 / 0.208 / 0.178). The matching does what section 3 says. The cause is the AMI gold. One small bug in reading the gold owners was found and fixed; it changes no number ([7.2](#72-evaluation-change-gold-owners-no-number-changed)).

### 7.1 What the evidence shows

1. **Few gold items, written as summary lines.**
   - **AMI eval:** 30 items in 20 meetings (1.5 per meeting, 3 meetings with none). Items are short: a median of 6 words once "The X will" is removed.
   - **Synthetic test:** 112 items (5.6 per meeting), a median of 14 words.
   - **What the 30 AMI items are,** by our reading:

     | Kind | Items | Example |
     |---|---|---|
     | A role's standard job for the next phase | 17 | "The Industrial Designer will prepare the working design" |
     | The questionnaire or final report | 5 | |
     | "Everyone works on their part" | 3 | |
     | Not the participants' own tasks | 2 | "Their coaches will send specific instructions" |
     | Specific to the discussion | 3 | "look at the corporate website" |

   - **No transcript line linked:** 5 of the 30.
2. **Those jobs are rarely said as tasks.** ES2014a's three gold items come from three lines with no verb and no "will": "Okay, so we've got um the working design for I_D_." / "For U_I_D_ the technical functions design." / "Marketing, the user requirement specification." The rules need a commitment phrase, and none of the 5 LLM seeds listed them.
3. **Real tasks the gold doesn't list count as wrong.** In ES2014a all 5 LLM seeds list a task to write up and share the meeting minutes, which the Project Manager did say ("write up some minutes of this meeting to give it to you for the next meeting"). The summary doesn't have it. The rules predict 91 items for 30 gold, so their precision could be at most 0.33 even if every gold item were found.
4. **Two tasks in one gold sentence** (2 of 30 on eval, 3 of 41 on dev). One-to-one matching counts only one prediction per gold item. The extra words also pull a right answer under 0.70 (examples 3 and 4 below).
5. **The threshold is not the cause.**
   - On AMI dev, the threshold that best separates an item's own transcript lines from the other lines is 0.775 (calibration F1 0.38): higher than 0.70, not lower. At 0.60 that F1 falls to 0.06.
   - For short tasks, different tasks often score 0.65 to 0.75, so lowering the threshold adds wrong matches. For example, "Do a preliminary rating of all those criteria on the whiteboard here" already matches "Fill out a final evaluation questionnaire" at 0.747.
6. **Owners don't change F1.** F1 ignores owners, and AMI owner accuracy rests on 1 to 5 matched items per run.

**Five model tasks next to the gold task they should match** (cosine similarity; a match needs 0.70):

| # | Split, meeting | Model task (system) | Gold task (as compared) | Similarity | Result |
|---|---|---|---|---|---|
| 1 | eval, IS1009c | "Work together on a prototype using modelling clay" (LLM, seeds 43 to 46) | "Work together on a prototype using modeling clay." | 0.980 | matched; owner "Jana and Francine" (seed 44: "Multiple speakers (A, B)") counted wrong: AMI gives roles, not first names |
| 2 | eval, TS3007d | "Finish my end report" (rules) | "Finish the final report." | 0.914 | matched |
| 3 | eval, TS3007c | "Keep busy with product evaluation" (LLM seed 44, Marketing Expert) | "Work together on a prototype, using the SMARTboard. The marketing expert will work on the product evaluation." | 0.689 (0.858 against its second sentence alone) | missed: the gold item already went to "Work together on a prototype and draw it on the SMARTboard" (0.834) |
| 4 | dev, IS1008c | "Find out cost on it" (rules) | "Find out how much the display component costs and will present his marketing strategy at the next meeting." | 0.661 (0.801 against the first task alone) | missed |
| 5 | dev, IS1008a | "Send us a copy of your slides" (rules, Project Manager) | "Post his presentation to be available for all participants." | 0.679 | missed: a paraphrase just under 0.70 |

The opposite case is a gold item that no system said. In ES2014a, "Prepare the working design." (Industrial Designer) is closest to the LLM's "Write up and distribute the meeting minutes for the next meeting", at 0.591. That is a different task, and a real one.

**The AMI gold owner is sometimes wrong.** IS1009c's gold says "The industrial designer will come up with a user interface design". The transcript says "the U_I_D_ is supposed to uh come up with the user interface design". Three LLM seeds answer User Interface Designer and are counted wrong.

The LLM's 8 owner misses on AMI eval (over 5 seeds) break down as:
- 4 on that item;
- 3 "Jana and Francine";
- 1 "Multiple speakers (A, B)", a real LLM mistake.

### 7.2 Evaluation change: gold owners (no number changed)

**What was wrong:** `data.ami_owners` missed some role names the summary writers use:
- "interface specialist" (11 sentences in the corpus) and "industrial specialist";
- "the ID" and "the ME";
- the typo "Industrial Deigner";
- "marketing manager", which it read as Marketing Expert + Project Manager.

Also, `ami_gold_sentences` kept "NA." and "\*NA\*." ("no actions") as gold items. That happens in 3 training meetings.

**The fix:** checked against all 287 AMI action sentences, not tuned on eval:
- 21 sentences get the right owners;
- the 3 placeholders are dropped;
- no text used for matching changes.

**Effect on dev and eval:** no dev item changes. 4 eval items change owners (ES2014a, IS1009a twice, IS1009c). No setting changed, and the threshold stays 0.70.

Dev and final reruns, before and after (the "before" numbers are the logged ones):

| Run | F1 before | F1 after | Owner acc. before | Owner acc. after |
|---|---|---|---|---|
| rules, AMI dev | 0.210 | 0.210 | 0.56 (16) | 0.56 (16) |
| zero-shot, AMI dev | 0.234 | 0.234 | 0.27 (15) | 0.27 (15) |
| rules, synthetic dev | 0.659 | 0.659 | 0.90 (84) | 0.90 (84) |
| zero-shot, synthetic dev | 0.417 | 0.417 | 0.87 (39) | 0.87 (39) |
| rules, AMI eval | 0.083 | 0.083 | 0.40 (5) | 0.40 (5) |
| zero-shot, AMI eval | 0.090 | 0.090 | 0.40 (5) | 0.40 (5) |
| LLM, AMI eval (mean of 5 seeds) | 0.163 | 0.163 | 0.64 | 0.64 |
| rules, synthetic test | 0.659 | 0.659 | 0.88 (85) | 0.88 (85) |
| zero-shot, synthetic test | 0.396 | 0.396 | 0.95 (40) | 0.95 (40) |
| LLM, synthetic test (mean of 5 seeds) | 0.871 | 0.871 | 0.985 | 0.985 |

Nothing moves. Of the 4 eval items with new owners, some were never matched. The others were matched with an owner that is wrong under both readings: zero-shot's "Marketing Expert" for ES2014a, and the LLM's "Jana and Francine" for IS1009c.

### 7.3 An extra measure that fits AMI better (suggested, not applied)

**A small human-checked sample.** Most of what goes wrong above is a judgment the embedding can't make:
- real tasks missing from the gold;
- two tasks in one gold item;
- paraphrases near 0.70.

AMI eval is small enough to check by hand: 30 gold items, and the LLM predicts 11 to 20 items per seed.

1. Write the checking instructions on AMI dev first, and freeze them before looking at eval.
2. For each meeting, a person reads the transcript and every predicted item, and marks each prediction:
   - (a) is it a task really given or taken in the meeting?
   - (b) which gold item does it cover, if any? A paraphrase counts, and so does half of a two-task gold sentence.
3. Report two numbers, labelled as human-checked, with their n:
   - **precision against the transcript:** (a) / predicted;
   - **human-matched recall:** gold items covered / gold.
4. Report them next to the automatic F1, which stays the reported number. Nothing here has been applied to eval or test results.

**Done for a part of it:** [`manual_check_AMI.md`](../6_evaluation/action_items/manual_check_AMI.md) has 15 of Gemini's AMI eval false positives, labelled by hand by Aatmaj (result in section 7.4). The full sample above (every prediction, and human-matched recall) has not been done.

### 7.4 Precision, recall and F1 of every system

Rerun on 2026-12-06 at commit `b6717c4` (no uncommitted changes; the same numbers as the logged November and December runs), with `report.py --prf`. Nothing was tuned on these meetings. n = 20 meetings for every row; the brackets are 95% bootstrap intervals over meetings (B = 2000).

| System | Data | Meetings | Runs | Gold items | Predicted (per run) | Matched (per run) | Precision | Recall | F1 |
|---|---|---|---|---|---|---|---|---|---|
| Rules | AMI eval | 20 | 1 | 30 | 91 | 5 | 0.05 [0.01, 0.09] | 0.17 [0.04, 0.33] | 0.08 [0.02, 0.14] |
| Zero-shot | AMI eval | 20 | 1 | 30 | 81 | 5 | 0.06 [0.02, 0.10] | 0.17 [0.05, 0.31] | 0.09 [0.03, 0.15] |
| Gemini | AMI eval | 20 | 5 | 30 | 15.6 | 3.8 | 0.24 [0.02, 0.46] | 0.13 [0.01, 0.28] | 0.17 [0.01, 0.34] |
| Rules | synthetic test | 20 | 1 | 112 | 146 | 85 | 0.58 [0.53, 0.64] | 0.76 [0.71, 0.81] | 0.66 [0.61, 0.71] |
| Zero-shot | synthetic test | 20 | 1 | 112 | 90 | 40 | 0.44 [0.35, 0.53] | 0.36 [0.27, 0.44] | 0.40 [0.31, 0.47] |
| Gemini | synthetic test | 20 | 5 | 112 | 97.8 | 91.4 | 0.93 [0.89, 0.97] | 0.82 [0.76, 0.88] | 0.87 [0.83, 0.91] |

- **Which Gemini:** the live notes as they run on main. The runs (`2_summarization/tuning/results/eval_band/`) used the same prompt (byte for byte), reply format, model (`gemini-3.5-flash-lite`), 6 context lines and 132-191 word range as the bridge today, at the 120 s update interval (Send bot's recommended choice). The 30 s default has no test run. The action items scored are each meeting's last update, which is what the meeting page shows before anyone edits.
- **Gemini's 5 seeds are pooled:** each meeting's counts are summed over the seeds, and the bootstrap resamples meetings, each with all its seeds. F1 per seed on AMI: 0.049, 0.178, 0.182, 0.200, 0.208 (synthetic: 0.855 to 0.878).
- **Recall ignores extra predictions.** It is matched gold items / gold items: how many of AMI's listed tasks were found. A system that predicts too much loses precision, never recall.
- **On AMI, recall is low for every system.** The rules and zero-shot find 5 of the 30 listed tasks (0.17), and Gemini finds 3.8 on average (0.13). The intervals overlap, so the three can't be told apart. Section 7.1 shows why: most AMI items are a role's standard job, which nobody says as a task.
- **Gemini's AMI precision (0.24) is low partly because the gold is incomplete.** Gemini predicts few items (15.6 per run against 81 to 91 for the baselines), so it has the best precision, but 3 of 4 of its items still count as wrong. **Checked by hand** (Aatmaj, [`manual_check_AMI.md`](../6_evaluation/action_items/manual_check_AMI.md)): of 15 of those wrong items, sampled at random from 11 meetings, 11 were correct predictions (10 real tasks the AMI summary doesn't list, such as "write the minutes" in 3 meetings, and 1 gold task worded differently), so the 0.24 understates Gemini's precision on AMI, but n = 15 is too small to say by how much, and the table keeps the automatic number.
- **The intervals are wide on AMI** (Gemini's F1 0.01 to 0.34): 30 gold items, and one meeting (IS1009c) holds 12 of Gemini's 19 matches over the 5 seeds.
- **On synthetic test, Gemini has the best F1** (0.87, its interval apart from the rules' 0.66) **and precision** (0.93 against 0.58). On recall it is only a little ahead of the rules (0.82 against 0.76, intervals overlapping); zero-shot finds the fewest (0.36).

## 8. Week 7 decision rule: wrong owners on the Storyboard B slice

> Rule (Week 7 experiment card, field 10): (1) Keep the architectures that beat the baseline on action-item F1. (2) Pick the one with the lowest wrong-owner rate among confident items on the slice. (3) The LLM wins only if it beats both others on the slice. Rows within one standard deviation are tied, and a tie goes to the cheaper, more inspectable row.

**The slice:** the People group of the Storyboard B grouping, the same grouping as the Week 11 slides ([`RELEASE_PLAN.md`](../RELEASE_PLAN.md) section 2; `GROUPS` in [`all_models_table.py`](../2_summarization/tuning/all_models_table.py)). These are the synthetic test meetings tagged with an absent person discussed, a task to an absent person, a task offered then taken by someone else, or a vague owner.
- That is **14 of the 20 meetings**: SY0103b, SY0110a, SY0110d, SY0202a, SY0202b, SY0202c, SY0202d, SY0209a, SY0209b, SY0209c, SY0209d, SY0304a, SY0304c, SY0304d.
- They have **80 gold tasks**: 76 name an owner, and 4 have an unclear owner.
- Whole meetings count, as in the summary B slice. Only 30 of the 80 tasks come from the tagged People lines themselves.

**How it's measured** ([`owner_slice.py`](../6_evaluation/action_items/owner_slice.py)):
- **Predictions:** the logged ones from section 7.4 (rules, zero-shot, and Gemini seeds 42–46 at 120 s), matched exactly as logged; the script checks that. Nothing was rerun, tuned or changed.
- **Wrong owner rate:** among matched items whose gold task names an owner, the share where the predicted owner is someone else or nobody.
- **Owner unclear share:** the share of matched items whose gold owner is unclear or none. These items are kept out of the wrong owner rate.
- **No confidence score:** none of the systems gives one, so every matched item counts.
- **Intervals:** brackets are 95% bootstrap intervals over meetings (B = 2000). For Gemini, counts are the mean per run, the rates are the mean ± SD over its 5 seeds, and the interval pools the seeds per meeting, as in 7.4.
- **Log:** [`results/owner_slice/results_log.jsonl`](../6_evaluation/action_items/results/owner_slice/results_log.jsonl), runs `20261206T215729Z_*`, commit `c63527f`, no uncommitted changes. Every matched item is in `results/owner_slice/runs/`. `owner_slice.py --report` prints this table again.

| System | Part | Matched items | Gold names an owner | Wrong owner (no owner given) | Wrong owner rate [95% CI] | Gold owner unclear or none | Owner unclear share [95% CI] |
|---|---|---|---|---|---|---|---|
| Rules | People slice | 62 | 58 | 6 (1) | 10.3% [3.5%, 18.2%] | 4 | 6.5% [1.7%, 11.6%] |
| Zero-shot | People slice | 28 | 28 | 2 (0) | 7.1% [0.0%, 17.9%] | 0 | 0.0% [0.0%, 0.0%] |
| Gemini (5 seeds, mean ± SD) | People slice | 65.0 | 62.2 | 1.0 (0.0) | 1.6% ± 1.1% [0.0%, 4.0%] | 2.8 | 4.3% ± 0.7% [0.0%, 8.5%] |
| Rules | All synthetic test | 85 | 81 | 10 (2) | 12.3% [6.0%, 19.3%] | 4 | 4.7% [1.2%, 8.7%] |
| Zero-shot | All synthetic test | 40 | 40 | 2 (0) | 5.0% [0.0%, 12.2%] | 0 | 0.0% [0.0%, 0.0%] |
| Gemini (5 seeds, mean ± SD) | All synthetic test | 91.4 | 88.6 | 1.2 (0.0) | 1.3% ± 0.9% [0.2%, 3.1%] | 2.8 | 3.1% ± 0.5% [0.0%, 6.4%] |

**The rule, step by step.** Here "the baseline" is the rules: the rollback (baseline) engine uses them for action items, and they are the better of the two baselines.
1. **Filter on F1** (section 7.4; Gemini as mean ± SD over seeds).
   - Zero-shot is below the rules on synthetic (0.40 vs 0.66) and level on AMI (0.09 vs 0.08), so it is dropped.
   - Gemini beats the rules on both: 0.87 ± 0.01 vs 0.66 on synthetic, and 0.16 ± 0.07 vs 0.08 on AMI. The AMI gap is 0.08, just over one SD.
   - Kept: Gemini.
2. **Pick** the lowest wrong owner rate on the slice: Gemini, 1.6% ± 1.1%.
3. **Check** that Gemini beats both others on the slice. The rules (10.3%) and zero-shot (7.1%) are about 9 and 6 points above it, both more than one SD (1.1 points). So there is no tie, and the tie rule (which would favor the rules) isn't used.

**So the rule picks Gemini.** The pick is the same if all three rows are kept in step 1, or if zero-shot is taken as the baseline.

- **The SD only covers Gemini's run-to-run spread**, not which meetings were sampled. Gemini's 95% interval (0% to 4.0%) overlaps zero-shot's (0% to 17.9%). The win over zero-shot rests on about 1 wrong owner in 62 per run, against 2 in 28.
- **Zero-shot's rate is lower than the rules', but on fewer items.** It matches only 28 of the 80 tasks, the explicitly stated ones.
- **Tasks for absent people cause many of the errors.** 3 of the rules' 6 wrong owners are tasks for an absent person. In SY0110a, a task for the absent Marta went to Priya with all three systems (Gemini in 1 of 5 seeds).
- **Gemini repeats one mistake:** in SY0304c it gives "Ask the estates office…" to Marcus instead of Hannah in 3 of 5 seeds.
- **Owner unclear:** all 4 such tasks in the test set are in this slice. The rules matched all 4 and named nobody, which is right. Gemini matched 2.8 per run and named someone once (seed 42). Zero-shot matched none.
- **Owners aren't clearly harder on the slice** than on the whole test set: rules 10.3% vs 12.3%, zero-shot 7.1% vs 5.0%, Gemini 1.6% vs 1.3%. The slice is 14 of the 20 meetings, so the two can't differ much.
