# Manual check: Gemini's AMI false positives

**Checked by Aatmaj** (2026-12-06), n = 15 items from 11 meetings: 10 real tasks missing from the gold, 1 duplicate of a gold task, 4 not real tasks. So 11 of the 15 counted false positives were correct predictions. 3 of the real tasks are "write the minutes" items (ES2014a, ES2014b, TS3003a): AMI's annotators didn't list them in these meetings, though they list a minutes task in 8 other meetings (8 of 284 AMI action sentences).

- **What:** 15 of the 59 Gemini action items on AMI eval that the automatic matching counted as false positives (no gold item at cosine 0.70 or more, one to one), over 5 seeds (42, 43, 44, 45, 46) and 11 of 20 meetings.
- **How they were picked:** `6_evaluation/action_items/manual_check.py`, numpy `default_rng(0)`. The meetings with a false positive are shuffled and each gives one item, picked at random. Only 11 meetings have one, so the round starts again for the last 4: no meeting gives a second item before every meeting gave one, and an item that is the same task as one already picked from its meeting (cosine 0.85 or more) is skipped.
- **Runs:** 20261206T181950Z_llm_seed42_ami_eval, 20261206T181954Z_llm_seed43_ami_eval, 20261206T181956Z_llm_seed44_ami_eval, 20261206T181957Z_llm_seed45_ami_eval, 20261206T181959Z_llm_seed46_ami_eval
- **Transcript lines:** the LLM gives no line numbers, so each item shows the lines around the transcript line most similar to its task. That search can land on the wrong place.
- **Labels:**
  - *real task missing from the gold*: someone in the meeting took on or was given this task, and no gold item covers it;
  - *duplicate of a gold task*: it is a gold task (a paraphrase, or half of a two-task gold sentence) that the matching missed, or that another item already matched;
  - *not a real task*: nobody took it on (a discussion point, a decision, something done in the meeting, or made up).
  - A to-do the group states for after the meeting ("that's something we have to find out") was counted as a real task even without one owner: the AMI gold has such items too ("The team members will look at the corporate website").
- **Suggested labels:** 10 real task missing from the gold, 1 duplicate of a gold task, 4 not a real task. Aatmaj's labels agree on 15 of 15.

| # | Meeting | Seed | Model task | Closest gold task (similarity) | Suggested label | Aatmaj's label |
|---|---|---|---|---|---|---|
| 1 | ES2004b | 43 | Look into the company logo and things associated with the company to try to incorporate them into the product design | "The Marketing Expert will research consumers' opinions on instruction manuals." (0.63) | real task missing from the gold | real task missing from the gold |
| 2 | ES2004b | 44 | Come up with five or six designs to choose from | "The Marketing Expert will research consumers' opinions on instruction manuals." (0.58) | not a real task | not a real task |
| 3 | ES2004c | 45 | Check the financial feasibility of incorporating the new speech recognition feature | none (no gold in this meeting) | real task missing from the gold | real task missing from the gold |
| 4 | ES2014a | 45 | Write up and distribute the meeting minutes for the next meeting | "The Industrial Deigner will prepare the working design." (0.59) | real task missing from the gold | real task missing from the gold |
| 5 | ES2014b | 44 | Write the minutes of the meeting. | "All participants will continue working on the remote functions." (0.53) | real task missing from the gold | real task missing from the gold |
| 6 | ES2014c | 42 | Look into whether speech recognition requires an advanced circuit board | "The User Interface Designer and the Industrial Designer will construct the prototype." (0.50) | real task missing from the gold | real task missing from the gold |
| 7 | ES2014c | 43 | Find out how much speech recognition costs | "The User Interface Designer and the Industrial Designer will construct the prototype." (0.43) | real task missing from the gold | real task missing from the gold |
| 8 | IS1009a | 46 | Test out the whiteboard for tool training | "The marketing manager will look for user requirement specifications such as friendliness" (0.63) | not a real task | not a real task |
| 9 | IS1009c | 44 | Come up with the look and feel design | "The industrial designer will come up with a user interface design." (0.79) | duplicate of a gold task | duplicate of a gold task |
| 10 | IS1009c | 45 | Research how expensive speech recognition is | "The industrial designer will come up with a user interface design." (0.57) | real task missing from the gold | real task missing from the gold |
| 11 | TS3003a | 45 | Find out if infrared functionality will exceed the production costs | "The team members will work on their individual projects" (0.54) | real task missing from the gold | real task missing from the gold |
| 12 | TS3003a | 46 | Put the minutes from this meeting in the project folder | "The team members will work on their individual projects" (0.64) | real task missing from the gold | real task missing from the gold |
| 13 | TS3003b | 46 | Look into touchscreen robustness and scratching issues | "The user interface designer will work on the user interface concept and trend-watching" (0.65) | not a real task | not a real task |
| 14 | TS3003c | 45 | Ask the manufacturing department about pricing information for voice recognition. | "The team members will look at the corporate website." (0.67) | real task missing from the gold | real task missing from the gold |
| 15 | TS3007c | 44 | Draw the remote control design in three dimensions | "The industrial designer and user interface designer will work together on a prototype, using the SMARTboard.  The marketing expert will work on the product evaluation." (0.61) | not a real task | not a real task |

