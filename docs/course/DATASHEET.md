# Datasheets

Two datasets are scored in this project: the AMI Meeting Corpus and our synthetic meetings.

- **Part 1 (AMI)** is Appendix B of our project proposal (Team HW #1, Week 4), copied word for word. Only the layout changed (line-break hyphens joined).
- **Part 2 (synthetic)** is new. It follows the same Gebru et al. (2021) questions. Every fact in it comes from files in this repo, named next to it.

---

## Part 1. Datasheet for the AMI Meeting Corpus

Answers to the Motivation, Composition, and Collection Process questions of Gebru et al. (2021) for our primary dataset.

### Motivation

1. **Purpose.** The AMI project, a European-funded consortium focused on technology that helps groups interact better, collected the corpus to support indexing meetings for the things users care about, such as topic changes, decisions, and mentions of a particular person or subject, so that meeting browsers could give work groups better access to their past meetings.
2. **Creators.** The European-funded AMI project (FP6-506811), a 15-member multi-disciplinary consortium.
3. **Funding.** The European-funded AMI project (FP6-506811).
4. **Other comments.** AMI’s action items only name owners by role title, and no meeting assigns a task to someone absent, so we will add synthetic meetings to test that case.

### Composition

5. **Instances.** Each instance is a recorded meeting, in English, across three rooms with different acoustics, mostly with non-native speakers. Each meeting was captured through close-talking and far-field microphones, individual and room-view cameras, slide projector output, an electronic whiteboard, and digital pens.
6. **Count.** 171 meetings: 138 scenario (ES 60, IS 38, TS 40) and 33 non-scenario (EN 16, IN 10, IB 7), about 100 hours in total.
7. **Sample or complete.** Complete, since the project was done specifically to create this dataset. But only about one third were meetings that would have happened normally; the rest were held to collect the data.
8. **Data per instance.** Linked XML files in the NXT format: one timestamped transcript per speaker (most meetings have four speakers), annotation layers that link back to the transcript, and free-text abstractive summaries. Transcripts are verbatim, with British spellings and uncorrected grammar. Two metadata files describe each speaker’s meeting, role, data split, and demographics. Audio and video are distributed separately.
9. **Labels.** Annotation layers include abstractive summaries (142 meetings), topics and dialogue acts (139), extractive summaries (137), named entities (117), and a separate decision layer (47). Each abstractive summary has abstract, actions, decisions, and problems sections, totaling 694 decisions and 287 real actions, about 2 actions per meeting; 9 meetings have no action sentences.
10. **Missing information.** 42 speakers have no native-language data, about 23% of transcribed words; we will report them as a separate “unknown” group rather than drop them. 9 meetings have empty actions sections and 2 have empty decision sections, and 5 meetings have an abstractive summary but no extractive links, so their decisions and actions can’t be traced to a speaker.
11. **Relationships.** Yes. Scenario meetings come in series of four (a to d) with the same participants working on one project, speakers can be followed across meetings through their participant IDs, and summary sentences link through dialogue acts to speakers.
12. **Splits.** Yes: scenario-only, full-corpus, and full-corpus-ASR partitions plus 5 and 10-fold cross-validation splits. 98 meetings are marked training, 20 development, and 20 unseen (evaluation); the non-scenario meetings have no split.
13. **Errors and noise.** Mostly clean, with a few garbled words, two words without a timestamp, 28 utterances without a dialogue act label, some inconsistent participant details, and a few meetings with seat swaps, audio dropouts, or badly placed microphones.
14. **Self-contained.** Yes. QMSum, which we are also considering, reuses AMI’s product meetings, so the two overlap.
15. **Confidential data.** Part of the data comes from actual meetings, so it might contain confidential information, but participants were informed beforehand and gave consent, though the consent form noted that anonymity couldn’t be fully guaranteed.
16. **Offensive content.** The creators don’t address this, and we don’t think so.
17. **Subpopulations.** Yes. Gender, age, and native language are recorded. Of 189 participants, 123 are male and 66 female, and 91 are native English speakers; ages range from 18 to 58 (median 26). The 40 TNO speakers’ age and language are unknown, and some subgroups are small (only 8 female non-native participants appear in meetings with dialogue act annotation), so results for those groups are fragile.
18. **Identifiable individuals.** Yes. First names appear in the transcripts and the named entity layer, though the summaries refer to people only by role, and the consent form stated participants might be recognizable to some people.
19. **Sensitive data.** Gender, native language, and some age data, plus voice and face recordings, which could be considered biometric.
20. **Other comments.** None.

### Collection process

21. **How acquired.** The recordings were captured directly, and everything else was produced by people or derived from the recordings: transcription in two passes, word timings from forced alignment, hand annotation, and self-reported demographics. Reliability results are published for named entities, but not for dialogue acts, topics, or summaries, and each summary was written by a single annotator.
22. **Mechanisms.** Three instrumented rooms with close-talking and far-field microphones, cameras, slide projector capture, an electronic whiteboard, and digital pens. Transcription used ChannelTrans, and most annotations used tools built on the NITE XML Toolkit.
23. **Sampling strategy.** Not a random sample: the meetings were planned for research. We are using the whole set.
24. **Who was involved.** Meeting participants, transcribers, annotators, and the researchers who ran the scenario. Compensation: unknown.
25. **Timeframe.** Unknown; the documentation doesn’t state a collection period.
26. **Ethical review.** The European Commission reviewed the project’s ethics through a checklist at the proposal stage, questioning at hearings and reviews, and safeguards written into the contracts.
27. **Direct or third party.** Collected directly from the participants; we obtain it from the official website.
28. **Notification.** Yes, through a consent form all participants signed, and they were told the purpose of the data collection.
29. **Consent.** Yes, through the signed consent form (`https://groups.inf.ed.ac.uk/ami/corpus/ami_consent_form_081004.pdf`).
30. **Revoking consent.** During the study, participants could stop at any point and request removal of part of a meeting; revoking consent after release: unknown.
31. **Impact analysis.** Unknown; we couldn’t find one.
32. **Other comments.** None.

The copy we use is pinned in [`5_data/ami/MANIFEST.json`](../../5_data/ami/MANIFEST.json) (zip and split-file hashes).

---

## Part 2. Synthetic meetings

### Motivation

1. **Purpose.** To test cases AMI does not cover (Part 1, item 4): tasks given to someone absent, owners named in what was said, tasks that are reassigned or dropped, vague tasks with no owner, decisions nobody agreed to, and questions about earlier meetings.
2. **Creators.** The LiveMinutes team, from scenarios agreed with the originator (Specification, Section 3). The generator is [`5_data/synthetic/`](../../5_data/synthetic/README.md).
3. **Funding.** No outside funding. The calls went through Claude Code signed in with the org account (`5_data/synthetic/README.md`).
4. **Owner.** The originator, Ashmit Gupta (Specification, Section 3; NDA, Sections 1 and 5).

### Composition

5. **Instances.** Each instance is one written meeting: a transcript with speakers and synthetic timestamps, a summary with abstract, actions, decisions, and problems sections, gold action items, Q&A facts, and edge-case tags. Format: the same JSON schema as our AMI conversion (`5_data/synthetic/schema/meeting.schema.json`).
6. **Count.** **100 meetings in 25 series** of four (a to d), all in English (`5_data/synthetic/data/raw/manifest.json`, `counts`). Series by feature: F1 10, F2 10, F3 5. About 14 hours of meeting time (6.1 to 10.8 minutes per meeting, median 8.4) and 111,432 words in 12,118 segments.
7. **Labels.** 631 gold action items (569 active, 35 reassigned, 27 dropped; 26 marked owner unclear), 2,085 Q&A facts, and 200 edge-case tags. Each item points to the evidence segments it came from.
8. **People.** Every meeting has four fictional participants in AMI’s four roles (project manager, industrial designer, user interface, marketing). 48 of the 400 participant slots are marked absent. The products discussed are fictional (7 different products).
9. **Scenarios.** 13 scenarios (6 for F1, 4 for F2, 3 for F3) in `5_data/synthetic/scenarios/scenarios.yaml`. Each series covers all scenarios of its feature.
10. **Splits.** Whole series per split, seeded (seed 6170), stratified by feature: train 15 series (60 meetings), dev 5 series (20), test 5 series (20) (`5_data/synthetic/data/splits/synthetic_splits.json`). Kept apart from the AMI split.
11. **Missing information.** No native-language, gender, or age labels, so the synthetic set says nothing about fairness across speaker groups. Timestamps are made up from word counts, not speech.
12. **Confidential or sensitive data.** None about real people: all people, companies, and products are made up. The NDA (Section 2(f)) still lists the synthetic meetings as confidential material owned by the originator.

### Collection process

13. **How made.** Generated by **`claude-opus-5-5`** on **2026-10-31** (first response 16:42 UTC, last 20:52 UTC), through Claude Code’s headless mode with no tools, effort high (`manifest.json`, `model` and `generation_timestamp`). Nothing was hand-written.
14. **Prompts.** Versioned templates in `5_data/synthetic/prompts/v1/`. Each prompt carries the meeting plan and the gold labels of the series’ earlier meetings.
15. **Automatic checks.** Every meeting passed the schema check and the scenario checks (speakers are listed participants, absent people never speak, timestamps go forward, every evidence reference exists, every owner is a participant). A failed check sent the errors back for a retry. 0 meetings failed and 0 were blocked (`manifest.json`, `counts`; `data/raw/validation_report.json`).
16. **Reproducibility.** Every raw model response is committed in `5_data/synthetic/cache/`, and `python -m synthetic build` rebuilds `data/raw/` byte for byte with no API calls. The manifest records the git commit, the config, the prompt and schema hashes, and a sha256 for every output file.
17. **Human review.** Reviewed Dec 13, 2026 by one person, Aatmaj Amol Salunke, with an AI assisted first pass (Claude): the meeting, summary abstract, action items and edge case tags (what the scores use) were all accepted and nothing was edited, so scores use `data/raw/`; transcripts, the other summary sections and Q&A facts were not reviewed, and with one reviewer there is no agreement score ([REVIEW_NOTES.md](../../5_data/synthetic/review/REVIEW_NOTES.md)). The specification planned spot checks by two team members.
18. **Known limits.** Written by one model family, so the meetings are cleaner and more regular than real talk. The eval feeds speakers to the summarizer by role, not name, so wrong-owner rates partly measure role-to-name mapping (see [MODEL_CARD.md](../../MODEL_CARD.md)). The question wording in `5_data/qa/` was also written by Claude.
