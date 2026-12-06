"""Write manual_check_AMI.md: Gemini's AMI eval action items that counted as false positives, for a person to label.

    .venv/bin/python 6_evaluation/action_items/manual_check.py          # 15 items, numpy default_rng(0)

A false positive is a predicted item the matching left unmatched (section 3 of docs/ACTION_ITEMS.md: bge-small,
cosine >= 0.70, one to one). The items come from the latest logged LLM run of each seed (results_log.jsonl), so they
are exactly the scored ones.

Sampling: the AMI eval meetings with at least one false positive in any seed are shuffled, and each gives one false
positive, picked at random among that meeting's (all seeds). With fewer such meetings than N, the round starts again,
so a meeting gives a second item only after every meeting gave one. An item too close to one already picked from its
meeting (cosine SAME or more: the same task worded by another seed) is skipped.

The LLM gives no transcript lines. The lines shown are the ones around the transcript line most similar to the task
(the same embedder), so they can be the wrong place; the label should come from the meeting, not from these lines.

SUGGESTED holds a first reading of each item. CHECKED holds Aatmaj's labels, from his own reading of each meeting:
only those make this a human check.
"""
import argparse
import os
import re
import sys

import numpy as np

HERE = os.path.dirname(os.path.abspath(__file__))
REPO = os.path.dirname(os.path.dirname(HERE))
for folder in ["3_action_items", "6_evaluation/action_items", "5_data/ami"]:
    sys.path.insert(0, os.path.join(REPO, folder))
import data  # noqa: E402
import metrics  # noqa: E402
import report  # noqa: E402
import score  # noqa: E402
import settings  # noqa: E402
from common.device import pick_device  # noqa: E402

OUT = os.path.join(HERE, "manual_check_AMI.md")
LABELS = ("real task missing from the gold", "duplicate of a gold task", "not a real task")
AROUND = 3   # transcript lines shown before and after the most similar line
SAME = 0.85  # cosine at which two items of one meeting are the same task (seeds word it differently)

