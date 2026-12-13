# Integration guide: plugging the LLM summary, action items and knowledge base into the UI

For whoever merges the three parts of LiveMinutes:
- the UI with editing and Demo mode (`1_ingestion/ui/`, PR #9);
- the LLM summary and action items (Jithin);
- the knowledge base over past meetings (Ashmit).

It assumes no other context. The JSON shapes are also in [UI_CONTRACT.md](UI_CONTRACT.md); the UI itself is described in [UI.md](UI.md).

**Status:**
- **Done:** the LLM summary and action items are plugged in (branch `integrate-llm-into-ui`, which merges PR #9 and PR #11).
  - Jithin's `notes.py` runs every 30 s or 120 s (picked per meeting in Send bot), started by `bridge.main()`. `summary_source` / `actions_source` read its notes through [`ui/live_notes.py`](../1_ingestion/ui/live_notes.py) (stable ids, owners, dates, source lines). `background(bridge)` only keeps a reference to the bridge and starts the knowledge base. Details: [UI.md section 3.1](UI.md#31-live-notes-from-the-llm).
  - **Two notes engines** write the notes `summary_source` / `actions_source` read: `llm` (Gemini, the default) and `baseline` (TextRank + phrase rules, [`notes_baseline.py`](../1_ingestion/notes_baseline.py): no key, deterministic, every action item `owner_unclear`). `POST /live/api/notes-engine {"engine", "reason"}` switches them while the bridge runs ([UI.md section 3.1.1](UI.md#311-the-baseline-engine-and-the-switch)). A switch replaces the notes so far; items people touched stay frozen (section 3).
  - It follows section 3: ids stay stable, edits and approvals are frozen. The contract test includes a meeting with LLM notes.
  - Packages: `requirements.txt` section 4 is the tests, section 5 the Anthropic SDK (offline runs only; the bridge image uses Gemini, which needs no package).
- **Done:** the knowledge base (Ashmit): `ask_source`, `ask_info`, `minutes_approved`, `minutes_unapproved` and its start-up in `background()` call [`ui/knowledge.py`](../1_ingestion/ui/knowledge.py) → `4_qa/service.py` (sections 2.6 and 4; details: [QA.md 4.6-4.7](QA.md#46-in-the-meeting-app-approved-minutes-only)). It indexes approved minutes only and re-reads the approval in effect on every hook, so hooks finishing out of order can't index a withdrawn or older version. Answers carry a confidence score and citations (optional fields, [UI_CONTRACT.md](UI_CONTRACT.md#ask_sourcequestion-meeting)). `LIVEMINUTES_KB=0` turns it off.

**The short version:** you only replace functions in [`1_ingestion/ui/adapters.py`](../1_ingestion/ui/adapters.py), and add your own modules. Then you run one command that tells you whether your code fits:

```bash
.venv/bin/python -m pytest 1_ingestion/tests/test_contract.py -v
```

---

## 1. How data flows (one screen)

```
 Meet / Teams call
   │  Attendee bot (Docker) streams audio + webhooks
   ▼
 bridge.py  (1_ingestion/, Docker container "liveminutes-bridge", port 8776)
   ├─ consent gate: nothing is kept until everyone says yes in chat; anyone's "no" deletes the meeting
   ├─ audio → Groq Whisper → transcript lines → Session.lines + sessions/<meeting>/pieces.jsonl, transcript.txt
   │
   ├─ ui/  (same process)
   │    snapshot(meeting) is built for every page load and every live update:
   │      transcript lines ......... ui/meeting.py  Meeting.lines()          (from the bridge)
   │      summary items ............ adapters.summary_source(meeting)        ← JITHIN (LLM)
   │      action items ............. adapters.actions_source(meeting)        ← JITHIN (LLM)
   │      people's edits ........... ui/editlog.py  sessions/<meeting>/edits.jsonl, replayed ON TOP
   │    "Approve minutes" ......... each attendee approves for themselves; the approval closes once (all
   │                                 approved, the 7-day edit window ended, or the organizer's Force approve),
   │                                 the minutes lock, and the approved record is stored in the edit log
   │                                 → adapters.minutes_approved(meeting_id, record) ← ASHMIT (index it)
   │    Ask panel ................. adapters.ask_source(question, meeting)  ← ASHMIT (answer from the index)
   │      answers and 👍 / 👎 ........ ui/askfeedback.py  sessions/<meeting>/ask.jsonl, append only
   │    adapters.background(bridge): started with the bridge: keeps the bridge reference, starts the knowledge base
   │
   ├─ notes.LiveNotes.watch: the live notes job, started by bridge.main() (engine llm or baseline)
   │      → sessions/<meeting>/notes.json, read by summary_source / actions_source via ui/live_notes.py
   │
   ▼
 Browsers: organizer http://localhost:8776/live/<meeting>; participants /m/<meeting> (link + code, via a tunnel)
           live updates by Server-Sent Events, or a long poll where those don't get through
```

Key facts:
- **Everything below runs inside the bridge process**, in the `liveminutes-bridge` Docker image. Your code must be in that image (see section 6).
- **One meeting = one session folder:** `1_ingestion/sessions/<meeting_id>/`, where `meeting_id` is the Attendee bot id like `bot_ab12…`, or `demo_…` in Demo mode. It holds:
  - `pieces.jsonl` and `transcript.txt`: the transcript;
  - `consent.jsonl`: the consent record;
  - `edits.jsonl`: people's edits, append only;
  - `ask.jsonl`: the Ask panel's answers in this meeting and people's 👍 / 👎 on them, append only (`ui/askfeedback.py`);
  - `notes.json` and `llm_items.json`: the LLM's live notes and their item ids;
  - `meta.json`: the UI's notes about the meeting;
  - your own files, if you like (e.g. `llm_notes.json`).
- **Edits are never sent back to your code.** They're replayed over your output, and they win (section 3).

## 2. The adapters (`1_ingestion/ui/adapters.py`)

| Function | Sync/async | Called when | How often | May be slow? |
|---|---|---|---|---|
| `summary_source(meeting)` | **sync only** | building every snapshot: page load, every live update for every viewer (any new line, chat message, edit, presence change, plus a 15 s heartbeat), every long-poll answer, edits, export, approve | **many times a second** in a busy meeting | **No.** Under 50 ms; the contract test enforces it. Return a cached result. |
| `actions_source(meeting)` | **sync only** | same as above | same | **No** |
| `ask_source(question, meeting)` | sync (run in a thread) **or** `async def` | once per question in the Ask panel | per question | Yes (an LLM call is fine) |
| `ask_info()` | sync | every snapshot | many times a second | No (return constants) |
| `minutes_approved(meeting_id, record)` | sync (thread) or async | when the approval closes with at least one approval: everyone approved, the edit window ended, or the organizer pressed Force approve (section 4) | once per close | Yes; it runs in the background and never delays the page |
| `minutes_unapproved(meeting_id)` | sync (thread) or async | when someone withdraws their approval after the close (the approval reopens), and when the meeting is deleted (someone said no) | rare | Yes |
| `background(bridge)` (optional) | **`async def`** | once, when the bridge starts; cancelled when it stops | runs forever | It's your loop |

**Inputs.** `meeting` is a [`ui.meeting.Meeting`](../1_ingestion/ui/meeting.py). Use it read-only:

| Attribute / method | What |
|---|---|
| `meeting.sid` | meeting id (= session folder name) |
| `meeting.demo` | `True` for Demo meetings; **keep the demo branch** (section 6) |
| `meeting.live` | the bot is in the call right now |
| `meeting.lines()` | transcript: `[{"id": "t1795043210257", "speaker": "Maya Chen", "start": 0.0, "end": 6.2, "text": "...", "multi": false, "unknown": false}]`. `start`/`end` are seconds from the meeting start. Ids are stable (cite them in `source_line_ids`). |
| `meeting.people()` | `[{"id", "name", "present", "decision": "yes"\|"no"\|None, "vouched_by", "asked"}]` |
| `meeting.consented()` | names of people who said yes. **Owners must be one of these, or `""`.** |
| `meeting.platform` | `"meet"` or `"teams"` |
| `meeting.started_ms()`, `meeting.ended_ms()` | wall clock in ms (or `None`) |
| `meeting.status()` | `("recording"\|"paused"\|"joining"\|"ended"\|"declined", waiting_names)` |
| `meeting.folder` | the session folder (a `Path`): read or write your own files here |
| `meeting.rows()` | raw transcribed pieces `[(start_ms, end_ms, speaker, text)]` |
| `meeting.line_id_for(start_ms)` | the line id that contains a piece |

In `background(bridge)` you also have `bridge.sessions`, the meetings running now (`{meeting_id: Session}`). Useful Session fields:
- `.lines` (grows as people talk);
- `.version` (goes up on every change);
- `.recording` (the consent gate; `False` while paused);
- `.paused_by` (who pressed Pause, or `None`);
- `.stopped` (the organizer pressed **Stop LiveMinutes**);
- `.finished` (the end of the meeting was handled, once);
- `.state` (`"ended"` when the bot left);
- `.declined`;
- `.demo`.

Build `Meeting(bridge, meeting_id)` from these.

### 2.1 `summary_source(meeting)` → summary items

```json
{
  "items": [
    {"id": "s4", "type": "decision", "version": 2,
     "text": "Launch moves from December 2 to Tuesday, December 9. The email campaign and blog post shift by a week; final screenshots are due December 4.",
     "source_line_ids": ["t1795043212691", "t1795043212958"]}
  ],
  "sample": false,
  "label": null,
  "note": ""
}
```

| Field | Rule |
|---|---|
| `id` | A string of 1–40 characters (letters, digits, `_ . : -`). **Stable** (section 3). Not `meeting`, `minutes`, `__new`, and not `u` + 8 hex digits: that pattern is for items people add. |
| `text` | Up to 600 characters |
| `type` | `"point"` (default) or `"decision"`. Decisions get their own section in the minutes. |
| `version` | An integer starting at 1. **Raise it when that item's text changes.** |
| `source_line_ids` | Ids from `meeting.lines()`; `[]` is allowed |
| `sample`, `label`, `note` | Real output: `false`, `null`, `""`. `sample: true` shows the label chip and the note banner (used for sample and Demo data). |

### 2.2 `actions_source(meeting)` → action items

```json
{
  "items": [
    {"id": "a1", "text": "Ship the offline-sync fix, with the three sync status states, in the beta build",
     "owner": "Daniel Okafor", "due": "2026-11-20", "status": "pending", "version": 1,
     "source_line_ids": ["t1795043213358", "t1795043213590"]}
  ],
  "sample": false, "label": null, "note": ""
}
```

| Field | Rule |
|---|---|
| `id`, `version`, `source_line_ids` | As above. **Summary ids and action ids must not overlap.** |
| `text` | Up to 300 characters |
| `owner` | One of `meeting.consented()`, or `""` |
| `due` | `YYYY-MM-DD`, or `""` |
| `status` | `"pending"` for new items. `"approved"` and `"done"` are set by people. |
| `owner_unclear`, `owner_hint` | Optional. `owner_unclear: true` with `owner: ""` shows "Owner unclear" instead of "Unassigned"; `owner_hint` is a guess shown next to it. The baseline engine marks every item this way. |

### 2.3 `ask_source(question, meeting)` and `ask_info()`

`ask_source` returns:

```json
{"question": "What did we decide about the launch date?",
 "answer": "On Nov 18 the team moved the launch from December 2 to December 9 because of a sync bug.",
 "source_meetings": [{"id": "bot_ab12cd", "title": "Orbit 2.0 launch sync", "date": "2026-11-18", "snippet": "Launch moves to December 9."}],
 "sample": false}
```

- `source_meetings[].id` is a meeting id; `date` is `YYYY-MM-DD`; `snippet` is optional.
- `meeting` is the meeting the question was asked from (you may ignore it).
- `scope` (optional third argument): the meeting ids the answer may come from. The route passes `{meeting.sid}` for a participant and `None` (every meeting) for the organizer, so a participant only gets answers from their own meeting ([THREAT_MODEL.md section 4](../THREAT_MODEL.md#4-tested-defense)).
- Answer **only from approved minutes** (section 4). Before citing a meeting, check that `ui.approved_minutes(meeting_id)` is still not `None`: someone may have said no since, which deletes the meeting.

`ask_info()` returns `{"sample": false, "note": "", "suggestions": ["What did we decide about …?", …]}`. While `sample` is `true`, the Ask panel shows "Preview · sample data".

The route, not the adapter, adds `answer_id` to the answer and keeps it in `sessions/<meeting>/ask.jsonl`, so people can rate it 👍 / 👎 (`POST …/api/ask-feedback`, [UI_CONTRACT.md](UI_CONTRACT.md#ask_sourcequestion-meeting)). `ask_source` doesn't return it.

### 2.4 Pushing a live update when the summary changes

`summary_source` is only *read* when a page needs it. After your background job has new items, write them where `summary_source` reads them (memory and/or a file in `meeting.folder`), then call:

```python
import ui
ui.notify(meeting_id)   # every open page of that meeting updates within about a second (stream or long poll)
```

### 2.5 Recommended pattern for the LLM summary and action items (Jithin)

> This is the original pattern, kept for reference. It is now implemented differently: the notes job is `notes.LiveNotes` (started by `bridge.main()`, not `background()`), and [`ui/live_notes.py`](../1_ingestion/ui/live_notes.py) turns its notes into items. The rules it follows are the same.

The LLM runs in `background()`, never inside `summary_source`. Results go into a per-meeting cache that's also kept on disk, so a bridge restart keeps them.

```python
# 1_ingestion/ui/adapters.py  (keep everything that's there for Demo mode)
import asyncio, json
import ui
from ui.meeting import Meeting
import llm_notes                      # YOUR module, inside 1_ingestion/ (so it's in the Docker image)

_notes = {}                           # meeting id -> {"summary": [...], "actions": [...]}

def _load(meeting):
    if meeting.sid not in _notes:
        path = meeting.folder / "llm_notes.json"
        _notes[meeting.sid] = json.loads(path.read_text()) if path.exists() else {"summary": [], "actions": []}
    return _notes[meeting.sid]

def summary_source(meeting):
    if meeting.demo:                  # unchanged: Demo mode
        d = demo.state(meeting.sid)
        return {"items": _resolve(meeting, d.get("keys", {}), d.get("summary", [])), "sample": True, "label": "Demo",
                "note": "Demo meeting: the summary is part of the script and updates as the meeting goes."}
    return {"items": _load(meeting)["summary"], "sample": False, "label": None, "note": ""}

def actions_source(meeting):          # same shape, with _load(meeting)["actions"]
    ...

async def background(bridge):
    seen = {}                         # meeting id -> Session.version already summarized
    while True:
        await asyncio.sleep(20)       # how often to re-summarize during a meeting
        for sid, s in list(bridge.sessions.items()):
            if s.demo or s.declined or not s.lines or seen.get(sid) == s.version:
                continue
            m = Meeting(bridge, sid)
            previous = _load(m)
            notes = await llm_notes.update(m.lines(), m.consented(), previous)   # your LLM call (async, or run_in_executor)
            if not m.folder.is_dir():  # deleted meanwhile (someone said no): keep nothing
                continue
            (m.folder / "llm_notes.json").write_text(json.dumps(notes))
            _notes[sid] = notes
            seen[sid] = s.version
            ui.notify(sid)
```

- **Final pass:** when `s.state == "ended"`, run one last update.
- **Cache size:** keep `_notes` small, e.g. drop meetings that ended long ago.

### 2.6 Recommended pattern for the knowledge base (Ashmit)

> This is the original pattern, kept for reference. It is now implemented in [`ui/knowledge.py`](../1_ingestion/ui/knowledge.py) → `4_qa/service.py`: the hooks call `knowledge.sync(meeting_id)`, which re-reads the approval in effect, and `background()` calls `knowledge.start()`.

```python
def minutes_approved(meeting_id, record):     # runs in a thread, once when the approval closes
    if record["demo"] or record["sample"]:    # never index Demo meetings or sample data
        return
    kb.upsert(meeting_id, record)             # REPLACE any earlier version of this meeting

def minutes_unapproved(meeting_id):           # approval reopened (withdrawn after the close), or meeting deleted
    kb.delete(meeting_id)

async def background(bridge):                 # optional: rebuild the index at start-up
    for record in ui.all_approved_minutes():
        if not (record["demo"] or record["sample"]):
            kb.upsert(record["meeting_id"], record)
    ...                                       # (and Jithin's loop, if both need one: run both from here)
```

**One `background()` function:** there is only one. If both of you need a loop, start both from it, e.g. with `asyncio.gather(summary_loop(bridge), kb_backfill())`.

## 3. Rules that protect edits

People edit, approve and delete summary items and action items in the UI. A later LLM run must never undo that.

1. **IDs must stay stable across regenerations.** When the LLM rewrites the summary, an item that is "the same point" keeps its id; raise `version` if its text changed.
   - **How to keep them stable:** pass the previous items (with ids) into the prompt and ask the model to return them; or match new items to old ones yourself (e.g. by `source_line_ids` or text similarity).
   - **Why it matters:** an id that drifts makes an edited item look new (the person's version stays, but the LLM's rewrite appears beside it as a duplicate).
2. **New LLM items get new IDs, never a reused one.** Use a counter that only grows (`s1, s2, s3…`, persisted in your notes file) or random ids (`"llm-" + uuid4().hex[:8]`). Never give an old id to a different point. Ids must not look like `u` + 8 hex digits, which is how people's added items are named.
3. **Once a person has touched an item, the LLM can't change it.** That means edited, approved, marked done, or deleted. This is enforced by the code, not by convention ([`ui/editlog.py`](../1_ingestion/ui/editlog.py)):
   - **The freeze:** the first edit-log line for a generated item stores `"base"`, the whole item as generated at that moment. When the page is built, that item is rebuilt from `base` plus the log, and **whatever `summary_source`/`actions_source` now returns for that id is ignored**, every field of it.
   - **Dropped items:** if your adapter stops returning an item someone edited, the item still shows, as the person left it.
   - **What the LLM still controls:** items nobody touched follow your adapter (that's how the live summary updates). People's own added items exist only in the log.
4. **Approved minutes are frozen too.** The first approval stores every item as it is at that moment (`"frozen"` in that approval's log line). From then on the minutes no longer follow your adapter:
   - an untouched generated item shows as it was frozen, not as your adapter returns it now;
   - an item your adapter adds later is not shown, and one it drops stays;
   - this holds even if approvals are withdrawn later.

   So later LLM updates never change minutes someone approved, and never set **Changed after approval**. Only a person's edit can, before the minutes lock (section 4). Once the approval closes, the minutes are locked and nobody can edit them either.

Tests for all of this:
- `test_an_llm_rerun_never_overwrites_what_a_person_edited_or_approved` and `test_approving_freezes_the_minutes_against_later_llm_updates` in [`1_ingestion/tests/test_ui.py`](../1_ingestion/tests/test_ui.py);
- `test_llm_updates_after_an_approval_change_nothing_and_set_no_flag` in [`1_ingestion/tests/test_approval.py`](../1_ingestion/tests/test_approval.py).

## 4. Approved records only (for the knowledge base)

**Who approves.** "Everyone" means the meeting's attendees: the people who said yes to the recording. The
organizer counts only if they are one of them.
- Each attendee approves for themselves with **Approve minutes**. Each approval is its own `signoff` line in the
  edit log (append only: nothing is overwritten).
- Approving twice does nothing. Each person can withdraw only their own approval.
- Two people approving at the same moment both count. The version check (`content_version`) refuses an approval
  only when the summary, action items or title changed since that person loaded them.
- The minutes bar shows the count and who is missing: "Approved by 2 of 4 · waiting for Priya, Daniel".
- **Only after the meeting.** Nobody can approve (or Force approve) while the meeting runs, or while its last
  notes update after the end is still being written. The bar says "Draft · you can approve once the meeting ends"
  and has no Approve or Force approve button. Once the meeting ends or the organizer presses **Stop LiveMinutes**,
  approving opens. This way an early approval can't freeze the minutes before everything said is in them.

**How the approval closes.** It closes exactly once, in one of the ways below (one `close` line in the edit log).
A closed approval **locks** the minutes: every edit, undo, add or delete is refused (HTTP 409, `"state": "locked"`).

| `closed` | When | The minutes bar says | Hook |
|---|---|---|---|
| `"everyone"` | The last attendee approves. Everyone who said yes during the meeting counts, late joiners too. | **Approved by everyone** (green) | `minutes_approved`, with every attendee |
| `"auto"` | The 7-day edit window ends (`VIEW_ACCESS_DAYS` after the meeting ended), with whoever had approved by then. It is checked when the meeting is opened or changed, and every minute for every meeting, so it happens even if nobody opens it. | **Approved by 3 of 4 · closed automatically** | `minutes_approved`, with those who approved |
| `"organizer"` | The organizer presses **Force approve** (a confirm dialog with an optional reason). It closes at once with whoever has approved so far. Nobody is ever recorded as approving who didn't. | **Closed by organizer · approved by 1 of 4** | `minutes_approved`, with those who approved |
| `"auto"` or `"organizer"` with nobody approved | As above, before anyone approved | **Not approved** | **None**: nothing was approved, so there's nothing to index |

The edit log, the record, the Markdown export, the print view and the bridge's log (Cloud Logging, in the cloud)
all keep how it closed, who closed it, who approved, who didn't, and the organizer's reason.

**Changed after approval.** Only a person's edit before the lock sets this flag: a summary item, an action item or
the title. Later LLM updates can't, because the first approval froze the minutes (section 3, rule 4). Such an edit
clears the approvals given before it, and the bar says who must approve again ("Leo edited the minutes, so the
approvals of Maya, Daniel were cleared. They need to approve again."). Approving again removes the note for that
person.

**Withdrawing.** Before the close, withdrawing just takes your approval out of the count. After an `"everyone"` or
`"organizer"` close (while the edit window is open), it reopens the approval and unlocks the minutes. After an
automatic close, or once the edit window has ended, the approval is final.

**The API** (`POST /live/<meeting>/api/approve`, or `/m/<meeting>/api/approve` for participants):

| Body | Who | Does |
|---|---|---|
| `{"content_version": "…"}` | an attendee | approves the minutes they saw. 409 `minutes_changed` if they changed since: reload and look again |
| `{"withdraw": true}` | an attendee | withdraws their own approval |
| `{"close": true, "reason": "…", "content_version": "…"}` | organizer only | Force approve: closes now with whoever has approved |

Other refusals:
- 409 `meeting_live`: the meeting is still running ("You can approve the minutes once the meeting ends.");
- 409 `notes_finishing`: it ended, but its last notes update is still being written (a few seconds);
- 403 `not_attendee` (only attendees approve), 403 `organizer_only` (only the organizer closes);
- 409 `locked`: the approval is closed.

The snapshot's `session.approve_wait` says the same: `null` when the minutes can be approved, else `"live"` or
`"final_notes"`.

The knowledge base must index **only approved minutes**, never live drafts or Demo meetings. The UI fires these hooks from [`1_ingestion/ui/routes.py`](../1_ingestion/ui/routes.py) (`approval_closed`, `approval_reopened`, `close_if_due`, `fire_hook`) and [`ui/__init__.py`](../1_ingestion/ui/__init__.py) (`meeting_deleted`):

| Event | Hook called | Notes |
|---|---|---|
| The approval closes with at least one approval (`everyone`, `auto` or `organizer`) | `minutes_approved(meeting_id, record)` | Once per close. Upsert: replace any earlier version of that meeting. `record["approved_by"]` is a list of names. |
| The approval closes with nobody's approval | nothing | The minutes show "Not approved" |
| Someone withdraws their approval after the close (the approval reopens) | `minutes_unapproved(meeting_id)` | If it closes again later, `minutes_approved` fires again with the new record |
| Someone says **no** in the meeting: the bot leaves and the session folder is wiped | `minutes_unapproved(meeting_id)` | Remove everything about the meeting (privacy) |

Approving, withdrawing before the close, and edits fire no hook: nothing is approved until the close.

How the hooks run:
- In the background, after the change is saved.
- Sync functions run in a thread; `async def` hooks are awaited.
- An exception is logged and never breaks the page.
- A close happens once (one `close` line in the log), so repeated clicks, page builds and the every-minute check never fire `minutes_approved` twice for it.
- There's no retry, so at start-up rebuild from `ui.all_approved_minutes()`. `ui.approved_minutes(meeting_id)` gives the record in effect now, or `None` (still open, reopened, or "Not approved").

**The `record` (exactly what's passed):**

```json
{
  "meeting_id": "bot_ab12cd34",
  "title": "Orbit 2.0 launch sync",
  "platform": "meet",
  "demo": false,
  "sample": false,
  "started_ms": 1795043210257,
  "ended_ms": 1795043514942,
  "attendees": ["Maya Chen", "Daniel Okafor", "Priya Raman", "Leo Martins"],
  "approved_by": ["Daniel Okafor", "Maya Chen"],
  "approved_ms": 1795043614948,
  "closed": "organizer",
  "approval": {
    "how": "organizer", "ms": 1795043614948, "by": "Organizer",
    "approved_by": ["Daniel Okafor", "Maya Chen"],
    "attendees": ["Maya Chen", "Daniel Okafor", "Priya Raman", "Leo Martins"],
    "missing": ["Priya Raman", "Leo Martins"],
    "reason": "Agreed by email",
    "approvals": [{"name": "Daniel Okafor", "ms": 1795043601200}, {"name": "Maya Chen", "ms": 1795043609870}]
  },
  "minutes_version": 4,
  "summary": [
    {"id": "s1", "text": "Beta 2.0 is with about 400 testers since Thursday ...", "type": "point", "status": "draft",
     "source_line_ids": ["t1795043210507"], "version": 1},
    {"id": "s4", "text": "Launch moves from December 2 to Tuesday, December 9 ...", "type": "decision", "status": "approved",
     "source_line_ids": ["t1795043212691"], "version": 3}
  ],
  "actions": [
    {"id": "a1", "text": "Ship the offline-sync fix ...", "owner": "Daniel Okafor", "due": "2026-11-20",
     "status": "pending", "source_line_ids": ["t1795043213358"], "version": 1}
  ],
  "transcript": [
    {"id": "t1795043210257", "speaker": "Maya Chen", "start": 0.0, "end": 6.2, "text": "Okay, looks like we're all here ..."}
  ]
}
```

- **What's in the lists:** `summary` and `actions` are exactly what people approved, with their edits applied and deleted items left out. Decisions are `summary` items with `"type": "decision"`.
- **`sample`:** true if the summary or action items were sample data (no summarizer connected), not real output. Skip those, and skip `demo: true`.
- **`approved_by`:** always a **list**: the attendees who really approved, in the order they approved. With
  `"closed": "everyone"` that is every attendee; with `"auto"` or `"organizer"` it can be fewer.
- **`closed`:** how the approval closed: `"everyone"`, `"auto"` (the edit window ended) or `"organizer"` (Force
  approve). `approved_ms` is when it closed.
- **`approval`:** the details. `by` is the organizer's name for an `"organizer"` close (else `null`); `missing` is
  who hadn't approved; `reason` is the organizer's optional reason (`""` if none); `approvals` is when each person
  approved.
- **Older records** (saved before per-attendee approval) keep their old `approval` (`"mode": "single"`,
  `"everyone"` or `"forced"`), but `ui.approved_minutes()` and `ui.all_approved_minutes()` still give
  `approved_by` as a list.
- **Storage:** the record lives in the `close` line of `sessions/<meeting_id>/edits.jsonl` (field `"record"`).
  In the cloud, `sessions/` is on the VM's data disk, so approvals survive deploys, restarts and the nightly sleep.

## 5. Contract tests

```bash
.venv/bin/python -m pytest 1_ingestion/tests/test_contract.py -v
```

[`tests/test_contract.py`](../1_ingestion/tests/test_contract.py) calls **your** adapters on four meetings:
- a live meeting with a real-looking transcript;
- a meeting with the LLM's live notes (a scripted LLM);
- one with no transcript yet;
- a finished Demo meeting.

It checks:
- **Shapes:** every field, type and allowed value from section 2.
- **Ids:** unique, stable between two calls, no summary/action overlap, no reserved ids.
- **References:** `source_line_ids` exist in that meeting; owners are consented people or `""`; dates are `YYYY-MM-DD`.
- **Speed:** `summary_source`/`actions_source` take under 50 ms per call (median).
- **Demo mode** still returns the script's items.
- **Ask:** `ask_source` and `ask_info` have the right shape.
- **Hooks** have the right signatures. It **doesn't call** them, so no test data reaches your index.

A failing check says what's wrong, for example: `actions_source(bot_contract_live): a1: owner 'Somebody Else' isn't one of [...]`.

## 6. Merge notes

*Historical (Dec 2026): these merges are done. PR #9 and the three branches below are all in `main`. Kept as a record of how the parts were joined; the “Don't change” list below still applies.*

**Recommended order:**
1. **PR #9** (branch `ui-shared-view-and-editing`) into `main` first. It brings `ui/`, the adapters, the hooks and the contract test.
2. **Jithin's work:** merge `main` into his branch (or rebase), move the LLM code behind `summary_source`/`actions_source`/`background`, run the contract test, merge.
3. **Ashmit's work:** the same, with `ask_source`/`ask_info`/`minutes_approved`/`minutes_unapproved`.

Or build one integration branch: `git switch -c integration origin/main`, then `git merge` the three branches in that order.

**Likely conflicts, and how to resolve them:**
| File | What PR #9 added | Resolve by |
|---|---|---|
| `1_ingestion/bridge.py` | 9 lines: `import ui`; `if s.demo: return 200` at the top of `Bridge.attendee()`; `ui.meeting_ended(s)` in `on_bot_state` when the bot ends; the link + code message after "Thanks, everyone agreed" in `evaluate()`; `ui.meeting_deleted(s)` after `s.wipe()` in `decline()`; `ui.setup(app, bridge)` in `main()` | Keep **both** sides. These lines must stay exactly where they are. |
| `1_ingestion/settings.py` | A block at the end: `PUBLIC_BASE_URL`, `VIEW_ACCESS_DAYS`, `UI_SECRET` | Keep both blocks |
| `1_ingestion/session.py` | `self.demo = False` | Keep |
| `requirements.txt` | Section 4 (tests: pytest, Playwright) | Keep. **Packages your code needs inside the bridge go in section 1**: the Docker image installs section 1, plus a few pinned packages it names (`1_ingestion/Dockerfile`). Pin them with `==`. |
| `.env.example` | `PUBLIC_BASE_URL` block at the end | Keep both. Put new keys (e.g. an LLM API key) in `.env.example` with a comment. The bridge container gets the repo's `.env` automatically (`compose.local.yaml`: `env_file`). |
| `1_ingestion/Dockerfile`, `Dockerfile.dockerignore` | `COPY 1_ingestion/ui ./ui` and `!1_ingestion/ui` | Keep. **The image contains `1_ingestion/*.py`, `ui/`, and the needed parts of the other folders under new names:** `2_summarization/` → `summarization/` (the LLM summarizer and TextRank), `3_action_items/` → `action_items/` (the rules), `4_qa/` → `qa/` (the knowledge base), plus CPU-only torch, transformers and the bge-small embedding model. New code elsewhere needs a `COPY` line **and** a `!path` line in `Dockerfile.dockerignore`. Then `dc build liveminutes-bridge`. |

**Don't change** (or the contract, security or edit history breaks):
- `ui/editlog.py`: the edit log format and the protection rules (section 3);
- `ui/access.py` and the guard in `ui/routes.py`: codes, cookies, CSRF, what a tunnel can reach;
- `ui/hub.py`, `ui/meeting.py`, `ui/static/`, `ui/templates/`;
- `ui/fixtures/demo_meeting.json`;
- `docs/UI_CONTRACT.md` (unless the whole team agrees to change the contract, and then `test_contract.py` too);
- the existing tests. Add tests; don't weaken them.

**Change:** `ui/adapters.py` (the functions above), your own modules, the `requirements.txt` section 1 and `.env.example` additions, and docs.

**Demo mode must keep working:**
- **Adapters:** keep the `if meeting.demo:` branch at the top of `summary_source` and `actions_source` (the contract test fails without it). Only `_baseline_demo(meeting)` runs before it: while the baseline engine runs, a Demo meeting shows the baseline's notes, still labelled "Demo".
- **`background()`:** skip sessions with `s.demo`.
- **Knowledge-base hooks:** skip `record["demo"]`.
- **Demo meetings** have ids starting with `demo_` and need no Attendee, Groq or LLM.

## 7. Done checklist (after merging)

Run from the repo root:

```bash
.venv/bin/python -m pytest 1_ingestion/tests                       # unit + API + contract tests (all must pass)
.venv/bin/python -m pytest 1_ingestion/tests/test_contract.py -v   # your adapters fit the contract
.venv/bin/python -m playwright install chromium                    # once
.venv/bin/python -m pytest 1_ingestion/tests -m e2e                # browser tests (the real-tunnel test is skipped without cloudflared)
.venv/bin/python 2_summarization/run.py --model textrank --split smoke --no-log   # baseline: ami rouge1 0.246, synthetic 0.3207
.venv/bin/python 2_summarization/run.py --model textrank --split smoke --dataset ami --mode full --no-log   # rouge1 0.26
cd 1_ingestion && dc() { (cd attendee && docker compose -f dev.docker-compose.yaml -f ../compose.local.yaml "$@"); }
dc build liveminutes-bridge && dc up -d                            # only the bridge image changes
dc ps                                                              # 6 services Up; liveminutes-bridge (healthy)
curl -s -o /dev/null -w "%{http_code}\n" http://localhost:8000/accounts/login/   # 200
```

**Short manual check (about 10 minutes):**
1. **Demo:** on http://localhost:8776/live press **Start demo meeting**. Its summary and action items still show the **Demo** label and the scripted items.
2. **Real meeting:** send the bot to a real meeting with 2 people. After a minute of talk the summary and action items appear **without** a "Sample data" label, with source chips that jump to the transcript.
3. **Edit protection:** edit one summary item and approve one action item, then wait for the next LLM run. Both stay as people left them; untouched items keep updating.
4. **Approval:** press **Stop LiveMinutes** (or end the call), then **Approve minutes** as each attendee (on the organizer page, pick their name in the menu at the top right). The bar counts up ("Approved by 1 of 2 · waiting for …"); the last approval turns it green, **Approved by everyone**, and locks the minutes. The knowledge base receives the record once (check its index). The Ask panel doesn't say "Preview · sample data" (that shows only while the knowledge base starts). A question about the meeting cites it. Press 👎 under the answer and send a note: a `feedback` line appears in that meeting's `sessions/<meeting>/ask.jsonl`. In a second meeting, try **Force approve** with one approval: "Closed by organizer · approved by 1 of 2".
5. **Withdraw:** withdraw one approval. The minutes reopen and the knowledge base drops the meeting.
6. **Deletion:** in a throwaway meeting, someone types **no**. The bot leaves, the meeting is gone from the UI, and from the knowledge base. Its folder keeps only `consent.jsonl` (the Ask answers and votes in `ask.jsonl` go too).
