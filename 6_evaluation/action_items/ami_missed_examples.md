# AMI action items Gemini missed (false negatives)

Why Gemini's AMI recall is low (0.21 on AMI eval), from its final test runs. Nothing here changes any code or reported number. It only reads the logged runs and the transcripts.

- **Runs:** the final AMI eval runs from PR #39, with the split gold and LLM-judge matching. Gemini seeds 42 to 46: 20261208T005745Z_llm_seed42_ami_eval, 20261208T005812Z_llm_seed43_ami_eval, 20261208T005830Z_llm_seed44_ami_eval, 20261208T005843Z_llm_seed45_ami_eval, 20261208T005858Z_llm_seed46_ami_eval.
- **Gold:** 31 gold tasks in 20 meetings (3 meetings have none: ES2004c, IS1009b, IS1009d). Over 5 seeds that makes 155 gold tasks, and Gemini matched 33 of them (recall 0.21). The other **122 are misses ("seed-misses").** They come from **30 different gold tasks**: every gold task except one (ES2014d, found in all 5 seeds). **19 of the 30 were missed in all 5 seeds.**
- **What counts as missed:** exactly what the final scoring counts (`unmatched_gold` in each run record). No judge calls were made for this file.
- **Transcript lines:** found by reading the lines AMI links to each gold sentence (the `summlink` evidence), the end of the meeting, and a word search.
- **Reasons (one per gold task):**
  - **(a)** never said as a commitment, only implied by the meeting's role or scenario. This includes AMI experiment steps (questionnaires, emails from the coach), which are said but give nobody any work.
  - **(b)** said only as a quick list ("the working design for the ID"), with no verb and no request.
  - **(c)** Gemini did find it, but in different words, and the matching missed it.
  - **(d)** clearly said, and Gemini really skipped it.
  - If a task was found in other words in some seeds, it is (c). Otherwise the reason comes from how the task is said in the meeting. Borderline calls are marked in the full list.
- **These reasons were assigned by reading the transcripts. They are not checked by a second person.**

## Counts by reason

| Reason | Gold tasks (n = 30) | Missed in all 5 seeds (n = 19) | Seed-misses (n = 122) | ...of which Gemini listed no items for that meeting in that seed (n = 60) |
|---|---|---|---|---|
| (a) never said as a commitment | 10 | 10 | 50 | 35 |
| (b) said only as a quick list | 8 | 5 | 34 | 7 |
| (c) found, but matching missed it | 1 | 1 | 2 | 0 |
| (d) clearly said, Gemini skipped it | 11 | 3 | 36 | 18 |

For seed-misses, a (c) task counts as (c) only in the seeds where Gemini had it in other words (ES2014b: seeds 44 and 45). In its other three seeds it counts as (d).

What this says:
- **(a) and (b) are 84 of the 122 seed-misses (69%).** The task is not really in the words of the meeting, so a system that lists what people commit to won't find it. 4 of the 10 (a) tasks are only AMI experiment steps (questionnaires, coach emails). One more (TS3003d) is half that.
- **(c) is rare (2 seed-misses).** The matching is not the main reason recall is low.
- **(d), real skips, are 36 seed-misses.** Half of them (18) are seeds where Gemini returned no action items at all for the meeting.
- **Empty lists are common.** Gemini listed nothing for 50 of the 100 meeting-runs (20 meetings × 5 seeds). 60 of the 122 seed-misses are in those runs. In 35 of those 60, there was nothing clear to find (a), so an empty list is fair there.
- **The judge is generous on AMI.** 5 of the 33 matches look wrong when read (rows 6, 7 and 28 in the full list). Counting those as misses would give 127, not 122.

## Four examples

### 1. ES2014c: never said as a commitment (a)

- **Gold task:** "The User Interface Designer and the Industrial Designer will construct the prototype." Missed in **5 of 5** seeds.
- **In the meeting:** never really said. AMI links this gold sentence to no transcript line at all. The only hints are the next stage of the scenario and a general "go away and get these things sorted out":

```
28:34 Project Manager      Well you two are obviously gonna find that out fairly quickly when you move over to your kit modelling stage as to uh how much pl how much how much how pliable is Plasticine.
28:39 Industrial Designer  Yes yes.
...
37:16 Project Manager      Right, so shape of buttons simple.
37:29 Project Manager      So that's that, I guess.
37:32 Project Manager      We should now go away and get these things sorted out.
37:38 Industrial Designer  Okay.
```

