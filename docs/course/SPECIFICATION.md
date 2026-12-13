# LiveMinutes specification

This is Appendix A of our Development Contract and NDA (signed Oct 18, 2026), copied word for word. The signed PDF is [LiveMinutes_Contract_Spec_NDA.pdf](LiveMinutes_Contract_Spec_NDA.pdf) (pages 3 to 6). Only the layout changed: line-break hyphens are joined and the tables are in Markdown. If this file and the PDF ever differ, the PDF wins.

---

## Appendix A. Specification

This specification states what the team will build for the originator, Ashmit Gupta, and how both sides will check it. It draws on our project proposal (Team HW #1), the team stakeholder map (proposal Appendix A), and the AMI datasheet (proposal Appendix B). Where it differs from those documents, the change and the reason are stated where it happens. Sources cited are listed in full in the proposal’s references.

### 1. Problem and users

Meeting notes are usually taken by one distracted participant or written up after the meeting, so teams lose track of what was decided and who owns what, and teammates who missed the meeting depend on records they cannot check. LiveMinutes is a meeting assistant that transcribes a browser-based call, keeps a live list of decisions and action items, connects them to related decisions from earlier meetings, and asks participants to review everything before it is saved.

**Who acts on the output.** Meeting participants, such as a developer who is handed a task, read the live feed and confirm or correct the items assigned to them. The meeting lead uses the confirmed minutes to track follow-up and asks about earlier meetings during the call. A project manager or teammate who missed the meeting works from the confirmed minutes and keyword search afterwards.

**Who is affected without acting.** The person most exposed to harm is a colleague named as a task owner in a meeting they did not attend, who never had a chance to agree or object. All other stakeholders are as listed in the team stakeholder map (proposal Appendix A), unchanged.

### 2. AI features

The three features below are the ones storyboarded for the Week 6 Interaction Walkthrough. They group the features listed in the proposal. The post-meeting review step is part of F1 and F2 rather than a separate feature: nothing is saved to team memory until a participant approves it, and anything not yet reviewed stays provisional and is never used as context. The consent gate (every participant accepts in the meeting chat before recording starts) is a requirement, not an AI feature, and is tested in Section 7.

**Change from the proposal: speaker labels.** The proposal (Section 4.2) planned live speaker diarization with pyannote. After discussion with the originator and evaluating the options, speaker labels are now added after the meeting ends, before review, because labeling speakers during the call adds too much delay for a live feed. During the call, an owner is shown only when the person is named in what was said (“Rahul, can you take the migration?”). A first-person commitment (“I’ll fix it”) shows *owner pending* until speaker labels are added.

#### F1. Live summary and decisions

| | |
|---|---|
| *Input* | The live transcript, cut into 30 to 60 second windows, plus the previous summary. |
| *Output* | A running summary during the call, a final summary at the end, and a list of decisions; every sentence and decision links to the transcript lines it came from. |
| *Who acts* | Participants approve decisions at review; late joiners and absent teammates read the approved minutes. |
| *When wrong* | If a possible decision has no clear agreement, it is flagged “unsure: no one agreed” instead of being shown as settled. At review, a participant opens the source lines to check it, then approves it, edits it, moves it to ideas, or rejects it, and the change is logged. |

#### F2. Action items with owners

| | |
|---|---|
| *Input* | The live transcript windows. |
| *Output* | Action items, each with a task, an owner (or “owner pending” or “owner unclear”), a due date when one was said, how confident the system is, and the evidence line with its timestamp. A vague task with no owner is not added but parked as a possible item. |
| *Who acts* | The owner of each item, who confirms it at review, and the meeting lead who tracks follow-up. |
| *When wrong* | When the system is unsure who owns a task, it says so instead of guessing, and a parked possible item can be turned into an action item in one step. A task given to someone who is not in the meeting is marked *assigned in their absence* and stays pending until that person accepts it or pushes it back; the person who assigned it is responsible for telling them. Any item can be edited or rejected in one step, and each correction is logged with who made it. |

#### F3. Questions about past meetings, and keyword search

| | |
|---|---|
| *Input* | A question a participant asks during or after a meeting, or a keyword they type, plus approved records and transcripts from earlier meetings. |
| *Output* | An answer drawn from earlier meetings, showing the meeting, date, and transcript lines it relies on. Keyword search returns related decisions, open tasks, and transcript lines for a project, topic, or person. |
| *Who acts* | The lead and participants who ask during the call; absent teammates and managers who ask or search afterwards. |
| *When wrong* | Answers rely only on approved records and their transcripts, so a wrong item nobody approved cannot come back as fact. When no earlier meeting supports an answer, the system says so instead of guessing. A loose match is marked as weak, each answer shows why it came up, and a user can dismiss it in one step and say why. Results are limited to meetings the user took part in. |

**Change from the proposal: questions.** The proposal (Section 4.2) had the system generate questions for participants. After discussion with the originator, participants now ask their own questions and the system answers them from earlier meetings’ transcripts, because generated questions were not very useful, while helping participants recall past decisions is much more helpful.

### 3. Data

**Sources.** (1) The AMI Meeting Corpus: about 100 hours of recorded English meetings with audio, manual transcripts, and human-written summaries with decisions and actions sections. (2) Synthetic meetings written by the team for cases AMI does not cover, such as tasks assigned to someone absent and action items with named owners, built from the scenarios the originator describes. Every synthetic record is flagged as synthetic and spot-checked by two team members. (3) The team’s own meetings, and sessions with classmates who agree, recorded only with every participant’s consent, for the live demo.

**Access terms.** AMI is publicly downloadable under a Creative Commons Attribution 4.0 licence. Synthetic data is created by the team and owned by the originator, subject to the generating model’s terms of use. Recorded meetings are stored in encrypted storage in the team’s AWS account and kept on team laptops only while needed for development; only the parties to this contract, and the instructor and teaching assistants for grading, can access them, as set out in the NDA. LLM and transcription providers are used with settings that prevent them from keeping or training on our inputs wherever available. Jithin Veeragandham is the data steward.

**Retention.** Raw audio is deleted once speaker labels have been added after the meeting. *Change from the proposal:* the proposal deleted raw audio as soon as it was transcribed; because speaker labels are now added after the call (Section 2), audio is kept until that step finishes and is then deleted. All other confidential material is deleted by December 31, 2026, as set out in the NDA (Section 5). If a participant asks to be removed earlier, their utterances and attributions are removed and the affected summaries and embeddings are regenerated.

**Known gaps** (from the AMI datasheet). About two-thirds of AMI meetings are role play, recorded in person with a headset per speaker, which is cleaner audio than a browser call. AMI never assigns a task to someone absent and names owners only by role. 42 speakers, about 23% of transcribed words, have no native-language label, and some speaker groups are small, so group results for them are fragile. 9 meetings have no action sentences and are left out of action-item scoring.

### 4. Evaluation

All scores are reported on AMI’s predefined evaluation meetings, which are not used for prompt tuning; prompts are tuned only on AMI’s development meetings. Results are reported separately for native and non-native English speakers and for tasks assigned to attendees versus absent owners. The originator has accepted the targets below.

| Metric | How it is measured | Target |
|---|---|---|
| Action item and decision F1 | Precision, recall, and F1 against AMI’s human-written summaries; an LLM judge decides whether two items match | F1 of at least 0.70 for each |
| LLM judge agreement | Judge compared with team hand labels | At least 80% agreement |
| Word error rate | Whisper on AMI headset audio; published baseline about 17% (Srivastav et al., 2025) | 19% or lower |
| Summary quality | BERTScore (baseline 64.98, Golia & Kalita, 2023) and ROUGE-1 (baseline 39.76 for GPT-4, Laskar et al., 2023) on final summaries | At or above both baselines |
| Fairness across groups | Gap in action-item F1 between native and non-native speakers | 5 points or less |

### 5. Deliverables and timeline

**The team hands over by the Week 13 showcase:** (1) a working LiveMinutes system that produces a rolling summary, decisions, and action items with owners and evidence links during a meeting, and answers to participants’ questions drawn from past meetings; (2) the end-of-meeting review step, with absent-owner tasks held as pending; (3) the knowledge graph storing only approved records, and keyword search across past meetings; (4) the source code, prompts, graph schema, and setup instructions; and (5) the evaluation results on AMI, reported by speaker group, with the datasheet.

| Date | Milestone |
|---|---|
| Oct 20 (Week 6) | Interaction Walkthrough: storyboards for each AI feature in Section 2 |
| Oct 27 (Week 7) | Midpoint Design Review |
| Nov 3 (Week 8) | Pipeline skeleton connecting speech, model, and graph |
| Nov 10 (Week 9) | Ethics and impact milestone |
| Nov 17 (Week 10) | Minimum working system: end-to-end run on a recorded AMI meeting, including review |
| Weeks 11 and 12 | Live audio, keyword search screen, and prompt and retrieval tuning on development meetings |
| Dec 8 (Week 13) | Final Showcase |
| Dec 15 (Week 14) | Final report and impact assessment |

### 6. Out of scope

- **Live speaker diarization.** Speakers are not labeled during the call; labels are added after the meeting (Section 2). *Changed from the proposal after discussion with the originator and evaluating the options.*
- **Large-scale testing on real meetings, or a production product.** Our own recordings are limited to team meetings and willing classmates, so live results are a demo of a working prototype; scored results come from AMI and synthetic meetings.
- **Training or fine-tuning models.** The system uses pretrained models only, and no participant meeting is used for training.
- **Using the minutes to evaluate or monitor employees** (ruled out in proposal Appendix C).

### 7. Acceptance criteria

Each criterion is checked by the originator at the Week 13 showcase, on meetings and items the originator picks.

- **AC1. Evidence for every item.** On AMI evaluation meetings, every action item shows a task, an owner or “owner pending” or “owner unclear”, and an evidence line with its timestamp. *Check:* the originator opens items of their choice; each one opens the matching transcript lines.
- **AC2. Absent owners stay pending.** In synthetic meetings where a task is given to someone absent, the task appears as *assigned in their absence* and pending. *Check:* the originator opens the next meeting’s context; the task is not shown as confirmed until that person accepts it.
- **AC3. Summaries and decisions are traceable.** On an AMI evaluation meeting, every summary sentence and decision links to its source. *Check:* the originator opens sentences of their choice and confirms the lines support them.
- **AC4. The memory gate holds.** The originator approves one proposed item and rejects another. *Check:* a search returns the approved item as confirmed and does not return the rejected one; unreviewed items appear only as provisional.
- **AC5. Questions and search stay within the user’s meetings.** The originator asks a question about an earlier meeting and types a keyword of their choice. *Check:* the answer and every search result show their meeting, date, and transcript lines, and none come from a meeting the user did not attend.
- **AC6. Corrections are logged.** The originator edits the owner of an item at review. *Check:* the record shows the new owner, and the correction log shows the old value, the new value, who changed it, and when.
- **AC7. Consent gate.** In a live demo, recording does not start until every participant accepts in the chat. *Check:* a participant who declines stops the recording, and a late joiner is prompted before their audio is used.
- **AC8. Evaluation results.** The team shows the results table for AMI’s evaluation meetings. *Check:* every metric in Section 4 is reported, split by speaker group and by attendee versus absent owner, next to its target.

### 8. Scoping conditions

When LiveMinutes was picked, the selection sheet marked it Medium risk and gave us this condition: *“Evaluate on AMI corpus; live tests only with consenting participants”*. We agree to both parts as terms of this contract. For the first part, every result we score and report comes from AMI’s evaluation meetings (Section 4). For the second, we only run live sessions with our own team and classmates who agree to it, and LiveMinutes won’t start recording until every person in the call has accepted (Section 3 and AC7).