# (meeting, seed, model task) -> (suggested label, why). A first reading of the transcript, not a human check.
# A to-do the group states for after the meeting ("that's something we have to find out") counts as a real task even
# without one owner: the AMI gold has such items too ("The team members will look at the corporate website").
REAL, DUPLICATE, NOT_REAL = LABELS
SUGGESTED = {
    ("ES2004b", 43, "Look into the company logo and things associated with the company to try to incorporate them "
                    "into the product design"):
        (REAL, "The Project Manager asks \"Can you look into the company logo?\" and explains what for (33:46-34:23). "
               "The gold has only the Marketing Expert's research."),
    ("ES2004b", 44, "Come up with five or six designs to choose from"):
        (NOT_REAL, "Borderline. A design idea from the User Interface Designer (\"maybe we could come at some say "
                   "five, six designs and then choose\", 35:54) that gets \"okay\"s; nobody takes on making them."),
    ("ES2004c", 45, "Check the financial feasibility of incorporating the new speech recognition feature"):
        (REAL, "A to-do for the team: \"We have to check into the financial feasibility\" (27:55), \"we just need to "
               "check on the cost\" (36:34), \"we'll find out more about cost afterwards\" (38:06). This meeting has "
               "no gold action item at all."),
    ("ES2014a", 45, "Write up and distribute the meeting minutes for the next meeting"):
        (REAL, "The Project Manager: \"I'll try and write up some minutes of uh this meeting to uh to give it to you "
               "for the next meeting\" (18:10) and \"I'll do minutes\" (18:59). All 5 seeds list it."),
    ("ES2014b", 44, "Write the minutes of the meeting."):
        (REAL, "The Project Manager: \"Right so I'll do the minutes of uh this meeting.\" (38:20)"),
    ("ES2014c", 42, "Look into whether speech recognition requires an advanced circuit board"):
        (REAL, "The Industrial Designer: \"if we're gonna have the speech recognition, we'd have to probably get an "
               "advanced one. I'm guessing. Uh but I don't know, so that is something I'll have to look into.\" "
               "(8:57-9:04)"),
    ("ES2014c", 43, "Find out how much speech recognition costs"):
        (REAL, "Borderline. The same commitment as item 6 (9:04), worded as a price: the speech unit \"would be an "
               "extra cost\" (7:41), but what the Industrial Designer promised to look into is the circuit board."),
    ("IS1009a", 46, "Test out the whiteboard for tool training"):
        (NOT_REAL, "The agenda's tool training, done in this meeting: \"try out the white board, participant can draw "
                   "their favourite animal\" (4:20), and the Marketing Expert draws a cat (4:52)."),
    ("IS1009c", 44, "Come up with the look and feel design"):
        (DUPLICATE, "Unsure. The Project Manager lists the individual actions (28:42): \"the look and feel design\" "
                    "(no owner said), the User Interface Designer's user interface design, and the product evaluation. "
                    "The gold's \"The industrial designer will come up with a user interface design\" mixes the first "
                    "two, and this seed's \"Come up with the user interface design\" already took it (0.98). If that "
                    "gold item means only the User Interface Designer's task, this is a real task missing from the "
                    "gold."),
    ("IS1009c", 45, "Research how expensive speech recognition is"):
        (REAL, "The Marketing Expert: \"why don't we put down speech recognition if possible pending some more "
               "research from our industrial engineer on how expensive that is\" (28:20); the Industrial Designer "
               "agrees."),
    ("TS3003a", 45, "Find out if infrared functionality will exceed the production costs"):
        (REAL, "A to-do for the team, no owner: \"I don't know if that will exceed the production costs. So that uh "
               "that's something we have to find out, I think.\" (Project Manager, 22:34-22:37)"),
    ("TS3003a", 46, "Put the minutes from this meeting in the project folder"):
        (REAL, "The Project Manager: \"then I'll put the minutes from this meeting in the project folder\" (24:04). "
               "All 5 seeds list it."),
    ("TS3003b", 46, "Look into touchscreen robustness and scratching issues"):
        (NOT_REAL, "Borderline. A touchscreen \"wouldn't be very robust ... you can get scratches on it\" (Industrial "
                   "Designer, 14:49) and \"We would have to look into that\" (Marketing Expert, 14:57), but the "
                   "Project Manager moves on and nobody takes it on."),
    ("TS3003c", 45, "Ask the manufacturing department about pricing information for voice recognition."):
        (REAL, "The Industrial Designer: \"I don't have any information on pricing. So I'll have to ask the "
               "manufacturing department.\" (18:51-18:54)"),
    ("TS3007c", 44, "Draw the remote control design in three dimensions"):
        (NOT_REAL, "Done in the meeting: \"are you going to draw it?\" / \"You want me to draw in three-D?\" (7:20) "
                   "during the Industrial Designer's presentation, and he draws it then (7:51). The later prototype "
                   "drawing on the SMARTboard is a gold item, already matched in this seed."),
}

# Aatmaj's labels: (meeting, seed) -> label. Checked by hand on 2026-12-06; the same as SUGGESTED for all 15 items.
CHECKED_BY, CHECKED_ON = "Aatmaj", "2026-12-06"
CHECKED = {
    ("ES2004b", 43): REAL, ("ES2004b", 44): NOT_REAL, ("ES2004c", 45): REAL, ("ES2014a", 45): REAL,
    ("ES2014b", 44): REAL, ("ES2014c", 42): REAL, ("ES2014c", 43): REAL, ("IS1009a", 46): NOT_REAL,
    ("IS1009c", 44): DUPLICATE, ("IS1009c", 45): REAL, ("TS3003a", 45): REAL, ("TS3003a", 46): REAL,
    ("TS3003b", 46): NOT_REAL, ("TS3003c", 45): REAL, ("TS3007c", 44): NOT_REAL,
}
# Minutes tasks: the AMI gold lists one in 8 meetings (ES2008a, ES2008b, ES2009b, TS3006b, TS3008a, TS3008b,
# TS3008c, TS3011b: 8 of its 284 action sentences), but not in the meetings below where Gemini found one.
MINUTES = re.compile(r"\bminutes\b", re.I)


def false_positives(meetings, runs, embed, threshold):
    """{meeting id: [(seed, item, matched pairs of that seed)]} for every unmatched prediction."""
    out = {}
    for seed, run in sorted(runs.items()):
        preds = score.load_predictions(os.path.join(REPO, run["predictions_file"]))
        for m in meetings:
            items = preds.get(m.id, [])
            c = metrics.score_meeting(m, items, embed, threshold)
            used = {i for i, _, _ in c.pairs}
            for i, item in enumerate(items):
                if i not in used:
                    out.setdefault(m.id, []).append((seed, item, [(items[p]["text"], j, s) for p, j, s in c.pairs]))
    return out


