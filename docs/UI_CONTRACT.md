# UI data contract

The meeting page (`/m/<id>` for participants, `/live/<id>` for the organizer) shows four kinds of data:
- transcript lines;
- summary items;
- action items;
- answers about past meetings.

The UI gets the last three from three small **adapter functions** in [`1_ingestion/ui/adapters.py`](../1_ingestion/ui/adapters.py). Summary and action items now come from the LLM's live notes (Jithin's `notes.py` + `llm/summarizer.py`, turned into these shapes by [`ui/live_notes.py`](../1_ingestion/ui/live_notes.py); [UI.md section 3.1](UI.md#31-live-notes-from-the-llm)) whenever the live notes are on (the LLM with a Gemini key, or the baseline engine, which needs no key), with no label. Sample data from [`1_ingestion/ui/fixtures/`](../1_ingestion/ui/fixtures/), shown with a visible "Sample data" label, appears only when the live notes are off **and** the meeting has no saved notes: a meeting with notes keeps showing them. Ask answers from the knowledge base of approved minutes ([`ui/knowledge.py`](../1_ingestion/ui/knowledge.py); sample answers while it starts, or with `LIVEMINUTES_KB=0`). Demo meetings get theirs from the demo script, labelled "Demo"; while the baseline engine runs, a Demo meeting shows the baseline's notes instead (still labelled "Demo", with its own note).

All three are plugged in: the summarizer, the action items and the knowledge base. To change one, **replace the body of the matching function**. Keep the shapes below; nothing else in the UI changes.

**Step by step, with timing rules, hooks and merge notes:** [INTEGRATION.md](INTEGRATION.md). **Check your code against this contract:** `.venv/bin/python -m pytest 1_ingestion/tests/test_contract.py -v`.

## Transcript line

Built by the UI from the bridge's own transcript (`Session.lines`, or `pieces.jsonl` after a restart). Teammates read these; they don't produce them.

```json
{"id": "t1794943226759", "speaker": "Maya Chen", "start": 12.4, "end": 18.9, "text": "Okay, looks like we're all here."}
```

| Field | Meaning |
|---|---|
| `id` | `"t" + start_ms`: the wall-clock start, in ms, of the first piece in the line. It's stable, live and after a restart. |
| `speaker` | The display name, `"Multiple speakers (A, B)"` or `"Unknown speaker"` (Teams) |
| `start`, `end` | Seconds from the start of the meeting |
| `text` | What was said. The same speaker within `MERGE_GAP_MS` is merged into one line, like `transcript.txt`. |

The UI also adds `multi` (bool) and `unknown` (bool). Inside the adapters, `meeting.lines()` returns these dicts. `meeting.rows()` returns the raw `(start_ms, end_ms, speaker, text)` pieces, and `meeting.line_id_for(start_ms)` maps a piece to its line id.

## `summary_source(meeting)`

```json
{
  "items": [
    {"id": "s4", "type": "decision", "version": 2,
     "text": "Launch moves from December 2 to Tuesday, December 9.",
     "source_line_ids": ["t1794943384110", "t1794943401230"]}
  ],
  "sample": false,
  "label": null,
  "note": ""
}
```

| Field | Rule |
|---|---|
| `id` | **Stable.** When the summarizer revises a point, keep its id and raise `version`. Edits and source links stay attached to the id. |
| `text` | One point, up to 600 characters |
| `type` | `"point"` (default) or `"decision"`. Decisions get their own section in the minutes. |
| `version` | Integer, starting at 1. Raise it whenever the text changes. |
| `source_line_ids` | Transcript line ids the point came from (shown as chips that jump to the line). `[]` is fine. |
| `sample`, `label`, `note` | `sample: true` shows the label chip and the note banner. Set `sample: false, label: null` for real output. |

## `actions_source(meeting)`

```json
{
  "items": [
    {"id": "a1", "text": "Ship the offline-sync fix to beta", "owner": "Daniel Okafor",
     "due": "2026-11-21", "status": "pending", "source_line_ids": ["t1794943502000"], "version": 1}
  ],
  "sample": false, "label": null, "note": ""
}
```

| Field | Rule |
|---|---|
| `id`, `version`, `source_line_ids` | As for summary items |
| `text` | The task, up to 300 characters |
| `owner` | A display name as it appears in the meeting (`meeting.consented()`), or `""` for unassigned |
| `due` | `YYYY-MM-DD`, or `""` |
| `status` | `"pending"`, `"approved"` or `"done"`. New items should be `"pending"`. |
| `owner_unclear`, `owner_hint` | Optional. `owner_unclear: true` with `owner: ""` shows "Owner unclear" instead of "Unassigned"; `owner_hint` is a guess shown next to it. The baseline engine (the rollback) marks every item this way. Once a person sets an owner, the owner shows. |

## `ask_info()`

`{"sample": true, "note": "...", "suggestions": ["What did we decide about …?"]}`: what the Ask panel shows before a question. While `sample` is true it's labelled "Preview · sample data".

## Knowledge-base hooks

- `minutes_approved(meeting_id, record)` is called once each time the approval closes with at least one approval (every attendee approved, the 7-day edit window ended, or the organizer pressed Force approve), with the whole approved record: meeting, attendees, approved summary and action items, transcript, `approved_by` (a list of names), `closed` (how it closed) and `approval` (the details). A close with nobody's approval ("Not approved") calls nothing.
- `minutes_unapproved(meeting_id)` is called when someone withdraws their approval after the close (the approval reopens), or when the meeting is deleted.
- Both run in the background. The knowledge base indexes **only** these records.
- Record format and rules: [INTEGRATION.md section 4](INTEGRATION.md#4-approved-records-only-for-the-knowledge-base).

## `ask_source(question, meeting)`

Optional third argument `scope`: the meeting ids the answer may come from, or `None` for every meeting. The route passes `{this meeting}` for a participant (`/m/<id>/...`) and `None` for the organizer (`/live/<id>/...`), so a participant only gets answers from their own meeting ([THREAT_MODEL.md section 4](../THREAT_MODEL.md#4-tested-defense)). For a participant, the snapshot's `ask` block says so in its `note` and has no `suggestions`.

```json
{
  "question": "What did we decide about the launch date?",
  "answer": "The launch was planned for December 2 ...",
  "source_meetings": [{"id": "bot_abc123", "title": "Launch sync", "date": "2026-11-10", "snippet": "We keep December 2."}],
  "sample": false
}
```

| Field | Rule |
|---|---|
| `answer` | Plain text (the UI escapes it) |
| `source_meetings[].id` | A meeting id (session folder name) |
| `title`, `date` | Required; `date` is `YYYY-MM-DD` |
| `snippet` | Optional |
| `confidence` | Optional: `{"score": 0-1, "label": "high" \| "medium" \| "low", "explanation": "..."}`, how sure the knowledge base is that the sources answer the question (QA.md 4.7). The Ask panel shows it as a chip. |
| `answered_by`, `answerable` | Optional. `answered_by`: `"extractive"` (quoted from the best matching moment) or the LLM that wrote the answer; `answerable: false` when the approved minutes don't answer the question (the panel then says the closest sources follow). |
| `source_meetings[].n`, `at`, `span`, `speaker`, `why`, `approved_item`, `chunk_id`, `line_ids` | Optional citation details: number `[n]` in the answer, time in the meeting, the quoted line's speaker, why it was picked, the approved item said there, and the trace (knowledge-base chunk and transcript line ids). The panel shows them and links to the line. |

**Answers and feedback (the route, not the adapter).** `POST /m/<id>/api/ask` (or `/live/<id>/api/ask`) adds `answer_id` to what `ask_source` returns, and keeps the answer in `sessions/<id>/ask.jsonl` with who asked, the question, the source meeting ids, the confidence and `answered_by`. If the meeting has no folder, `answer_id` is missing or `null` and the answer can't be rated. Under each answer the panel shows 👍 / 👎, and on 👎 an optional note. `POST …/api/ask-feedback {"answer_id", "vote": "up" | "down" | "none", "comment"}` records a vote:
- same file, append-only, one line per vote; a person's latest vote for an answer counts, and `"none"` takes it back;
- `comment` is optional, up to 500 characters;
- needs the CSRF token (403 without it) and shares the Ask rate limit (429);
- 400 for any other vote, 404 if the answer isn't in this meeting.

```json
{"op": "answer", "id": "Xb2…", "ts_ms": 1796680000000, "who": "Ann Lee", "role": "participant", "question": "Oak or pine?",
 "answer": "We chose oak.", "sources": ["bot_other"], "confidence": 0.81, "confidence_label": "high", "answered_by": "extractive", "sample": false}
{"op": "feedback", "id": "Xb2…", "ts_ms": 1796680042000, "who": "Ann Lee", "role": "participant", "vote": "down", "comment": "It was pine."}
```

Code: [`1_ingestion/ui/askfeedback.py`](../1_ingestion/ui/askfeedback.py). The daily drift check counts the votes ([MONITORING.md](../MONITORING.md)).

## What the adapters don't do: edits

People's edits never go back into the adapters. They're written to the meeting's **append-only edit log**, `sessions/<id>/edits.jsonl` (code: [`1_ingestion/ui/editlog.py`](../1_ingestion/ui/editlog.py)), and replayed on top of whatever the adapters return:

```json
{"seq": 7, "ms": 1794943600123, "who": "Maya Chen", "role": "participant", "change": "c3fa91b2e0",
 "op": "update", "kind": "action", "item": "a1", "field": "owner", "before": "", "after": "Daniel Okafor", "version": 3}
```

- One line per changed field. One save touching 2 fields gives 2 lines with the same `change`.
- `op` is one of `create`, `update`, `delete`, `undo` (with `undo_of`), `signoff` (one attendee approving the minutes, `after` null when they withdraw), `close` (the approval closed: `after` says how and who approved; the minutes lock), `reopen` (a withdrawal after the close), or `approve` (older logs).
- **Audit trail:** nothing in the log is ever rewritten or removed, so every edit, undo and approval keeps who, when, before and after. The organizer sees it in the **Edit log** tab (filter by person); each item's **History** shows its own.
- Items of kind `meeting` (the title) and `minutes` (the approval) live in the same log.
- **Precedence:** once a person has changed a generated item (edit, approve, done, delete), the item is frozen. The first log line stores the item as generated (`"base"`), and from then on the page is built from that plus the log. **Nothing the adapter later returns for that id is used.** Items nobody touched follow the adapter. From the first approval of the minutes, untouched items show as they were then (that approval's line stores them), so later LLM updates change nothing. Details: [INTEGRATION.md section 3](INTEGRATION.md#3-rules-that-protect-edits).
- **Conflicts:** an item's `version` is its last log line's `version` (or the adapter's, if nobody has edited it). A save names the version it started from; if someone saved in between, it gets HTTP 409 and the page shows both versions.
- **Removal:** an item nobody touched disappears when the adapter stops returning it. An item someone edited stays, as they left it. New items need new ids; never reuse an id for a different point.

## Live updates (for reference)

The page first renders from `GET /m/<id>/api/snapshot` (participants) or `/live/<id>/api/snapshot` (organizer), so it works even if live updates never connect. Two of its `session` fields come from the bridge, not the adapters:
- `paused_by`: who pressed Pause, or `null` ([UI.md section 3.5](UI.md#35-pause-and-resume));
- `llm`: the live notes' status (`null` for Demo meetings): `enabled`, `engine` (`"llm"` or `"baseline"`), `model`, `interval_s`, `updated_ms`, `next_due_ms`, `busy`, `error`, and for the organizer each update ([UI.md section 3.1](UI.md#31-live-notes-from-the-llm)).

The page gets everything from one Server-Sent Events stream: `GET /m/<id>/api/stream` (participants) or `/live/<id>/api/stream` (organizer).
- **First event:** `snapshot`, the whole page.
- **Then:** `session`, `people`, `lines` (`{"upsert": [...], "remove": [...]}`), `summary`, `actions`, `presence`, `me`, `log`, and for the organizer `activity`.
- **Heartbeat:** `ping` (`{"t": <server ms>}`) when nothing else changed, at least every 15 s, so the page can tell a silent stream from a dead one.
- **Ending:** `revoked` when access ends (code expired, someone said no).

Where the stream doesn't get through (Cloudflare quick tunnels don't support Server-Sent Events), the page falls back to `GET .../api/poll`:
- `?v=<token>&after=<last line id>` waits up to 20 s for a change;
- the answer is `{"v": <next token>, "events": [[name, data], ...]}`, with the same event names as the stream;
- without `v`, or with an unknown line id, it answers at once with a `snapshot`.

Any change to what an adapter returns reaches open pages on the next stream or poll wake-up: a transcript line, a chat message, an edit, or the 15-second heartbeat. To push your own update right away, call `ui.hub.touch(meeting_id)`.
