# Synthetic data review

The synthetic dataset was reviewed by **Aatmaj Amol Salunke**, covering all 100 meetings through automated consistency checks and manual verification.

Using [`first_pass_check.py`](first_pass_check.py), Aatmaj verified:

- Every action item's owner against its offer and acceptance history, the speaker of each evidence line, its status against drop events, and whether its wording was supported by the evidence.
- Every absence against the meeting's abstract.
- Every edge case's tagged lines for existence and the presence of an absent person where applicable.

The checks raised 12 support-related flags, documented in [`first_pass_flags.json`](first_pass_flags.json). All 12 flagged items were subsequently re-reviewed.

Aatmaj reviewed and accepted all 1,031 items across 100 meetings, with the decisions recorded under `reviewer_1` in [`forms/`](forms/).

Four action items (SY0105b.ai2, SY0202b.ai1, SY0202b.ai3, and SY0202d.ai1) were accepted with the following comment: "Task text carries a cross-reference note (carries over / follows up); harmless for the LLM judge."

The review covered the meetings, summary abstracts, action items, and edge case tags used for scoring. Transcripts, other summary sections (actions, decisions, and problems), and Q&A facts were outside the review scope.

As Aatmaj was the sole reviewer, no inter-reviewer agreement score was calculated. The `reviewer_2` and `resolution` fields remain empty, and `python -m synthetic agreement` was not run.

No modifications to the dataset were required. Consequently, `review-apply` was not run, `data/reviewed/` contains no release, and all scores continue to use `data/raw/`.

There's also an automated consistency check, which can be run using:

`python 5_data/synthetic/review/first_pass_check.py 5_data/synthetic`