def sample(fps, n, embed, seed=0):
    """n false positives spread over the meetings (see the top of this file)."""
    rng = np.random.default_rng(seed)
    mids = sorted(fps)
    rng.shuffle(mids)
    order = {mid: [int(i) for i in rng.permutation(len(fps[mid]))] for mid in mids}
    out, picked = [], {mid: [] for mid in mids}
    while len(out) < n and any(order.values()):
        for mid in mids:
            while len(out) < n and order[mid]:
                fp = fps[mid][order[mid].pop(0)]
                texts = [x[1]["text"] for x in picked[mid]]
                if texts and metrics.similarity(embed, [fp[1]["text"]], texts).max() >= SAME:
                    continue                      # the same task as one already picked here
                picked[mid].append(fp)
                out.append((mid, fp))
                break
    return sorted(out, key=lambda x: (x[0], x[1][0]))


def clock(seconds):
    return f"{int(seconds // 60)}:{int(seconds % 60):02d}"


def details(k, m, seed, item, pairs, embed):
    task, gold = item["text"], m.gold
    sim = metrics.similarity(embed, [task], [g.match_text for g in gold])[0] if gold else []
    best = int(np.argmax(sim)) if len(sim) else None
    line_sim = metrics.similarity(embed, [task], [l["text"] for l in m.lines])[0]
    at = int(np.argmax(line_sim))
    taken = {j: (text, s) for text, j, s in pairs}
    head = [f"### {k}. {m.id} (seed {seed})", "",
            f"- **Model task:** {task}" + (f" (owner: {item['owner']})" if item.get("owner") else "")
            + (f" (due: {item['due']})" if item.get("due") else "")]
    if best is None:
        head.append("- **Closest gold task:** none, this meeting has no gold action item")
    else:
        g = gold[best]
        note = (f"; that gold item was matched to another item of this seed: \"{taken[best][0]}\" ({taken[best][1]:.3f})"
                if best in taken else "; that gold item was not matched in this seed")
        head.append(f"- **Closest gold task:** \"{g.text}\", similarity {sim[best]:.3f} (a match needs 0.70){note}")
        if len(gold) > 1:
            head.append("- **All gold tasks of this meeting:** " + " / ".join(f"\"{x.text}\"" for x in gold))
    label, why = SUGGESTED.get((m.id, seed, task), ("", ""))
    if label:
        head.append(f"- **Suggested label:** {label}. {why}")
    checked = CHECKED.get((m.id, seed), "")
    if checked:
        head.append(f"- **{CHECKED_BY}'s label:** {checked}")
    head += ["", f"Transcript around the line most similar to the task ({line_sim[at]:.3f}, marked >>):", "", "```"]
    for n in range(max(0, at - AROUND), min(len(m.lines), at + AROUND + 1)):
        l = m.lines[n]
        text = l["text"] if len(l["text"]) <= 220 else l["text"][:217] + "..."
        head.append(f"{'>>' if n == at else '  '} {clock(l['start']):>6} {l['speaker'][:24]:24} {text}")
    head += ["```", ""]
    closest = f"\"{gold[best].text}\" ({sim[best]:.2f})" if best is not None else "none (no gold in this meeting)"
    return "\n".join(head), (m.id, seed, task, closest, label, checked)