## The items

### 1. ES2004b (seed 43)

- **Model task:** Look into the company logo and things associated with the company to try to incorporate them into the product design (owner: User Interface Designer)
- **Closest gold task:** "The Marketing Expert will research consumers' opinions on instruction manuals.", similarity 0.630 (a match needs 0.70); that gold item was not matched in this seed
- **Suggested label:** real task missing from the gold. The Project Manager asks "Can you look into the company logo?" and explains what for (33:46-34:23). The gold has only the Marketing Expert's research.
- **Aatmaj's label:** real task missing from the gold

Transcript around the line most similar to the task (0.892, marked >>):

```
    33:44 Project Manager          Okay.
    33:44 User Interface Designer  I wouldn't say exactly semi-circular but yeah smooth.
    33:46 Project Manager          Can you look into the company logo?
>>  33:51 Project Manager          Um, things that are associated with the company in view to trying to incorporate that into the design of the product.
    34:00 User Interface Designer  Current.
    34:00 Project Manager          I mean for example, if it was a C_ or something like that, you could have it in a vague C_ shape that opens up kind of like a shell, or something,
    34:11 User Interface Designer  Mm-hmm. Mm-hmm.
```

### 2. ES2004b (seed 44)

- **Model task:** Come up with five or six designs to choose from (owner: User Interface Designer)
- **Closest gold task:** "The Marketing Expert will research consumers' opinions on instruction manuals.", similarity 0.581 (a match needs 0.70); that gold item was not matched in this seed
- **Suggested label:** not a real task. Borderline. A design idea from the User Interface Designer ("maybe we could come at some say five, six designs and then choose", 35:54) that gets "okay"s; nobody takes on making them.
- **Aatmaj's label:** not a real task

Transcript around the line most similar to the task (0.830, marked >>):

```
    36:00 Project Manager          Okay.
    36:01 Marketing Expert         Okay.
    36:02 Project Manager          Okay.
>>  36:02 User Interface Designer  But we can like think of five, six designs.
    36:07 Marketing Expert         Can I just quickly um go over the new project requirements so that I haven't missed anything.
    36:08 Project Manager          Sure.
    36:11 Marketing Expert         So it's no teletext,
```

### 3. ES2004c (seed 45)

- **Model task:** Check the financial feasibility of incorporating the new speech recognition feature (owner: User Interface Designer)
- **Closest gold task:** none, this meeting has no gold action item
- **Suggested label:** real task missing from the gold. A to-do for the team: "We have to check into the financial feasibility" (27:55), "we just need to check on the cost" (36:34), "we'll find out more about cost afterwards" (38:06). This meeting has no gold action item at all.
- **Aatmaj's label:** real task missing from the gold

Transcript around the line most similar to the task (0.756, marked >>):

```
    30:11 Industrial Designer      Yeah.
    30:13 Project Manager          Um, that means that there's no function for li the port,
    30:19 Industrial Designer      Mm.
>>  30:21 Project Manager          so we could incorporate voice recognition for the finding it.
    30:24 Project Manager          It's a bi i it's like a g it's a gadget, it's a
    30:27 Industrial Designer      Yeah it is it is qui it's quite a cool feature to have
    30:28 Project Manager          selling point.
```

### 4. ES2014a (seed 45)

- **Model task:** Write up and distribute the meeting minutes for the next meeting (owner: Project Manager) (due: in half an hour)
- **Closest gold task:** "The Industrial Deigner will prepare the working design.", similarity 0.591 (a match needs 0.70); that gold item was not matched in this seed
- **All gold tasks of this meeting:** "The Industrial Deigner will prepare the working design." / "The User Interface Designer will research technical functions." / "The Marketing Expert will prepare the user requirement specification."
- **Suggested label:** real task missing from the gold. The Project Manager: "I'll try and write up some minutes of uh this meeting to uh to give it to you for the next meeting" (18:10) and "I'll do minutes" (18:59). All 5 seeds list it.
- **Aatmaj's label:** real task missing from the gold

