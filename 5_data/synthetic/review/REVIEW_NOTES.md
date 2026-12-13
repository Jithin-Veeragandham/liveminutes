# Synthetic data review

Reviewed **Dec 13, 2026** by **Aatmaj Amol Salunke**: one reviewer, with an AI assisted first pass (Claude).

## First pass

[`first_pass_check.py`](first_pass_check.py) ran automatic consistency checks over all 100 meetings:
- **every action item:** its owner against its offer and accept history, the speaker of every evidence line, its status against drop events, and whether its wording is supported by its evidence lines;
- **every absence** against the meeting's abstract;
- **every edge case's tagged lines:** they exist, and absent cases have an absent person. (The generator's validator had already checked each scenario's own rules.)

It raised 12 flags, all "support" (few of a task's words appear near its evidence lines): [`first_pass_flags.json`](first_pass_flags.json). Claude then read all 12 flagged items.

Rerun: `python 5_data/synthetic/review/first_pass_check.py 5_data/synthetic` (writes `flags.json` in the current folder).

## Decisions

Aatmaj decided every item, in `reviewer_1` of each form in [`forms/`](forms/): 1,031 items in 100 meetings, all accepted. Four action items are accepted with this comment: "Task text carries a cross reference note (carries over / follows up); harmless for the LLM judge." They are SY0105b.ai2, SY0202b.ai1, SY0202b.ai3 and SY0202d.ai1.

- **Scope:** the meeting, the summary abstract, the action items and the edge case tags (what the scores use).
- **Not reviewed:** transcripts, the other summary sections (actions, decisions, problems) and Q&A facts.
- **One reviewer**, so no agreement score: `reviewer_2` and `resolution` are empty, and `python -m synthetic agreement` was not run.
- **Nothing was edited**, so `review-apply` was not run, `data/reviewed/` has no release, and all scores still use `data/raw/`.
