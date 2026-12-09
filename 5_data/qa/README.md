# Knowledge-base question sets (Feature 3)

Questions a teammate would ask about past meetings, each with its answer and the exact place in the meeting
where the answer is. Used to score the knowledge base (`6_evaluation/qa/kb_benchmark.py`) and to fit its
confidence score (`4_qa/answer/confidence.py`).

| File | Questions | Meetings | Answer is ... | Evidence is ... |
|---|---|---|---|---|
| `ami/dev.jsonl` | 347 | 20 AMI dev meetings | a sentence of AMI's human summary | the dialogue acts AMI links it to |
| `ami/eval.jsonl` | 332 | 20 AMI eval meetings | " | " |
| `synthetic/dev.jsonl` | 413 | 20 synthetic dev meetings | a labelled fact (`qa_facts`) | the fact's `evidence_segments` |
| `synthetic/test.jsonl` | 409 | 20 synthetic test meetings | " | " |

Dev is for choosing settings; eval / test is for reporting. Splits are the projects' own:
`5_data/ami/ami_scenario_split.json` and `5_data/synthetic/data/splits/synthetic_splits.json` (whole series per
split, so no team appears in two splits). Train meetings are left out: nothing in the knowledge base is trained.

## Storyboard B slices

Synthetic rows carry `b_slice`: the Storyboard B groups (the same Time / People / Intent groups as
`RELEASE_PLAN.md` and `deploy/gate/`) that the question touches. A question is in a group when its evidence
overlaps an edge case of that group, or its answer is that kind of fact:

| Group | Edge cases (scenarios.yaml) | Fact types | Test questions |
|---|---|---|---|
| Time | plan change, self-correction, interleaved topics, reassigned or dropped, action removed | `plan_change`, `action_item_removed` | 46 |
| People | absent person discussed, task to an absent person, offered then taken by someone else, vague owner | `absence` | 53 |
| Intent | sarcasm as fact, unagreed decision, off-topic tangent | `unagreed_proposal` | 45 |

133 of the 409 test questions are in at least one group (the counts above add up to 144 because a question can be in two groups). AMI has no edge-case labels, so its `b_slice` is empty.

## Row format

```json
{"id": "SY0302b.f6", "dataset": "synthetic", "split": "dev", "meeting_id": "SY0302b", "series_id": "SY0302",
 "stage": "functional design",
 "question": "Did we ever agree to make the timer fully waterproof?",
 "answer": "The industrial designer stated that the timer would be made fully waterproof as if it were settled, but nobody agreed ...",
 "answer_type": "unagreed_proposal", "agreed": false, "refers_to_meeting": null,
 "evidence_segments": ["SY0302b.s0040", "SY0302b.s0041", "SY0302b.s0042"],
 "evidence": ["[171.0] Tomas: So if it's near the sink and the hob it's going to get splashed, so we're making it fully waterproof. That's, that's settled I think.", "[181.4] Gareth: Uh.", "..."],
 "evidence_start": 170.99, "evidence_end": 185.47,
 "b_slice": ["Intent"], "edge_cases": ["F3_UNAGREED_DECISION"]}
```

`stage` is the synthetic meeting's place in its series (kickoff, functional / conceptual / detailed design).
AMI rows have `section` (abstract / decisions / actions / problems) instead of `answer_type`, no `stage`, and
`evidence_dialogue_acts` instead of `evidence_segments`. Times are seconds from the meeting start.

## How it was made, and what to trust

- **Answers and evidence come from the corpora's own labels**, not from us: AMI's human summaries and summary
  links; the synthetic generator's `qa_facts` (each checked by its validator, `5_data/synthetic`).
- **The question wording was written by Claude** (`questions/ami.json`, `questions/synthetic.json`), from the
  answer alone, as a teammate would ask it later: short, in its own words, "last time" when the fact refers to an
  earlier meeting, "did we agree ..." for unagreed proposals. It saw the answer, never the transcript, so it can't
  copy the transcript's wording. **Not human-reviewed yet**: spot-check before treating the numbers as final.
- On average 60% of a question's content words also appear in its answer (the topic nouns), and no question
  repeats within a meeting.

## Rebuild

```bash
.venv/bin/python 5_data/qa/build_qa.py                  # needs the AMI data (5_data/ami/fetch_data.py)
.venv/bin/python 5_data/qa/build_qa.py --inputs DIR     # the batches the questions were written from
```

AMI is CC BY 4.0 (`5_data/ami/LICENSE_AMI.txt`); the AMI rows quote its summaries and transcripts with attribution.