Transcript around the line most similar to the task (0.840, marked >>):

```
    16:14 Project Manager          Okay.
    16:15 Project Manager          Um well we've got five minutes before the end of the meeting.
    16:18 Project Manager          So uh we have to uh start winding up.
>>  16:26 Project Manager          Next meeting in thirty minutes.
    16:28 Industrial Designer      'Kay.
    16:29 Marketing Expert         Okay.
    16:38 Project Manager          Come on,
```

### 5. ES2014b (seed 44)

- **Model task:** Write the minutes of the meeting. (owner: Project Manager)
- **Closest gold task:** "All participants will continue working on the remote functions.", similarity 0.530 (a match needs 0.70); that gold item was not matched in this seed
- **Suggested label:** real task missing from the gold. The Project Manager: "Right so I'll do the minutes of uh this meeting." (38:20)
- **Aatmaj's label:** real task missing from the gold

Transcript around the line most similar to the task (0.826, marked >>):

```
    38:19 Project Manager          Okay.
    38:19 Marketing Expert         Okay.
    38:20 User Interface Designer  Right.
>>  38:20 Project Manager          Right so I'll do the minutes of uh this meeting.
    38:20 Marketing Expert         Right.
    38:24 Project Manager          And we'll meet back at I'm not sure.
    38:29 Project Manager          Um forty minutes, I believe is the time.
```

### 6. ES2014c (seed 42)

- **Model task:** Look into whether speech recognition requires an advanced circuit board (owner: Industrial Designer)
- **Closest gold task:** "The User Interface Designer and the Industrial Designer will construct the prototype.", similarity 0.497 (a match needs 0.70); that gold item was not matched in this seed
- **Suggested label:** real task missing from the gold. The Industrial Designer: "if we're gonna have the speech recognition, we'd have to probably get an advanced one. I'm guessing. Uh but I don't know, so that is something I'll have to look into." (8:57-9:04)
- **Aatmaj's label:** real task missing from the gold

Transcript around the line most similar to the task (0.858, marked >>):

```
    14:05 Industrial Designer      and then that powers it up to use it.
    14:06 Project Manager          Okay.
    14:07 Marketing Expert         Yeah.
>>  14:10 Project Manager          Are we going for speech recognition?
    14:11 Project Manager          No?
    14:14 User Interface Designer  Um I think it would be helpful to find it,
    14:21 User Interface Designer  Yeah, I think so.
```

### 7. ES2014c (seed 43)

- **Model task:** Find out how much speech recognition costs (owner: Industrial Designer)
- **Closest gold task:** "The User Interface Designer and the Industrial Designer will construct the prototype.", similarity 0.428 (a match needs 0.70); that gold item was not matched in this seed
- **Suggested label:** real task missing from the gold. Borderline. The same commitment as item 6 (9:04), worded as a price: the speech unit "would be an extra cost" (7:41), but what the Industrial Designer promised to look into is the circuit board.
- **Aatmaj's label:** real task missing from the gold

Transcript around the line most similar to the task (0.808, marked >>):

```
    14:05 Industrial Designer      and then that powers it up to use it.
    14:06 Project Manager          Okay.
    14:07 Marketing Expert         Yeah.
>>  14:10 Project Manager          Are we going for speech recognition?
    14:11 Project Manager          No?
    14:14 User Interface Designer  Um I think it would be helpful to find it,
    14:21 User Interface Designer  Yeah, I think so.
```

### 8. IS1009a (seed 46)

- **Model task:** Test out the whiteboard for tool training (owner: Eileen)
- **Closest gold task:** "The marketing manager will look for user requirement specifications such as friendliness", similarity 0.633 (a match needs 0.70); that gold item was not matched in this seed
- **All gold tasks of this meeting:** "The industrial designer will work on the working design and technical function." / "The interface specialist will do the working design and functional design." / "The marketing manager will look for user requirement specifications such as friendliness"
- **Suggested label:** not a real task. The agenda's tool training, done in this meeting: "try out the white board, participant can draw their favourite animal" (4:20), and the Marketing Expert draws a cat (4:52).
- **Aatmaj's label:** not a real task

Transcript around the line most similar to the task (0.871, marked >>):