- **Gemini's closest item:** "Look into the speech recognition circuit board requirements" (seed 42, Industrial Designer, cosine 0.49).
  - **Judge:** no match ("Looking into circuit board requirements is a different step/part than constructing the prototype").
  - Seeds 42, 45 and 46 also had "Find out how much speech recognition costs", a real task the gold doesn't list (manual_check_AMI.md #7). Seeds 43 and 44 listed no items.
- **Why missed:** (a). The annotator knew from the scenario that this pair builds the prototype next. Nobody says it in the meeting.

### 2. TS3003b: said only as a quick list (b)

- **Gold task:** "The user interface designer will work on the user interface concept and trend-watching." Missed in **5 of 5** seeds.
- **In the meeting:** the project manager's closing list, with no verb:

```
35:08 Project Manager  I will put the minutes in the project uh project document folder.
35:21 Project Manager  User Interface Designer the user interface concept,
35:23 Project Manager  and the trend-watching.
35:24 Project Manager  So
35:24 Project Manager  just keep in mind the things we've said about the target group, uh requirements, and the trends which are uh going on.
35:34 Project Manager  And uh specific instructions will be sent to you by uh the personal coach.
35:40 Marketing Expert  'Kay.
```

- **Gemini's closest item:** "Look into the market potential for elderly-focused products" (seed 45, Marketing Expert, cosine 0.66).
  - **Judge:** no match ("not mentioned in either of the gold tasks").
  - Gemini did list "Put the minutes in the project document folder" (seeds 43, 45 and 46). That line comes 13 seconds earlier and is said as "I will ...".
  - Seeds 42 and 44 listed no items.