def main():
    p = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    p.add_argument("--n", type=int, default=15)
    p.add_argument("--out", default=OUT)
    a = p.parse_args()
    meetings, info = data.load("ami", "eval")
    runs = report.latest_per_seed({"ami": "eval"}).get(("llm", "ami"), {})
    if not runs:
        raise SystemExit("no logged LLM run on AMI eval: run 3_action_items/llm/score_llm.py first")
    embed = metrics.Embedder(settings.MATCHING, settings.CACHE_DIR, pick_device(settings.ZEROSHOT["device"]))
    fps = false_positives(meetings, runs, embed, settings.MATCHING["threshold"])
    picked = sample(fps, a.n, embed)
    by_id = {m.id: m for m in meetings}
    blocks, rows = [], []
    for k, (mid, (seed, item, pairs)) in enumerate(picked, 1):
        block, row = details(k, by_id[mid], seed, item, pairs, embed)
        blocks.append(block)
        rows.append(row)
    total = sum(len(v) for v in fps.values())
    if all(r[5] for r in rows):
        count = {x: sum(r[5] == x for r in rows) for x in LABELS}
        minutes = [r for r in rows if r[5] == REAL and MINUTES.search(r[2])]
        top = (f"**Checked by {CHECKED_BY}** ({CHECKED_ON}), n = {len(rows)} items from {len({r[0] for r in rows})} "
               f"meetings: {count[REAL]} real tasks missing from the gold, {count[DUPLICATE]} duplicate of a gold task, "
               f"{count[NOT_REAL]} not real tasks. So {count[REAL] + count[DUPLICATE]} of the {len(rows)} counted false "
               f"positives were correct predictions. {len(minutes)} of the real tasks are \"write the minutes\" items "
               f"({', '.join(r[0] for r in minutes)}): AMI's annotators didn't list them in these meetings, though they "
               "list a minutes task in 8 other meetings (8 of 284 AMI action sentences).")
        agree = sum(r[4] == r[5] for r in rows)
        tally = (f"- **Suggested labels:** {', '.join(f'{sum(r[4] == x for r in rows)} {x}' for x in LABELS)}. "
                 f"{CHECKED_BY}'s labels agree on {agree} of {len(rows)}.")
    else:
        top = ("**Not checked by a person yet.** The \"Suggested label\" column is a first reading of each item. The "
               f"\"{CHECKED_BY}'s label\" column is empty until {CHECKED_BY} fills it in; only then can this be "
               "reported as human-checked.")
        tally = "- **Suggested, not checked:** " + ", ".join(f"{sum(r[4] == x for r in rows)} {x}" for x in LABELS) + "."
    out = [
        "# Manual check: Gemini's AMI false positives",
        "",
        top,
        "",
        f"- **What:** {a.n} of the {total} Gemini action items on AMI eval that the automatic matching counted as false "
        f"positives (no gold item at cosine 0.70 or more, one to one), over {len(runs)} seeds "
        f"({', '.join(str(s) for s in sorted(runs))}) and {len(fps)} of {len(meetings)} meetings.",
        f"- **How they were picked:** `6_evaluation/action_items/manual_check.py`, numpy `default_rng(0)`. The "
        "meetings with a false positive are shuffled and each gives one item, picked at random. "
        + (f"Only {len(fps)} meetings have one, so the round starts again for the last {a.n - len(fps)}: no meeting "
           "gives a second item before every meeting gave one, and an item that is the same task as one already "
           f"picked from its meeting (cosine {SAME} or more) is skipped." if a.n > len(fps)
           else "So every item is from a different meeting."),
        "- **Runs:** " + ", ".join(r["run_id"] for _, r in sorted(runs.items())),
        "- **Transcript lines:** the LLM gives no line numbers, so each item shows the lines around the transcript "
        "line most similar to its task. That search can land on the wrong place.",
        "- **Labels:**",
        "  - *real task missing from the gold*: someone in the meeting took on or was given this task, and no gold "
        "item covers it;",
        "  - *duplicate of a gold task*: it is a gold task (a paraphrase, or half of a two-task gold sentence) that "
        "the matching missed, or that another item already matched;",
        "  - *not a real task*: nobody took it on (a discussion point, a decision, something done in the meeting, "
        "or made up).",
        "  - A to-do the group states for after the meeting (\"that's something we have to find out\") was counted "
        "as a real task even without one owner: the AMI gold has such items too (\"The team members will look at the "
        "corporate website\").",
        tally,
        "",
        f"| # | Meeting | Seed | Model task | Closest gold task (similarity) | Suggested label | {CHECKED_BY}'s label |",
        "|---|---|---|---|---|---|---|",
    ]
    for k, (mid, seed, task, closest, label, checked) in enumerate(rows, 1):
        out.append(f"| {k} | {mid} | {seed} | {task} | {closest} | {label} | {checked} |")
    out += ["", "## The items", ""] + blocks
    with open(a.out, "w") as f:
        f.write("\n".join(out).rstrip() + "\n")
    print(f"wrote {os.path.relpath(a.out, REPO)}: {len(rows)} items from {total} false positives in {len(fps)} meetings")


if __name__ == "__main__":
    main()