```
     3:56 Marketing Expert         Functional, conception and detailed.
     4:12 Marketing Expert         After we've finished the remote control we'll get to that.
     4:17 Project Manager          All right?
>>   4:20 Project Manager          Then, tool training try out the white board,
     4:22 Project Manager          participant can draw their favourite animal.
     4:24 Project Manager          Does anybody want to go and see how the white board works?
     4:28 Project Manager          So that in case we have to, in the next meeting, present something on the white board.
```

### 9. IS1009c (seed 44)

- **Model task:** Come up with the look and feel design (due: in thirty minutes)
- **Closest gold task:** "The industrial designer will come up with a user interface design.", similarity 0.792 (a match needs 0.70); that gold item was matched to another item of this seed: "Come up with the user interface design" (0.980)
- **All gold tasks of this meeting:** "The marketing expert will do the product evaluation." / "The industrial designer and interface specialist will work together on a prototype using modeling clay." / "The industrial designer will come up with a user interface design." / "Their coaches will send specific instructions and answer questions."
- **Suggested label:** duplicate of a gold task. Unsure. The Project Manager lists the individual actions (28:42): "the look and feel design" (no owner said), the User Interface Designer's user interface design, and the product evaluation. The gold's "The industrial designer will come up with a user interface design" mixes the first two, and this seed's "Come up with the user interface design" already took it (0.98). If that gold item means only the User Interface Designer's task, this is a real task missing from the gold.
- **Aatmaj's label:** duplicate of a gold task

Transcript around the line most similar to the task (0.930, marked >>):

```
    28:27 User Interface Designer  Yes.
    28:31 Project Manager          Okay. Uh our next meeting will be in thirty minutes,
    28:42 Project Manager          this is the individual actions to be taken until then,
>>  28:45 Project Manager          to have the look and feel design,
    28:48 Project Manager          and uh the U_I_D_ is supposed to uh come up with the user interface design,
    28:57 Industrial Designer      Mm-hmm.
    28:58 Project Manager          and the marketing expert with the product evaluation.
```

### 10. IS1009c (seed 45)

- **Model task:** Research how expensive speech recognition is (owner: Industrial Designer)
- **Closest gold task:** "The industrial designer will come up with a user interface design.", similarity 0.574 (a match needs 0.70); that gold item was matched to another item of this seed: "Come up with the user interface design" (0.980)
- **All gold tasks of this meeting:** "The marketing expert will do the product evaluation." / "The industrial designer and interface specialist will work together on a prototype using modeling clay." / "The industrial designer will come up with a user interface design." / "Their coaches will send specific instructions and answer questions."
- **Suggested label:** real task missing from the gold. The Marketing Expert: "why don't we put down speech recognition if possible pending some more research from our industrial engineer on how expensive that is" (28:20); the Industrial Designer agrees.
- **Aatmaj's label:** real task missing from the gold

Transcript around the line most similar to the task (0.773, marked >>):

```
    25:48 User Interface Designer  I would like to include this feature which is called as voice recogniser.
    25:52 Marketing Expert         Okay.
    25:54 Industrial Designer      Mm-hmm.
>>  25:56 Marketing Expert         So speech recognition is most important as far as you're concerned?
    25:59 Industrial Designer      Yeah, but w
    25:59 User Interface Designer  This could be uh one feature which could be sellable.
    26:02 Marketing Expert         Yeah h that could that could that could be our star feature.
```

### 11. TS3003a (seed 45)

- **Model task:** Find out if infrared functionality will exceed the production costs
- **Closest gold task:** "The team members will work on their individual projects", similarity 0.539 (a match needs 0.70); that gold item was not matched in this seed
- **Suggested label:** real task missing from the gold. A to-do for the team, no owner: "I don't know if that will exceed the production costs. So that uh that's something we have to find out, I think." (Project Manager, 22:34-22:37)
- **Aatmaj's label:** real task missing from the gold

Transcript around the line most similar to the task (0.741, marked >>):

```
    22:22 Project Manager          we've we want different functions
    22:26 Marketing Expert         Yeah.
    22:26 Project Manager          uh and we can maybe see if we can do something with the infra-red.
>>  22:34 Project Manager          But I don't know if that will exceed the production costs.
    22:37 Project Manager          So that uh that's something we have to find out, I think.
    22:37 User Interface Designer  Mm.
    22:40 Marketing Expert         Yeah.
```

### 12. TS3003a (seed 46)