- **Why missed:** (b). The "I will" line was caught and the bare role list right after it was not.
- **Same meeting, other gold task:** the gold also gives the Industrial Designer "the components concept". The list never names it (full list, #18).

### 3. ES2014b: Gemini found it in other words, the judge said no (c)

- **Gold task:** "All participants will continue working on the remote functions." Missed in **5 of 5** seeds.
- **In the meeting:**

```
36:38 Industrial Designer      Maybe if we're gonna run out of time, one of us should come up with a list of these and then get back at the next meeting just at the start and say what they're gonna be.
36:44 Project Manager          Okay.
...
38:08 User Interface Designer  I just know they're something to do with Dolby.
38:16 Industrial Designer      Well shall we look into that and just get back together.
38:19 Project Manager          Okay.
38:19 Marketing Expert         Okay.
38:20 Project Manager          Right so I'll do the minutes of uh this meeting.
```

- **Gemini's closest items:**
  - Seed 44: "Come up with a list of the button functions and present them at the start of the next meeting" (Industrial Designer, cosine 0.62). **Judge:** no match ("a specific preparation step rather than continuing work on remote functions in general").
  - Seed 45: "Look into Dolby audio functions" (cosine 0.50). **Judge:** no match ("different from working on remote functions").
  - Seed 43 had only "Add a delay to allow multiple digits for the number buttons". Seeds 42 and 46 listed no items.
- **Why missed:** (c), borderline. Gemini wrote down what was said (36:38 and 38:16), but the gold sentence is broader, so the judge said no. The old cosine matching would not have matched it either (0.62 is under 0.70).

### 4. TS3007d: clearly said, Gemini skipped it (d)

- **Gold task:** "The project manager will finish the final report." Missed in **5 of 5** seeds.
- **In the meeting:**

```
39:19 Project Manager          because uh there must be some kind of end report.
39:22 Project Manager          I am busy with the end report right now.
...
43:44 User Interface Designer  Yeah, the end conclusion.
43:46 Project Manager          that's that's what I'm gonna write b between now.
...
45:41 Project Manager          Finish meeting now.
45:44 Project Manager          I'm going to finish my end report.
45:56 Project Manager          Hereby the meeting is finished.
```

- **Gemini's closest item:** seeds 42 to 45 listed **no action items** for this 46-minute meeting. Seed 46 had "Put the end report on a storyboard" (Project Manager, cosine 0.77).
  - **Judge:** no match ("a specific design/formatting step, not finishing the report itself").
  - That step was done in the meeting ("So I I s I will uh put it on a story-board", 39:51, and the report is shown at 40:31). So the judge's call looks right.
  - The old cosine matching (0.70) would have counted it in seed 46.
- **Why missed:** (d). A plain "I'm going to" by the person who owns the task, said twice.

## All 30 missed gold tasks

"Missed" = seeds out of 5 where no Gemini item matched it. Times are mm:ss. "No items" = Gemini returned an empty action-item list for that meeting in that seed.

| # | Meeting | Gold task | Missed | Reason | Where it is said | Notes |
|---|---|---|---|---|---|---|
| 1 | ES2004a | The group will prepare for the functional design meeting to discuss the components and functions of the product. | 5/5 | a | Only the scenario: "first is the functional design, this is where we all go off and do our individual work" (2:22-2:26); "we're all gonna go off and do our individual things" (16:16) | No items in any seed |
| 2 | ES2004b | The Marketing Expert will research consumers' opinions on instruction manuals. | 5/5 | d | Marketing Expert: "What would you specifically like marketing to look at before the next meeting?" (38:14); Project Manager: "Instruction manuals, 'cause there tends to be a demonised thing" (38:27) | Borderline (b): the answer is two words. Gemini listed the company logo and "five or six designs"; no items in 3 seeds |
| 3 | ES2004d | The group will suggest to the management that speech recognition remain in the product design. | 5/5 | a | Never said as a plan. Speech recognition as an upgrade for "business class" (24:53); "We can put in our recommendations" (25:15), in general | No items in any seed |
| 4 | ES2004d | All members will fill out a final evaluation questionnaire. | 5/5 | a | Experiment step: "we've got the meeting survey and questionnaire" (35:47), "There's a final questionnaire." (35:51) | No items in any seed |
| 5 | ES2014a | The Industrial Deigner will prepare the working design. | 4/5 | b | "Okay, so we've got um the working design for I_D_." (17:45) | Found in seed 46 only, with #6 and #7 |
| 6 | ES2014a | The User Interface Designer will research technical functions. | 2/5 | b | "For U_I_D_ the technical functions design." (17:50) | Seeds 43 and 44 matched it only to "Check if the remote is supposed to be a combined device or just for television" (doubtful) |
| 7 | ES2014a | The Marketing Expert will prepare the user requirement specification. | 3/5 | b | "Marketing, the user requirement specification." (17:53) | Seed 42 matched it only to "Clarify if the remote control should be for a combined TV and video system" (doubtful) |
| 8 | ES2014b | All participants will continue working on the remote functions. | 5/5 | c | "one of us should come up with a list of these and then get back at the next meeting" (36:38); "shall we look into that and just get back together" (38:16) | Example 3. Borderline: the gold is broader than what was said |
| 9 | ES2014c | The User Interface Designer and the Industrial Designer will construct the prototype. | 5/5 | a | No linked lines; only "when you move over to your kit modelling stage" (28:34) | Example 1 |
| 10 | IS1009a | The industrial designer will work on the working design and technical function. | 5/5 | b | "So, we looking for a working design when we come back." (11:47); "you are the technical function, ... so you are the working design" (11:55-11:58), mixed up | Gemini listed only "try out the whiteboard" items (seed 45: no items) |
| 11 | IS1009a | The interface specialist will do the working design and functional design. | 5/5 | b | "So you have a working design and then a functional design." (12:00) | |
| 12 | IS1009a | The marketing manager will look for user requirement specifications such as friendliness | 5/5 | d | "And the marketing manager is coming up with some user requirement specification, like friendliness" (12:04) | Borderline (b): part of the role list, but a full sentence |
| 13 | IS1009c | The marketing expert will do the product evaluation. | 1/5 | d | "this is the individual actions to be taken until then ... and the marketing expert with the product evaluation" (28:42-28:58) | Found in 4 seeds. Seed 44 had no items, though its summary says the PM assigned the prototype |
| 14 | IS1009c | The industrial designer and interface specialist will work together on a prototype using modeling clay. | 1/5 | d | "the two of you, Jana and Francine, have to work together on a prototype using modelling clay" (29:03) | As #13 |
| 15 | IS1009c | The industrial designer will come up with a user interface design. | 1/5 | d | "the U_I_D_ is supposed to uh come up with the user interface design" (28:48) | As #13 |
| 16 | IS1009c | Their coaches will send specific instructions and answer questions. | 5/5 | a | Never said in this meeting; not work for anyone in it | Experiment step |
| 17 | TS3003a | The team members will work on their individual projects | 5/5 | a | "and then we can all work." (24:09); the scenario: "First is functional design, individual work, meetings" (4:30) | Gemini listed "Put the minutes in the project folder" in every seed (a real task the gold doesn't list, manual_check_AMI.md #12) |
| 18 | TS3003b | The industrial designer will work on the components concept. | 5/5 | a | Never said: the closing list (35:21) names only the User Interface Designer | |
| 19 | TS3003b | The user interface designer will work on the user interface concept and trend-watching | 5/5 | b | "User Interface Designer the user interface concept, and the trend-watching." (35:21-35:23) | Example 2 |
| 20 | TS3003c | The team members will look at the corporate website. | 4/5 | d | "So check out the corporate website maybe." (36:25) | Borderline (b): one hedged line in the closing list. Found in seed 45 |
| 21 | TS3003c | The user interface designer will continue with what he has been working on. | 5/5 | b | "The user interface design, it's the same story." (36:28) | |
| 22 | TS3003c | The industrial designer and user interface designer will work together | 4/5 | d | "So the Industrial Designer and User Interface Designer are going to work together on this one." (36:35) | Found in seed 43 |
| 23 | TS3003d | The project manager will prepare the final presentation, while the rest of the group will fill in a questionnaire. | 5/5 | a | The presentation is never said; the questionnaire is an experiment step: "I think you all get a questionnaire in in your room." (42:50) | No items in any seed |
| 24 | TS3007a | The Industrial Designer will work on the working design. | 3/5 | d | "the the the Industrial uh Designer has to uh look at the working design." (22:25) | Found in seeds 45 and 46; seeds 42-44 had no items |
| 25 | TS3007a | The User Interface Designer will research the technical functions. | 5/5 | b | "you are working on the technical functions," (23:28), in passing | |
| 26 | TS3007b | They will receive specific instructions for the next meeting by email. | 5/5 | a | "specific instructions for the next uh meeting you will all will receive uh at the uh the the email" (39:01), "wait for your email" (39:13): said, but gives nobody any work | Experiment step. No items in any seed |
| 27 | TS3007b | They will fill out the questionaire | 5/5 | a | "You all uh have the the questionnaire again about uh the after work." (40:41) | Experiment step |
| 28 | TS3007c | The industrial designer and user interface designer will work together on a prototype, using the SMARTboard. | 1/5 | d | "the industrial uh development uh centre and uh user interface uh will work together on a prototype. And uh will drawing it on the SMARTboard." (38:53-39:00) | Missed in seed 43 (no items). Seeds 42 and 44 matched it only to "Draw the design in 3D" (doubtful; a similar item is "not a real task" in manual_check_AMI.md #15) |
| 29 | TS3007c | The marketing expert will work on the product evaluation. | 3/5 | d | "the marketing expert will uh will uh ke he will be keeping busy with the product uh evaluation." (39:04) | Found in seeds 45 and 46 |
| 30 | TS3007d | The project manager will finish the final report. | 5/5 | d | "I'm going to finish my end report." (45:44) | Example 4 |

## Notes

- **Role lists:**
  - Gemini catches the project manager's role list when it is said as tasks. IS1009c, "this is the individual actions to be taken until then", was found in 4 of 5 seeds.
  - Gemini misses the bare lists. TS3003b's "User Interface Designer the user interface concept" was found in 0 of 5 seeds; ES2014a's list was found in 1 of 5.
  - Week 11 change 3 (a prompt line for role lists) was tried on dev and not kept: AMI dev F1 went from 0.215 to 0.207 (docs/ACTION_ITEMS.md, section 9).
- **Experiment steps are found when said as an instruction.**
  - ES2014d, the one gold task found in all 5 seeds, is "Uh, don't forget to complete final questionnaire and meeting summary." (47:56).
  - The same kind of task said as a passing remark was missed every time (#4, #23, #27).
- **The reasons are one reading.** A second reader may move the borderline ones: #2, #12 and #20 between (b) and (d), and #8 between (c) and (d). Moving all four the other way changes the task counts by at most 3 per reason.

## How to recount the misses

```bash
python3 - <<'EOF'
import glob, json, collections
missed = collections.Counter()
for p in sorted(glob.glob("6_evaluation/action_items/results/runs/20261208T005*_llm_seed4[2-6]_ami_eval.json")):
    for mid, m in json.load(open(p))["per_meeting"].items():
        for g in m["unmatched_gold"]:
            missed[(mid, g)] += 1
for (mid, g), n in sorted(missed.items()):
    print(f"{mid}  {n}/5  {g}")
EOF
```

This prints the 30 tasks, which add up to 122 seed-misses. The judge's verdicts and reasons for each Gemini item are in `results/judge_cache.jsonl`.