- **Model task:** Put the minutes from this meeting in the project folder (owner: Project Manager)
- **Closest gold task:** "The team members will work on their individual projects", similarity 0.640 (a match needs 0.70); that gold item was not matched in this seed
- **Suggested label:** real task missing from the gold. The Project Manager: "then I'll put the minutes from this meeting in the project folder" (24:04). All 5 seeds list it.
- **Aatmaj's label:** real task missing from the gold

Transcript around the line most similar to the task (0.932, marked >>):

```
    23:58 Marketing Expert         Um. Nope, don't think so.
    24:02 Project Manager          No?
    24:03 Project Manager          Okay,
>>  24:04 Project Manager          then I'll put the minutes from this meeting in the project folder,
    24:09 Project Manager          and then we can all work.
    24:13 Marketing Expert         Okay.
    24:15 Marketing Expert         Aye sir.
```

### 13. TS3003b (seed 46)

- **Model task:** Look into touchscreen robustness and scratching issues
- **Closest gold task:** "The user interface designer will work on the user interface concept and trend-watching", similarity 0.645 (a match needs 0.70); that gold item was not matched in this seed
- **All gold tasks of this meeting:** "The industrial designer will work on the components concept." / "The user interface designer will work on the user interface concept and trend-watching"
- **Suggested label:** not a real task. Borderline. A touchscreen "wouldn't be very robust ... you can get scratches on it" (Industrial Designer, 14:49) and "We would have to look into that" (Marketing Expert, 14:57), but the Project Manager moves on and nobody takes it on.
- **Aatmaj's label:** not a real task

Transcript around the line most similar to the task (0.791, marked >>):

```
    14:02 User Interface Designer  N I I don't think so.
    14:02 Project Manager          Yeah.
    14:04 User Interface Designer  Uh you got uh quite a cheap uh touchscreen. S um it's uh not uh in colour or something.
>>  14:07 Project Manager          Touchscreen.
    14:10 User Interface Designer  Uh it's just uh um one colo Uh
    14:15 User Interface Designer  yeah.
    14:17 User Interface Designer  Uh I seen uh w uh something on the internet uh not today but uh a few uh weeks ago.
```

### 14. TS3003c (seed 45)

- **Model task:** Ask the manufacturing department about pricing information for voice recognition. (owner: Industrial Designer)
- **Closest gold task:** "The team members will look at the corporate website.", similarity 0.671 (a match needs 0.70); that gold item was not matched in this seed
- **All gold tasks of this meeting:** "The team members will look at the corporate website." / "The user interface designer will continue with what he has been working on." / "The industrial designer and user interface designer will work together"
- **Suggested label:** real task missing from the gold. The Industrial Designer: "I don't have any information on pricing. So I'll have to ask the manufacturing department." (18:51-18:54)
- **Aatmaj's label:** real task missing from the gold

Transcript around the line most similar to the task (0.827, marked >>):

```
    18:37 User Interface Designer  Yeah.
    18:42 User Interface Designer  Uh.
    18:43 Project Manager          That's safe.
>>  18:43 Marketing Expert         I'm wondering um what will the voice recognition mean for the production price?
    18:50 Project Manager          Yeah. That's a good point.
    18:51 Industrial Designer      Mm I don't have any information on pricing.
    18:54 Industrial Designer      So I'll have to ask the manufacturing department.
```

### 15. TS3007c (seed 44)

- **Model task:** Draw the remote control design in three dimensions (owner: Industrial Designer)
- **Closest gold task:** "The industrial designer and user interface designer will work together on a prototype, using the SMARTboard.  The marketing expert will work on the product evaluation.", similarity 0.607 (a match needs 0.70); that gold item was matched to another item of this seed: "Work together on a prototype and draw it on the SMARTboard" (0.834)
- **Suggested label:** not a real task. Done in the meeting: "are you going to draw it?" / "You want me to draw in three-D?" (7:20) during the Industrial Designer's presentation, and he draws it then (7:51). The later prototype drawing on the SMARTboard is a gold item, already matched in this seed.
- **Aatmaj's label:** not a real task

Transcript around the line most similar to the task (0.712, marked >>):

```
    15:48 Project Manager          Yeah.
    15:48 Marketing Expert         So, that this doesn't apply.
    15:52 Marketing Expert         'Kay, the third.
>>  15:54 Marketing Expert         Uh, there're some overall thoughts about new remote controls.
    15:57 Marketing Expert         They have to look fancy.
    16:00 Marketing Expert         Um, they should be technological in innovative.
    16:05 Marketing Expert         That means uh there have to be fancy things in.
```
