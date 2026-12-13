# LiveMinutes UI: shared live view, editing and Demo mode

The meeting page that everyone in the call can open, plus the organizer pages, all served by the bridge on port 8776. Code: [`1_ingestion/ui/`](../1_ingestion/ui/). Data contract for teammates: [UI_CONTRACT.md](UI_CONTRACT.md). Merging the LLM summary and knowledge base into it: [INTEGRATION.md](INTEGRATION.md).

![Participant view, light](ui/participant-light.png)
![Participant view, dark](ui/participant-dark.png)

## 1. How people get in

1. The bot joins, and everyone says yes in the meeting chat (the consent flow in [INGESTION.md](INGESTION.md)).
2. The first time everyone has said yes, the bot posts one message: `Thanks, everyone agreed. Recording started. Live notes for everyone: https://…/m/<meeting> (access code K7Q-M4X). …`
   - Once per meeting, whether that moment says "started" or "resumed". Later pauses and resumes don't post it again; only **Share → Make a new code** (with "Post in chat" ticked) does.
   - Only with a public address (section 2). Without one the bot posts nothing (a localhost link is no use to others) and the organizer view shows a warning. Start the tunnel, then **Share → Make a new code**.
   - The bot sends its chat messages one at a time, 1 to 3 s apart: Teams types each message key by key, and one sent while the last is still being typed gets lost or merged into it.
3. A participant opens the link and types the 6-character code.
   - The code has no 0/O, 1/I or L.
   - Paste works, and the QR code in the share dialog fills it in.
4. They pick their name from the people who said yes. **This is name selection, not a login**: anyone with the code can pick any of those names. The page says so, and so does this document. Edits are recorded under the picked name.
5. From then on the page is live: transcript lines, summary, action items, who is viewing and who is editing.

![Joining: code, then name](ui/join.png)

**When access stops:**
- `VIEW_ACCESS_DAYS` after the meeting ends (default 7).
- At once, if anyone says no: the bot leaves and the bridge deletes the session folder, including `access.json` and the edit log.
- When the organizer makes a new code (**Share → Make a new code**): everyone has to enter the new one.

**The organizer** opens http://localhost:8776/live (in the cloud, the site's `/live` after Google sign-in, [deploy/README.md](../deploy/README.md)):
- the list of meetings;
- **Start demo meeting** and **Send bot to a meeting**;
- the same meeting page for each meeting, plus three organizer-only tabs: **Edit log**, **Activity** (the bot's chat and consent events) and **Bot logs**.

This is the only UI. The old pages (`home.html`, `live.html`) are gone; their useful parts (the LLM countdown, the latency of each update) are in these pages now.

## 2. Sharing outside this computer

Participants need a public address for the bridge. For the prototype, use a free Cloudflare quick tunnel (no account):

```bash
brew install cloudflared        # macOS. Linux/Windows: https://developers.cloudflare.com/cloudflare-one/connections/connect-networks/downloads/
cd 1_ingestion && bash tunnel.sh
```

What `tunnel.sh` does:
1. Runs `cloudflared tunnel --url http://localhost:8776`.
2. Reads the `https://<random>.trycloudflare.com` address.
3. Gives it to the running bridge (`POST /live/api/public-url`), with no rebuild or restart. The bridge uses it straight away for:
   - the link and code the bot posts;
   - the share dialog;
   - its Origin check on writes (a participant's save must come from that address).

   It's kept in `sessions/.ui_public_url`, so it survives a bridge restart.
4. Waits until the new address answers (a few seconds), then prints it.

Ctrl+C stops the tunnel, and links go back to localhost. It clears the address only if it is still its own, so an older `tunnel.sh` stopping late doesn't wipe a newer tunnel's address. **Start `tunnel.sh` before sending the bot**, and keep one running.

Other options:
- Paste a tunnel address into **Share → Public address** in the organizer view.
- Set `PUBLIC_BASE_URL=https://…` in the repo's `.env` (see `.env.example`) and run `dc up -d`.

Quick tunnels get a new address every time, which is why there's a runtime setting. The value set while running wins over `PUBLIC_BASE_URL` in `.env`. Clearing it (`tunnel.sh` does on exit) falls back to `.env`.

**Quick tunnels don't pass the live stream on.** Cloudflare: "Quick Tunnels do not support Server-Sent Events (SSE)." So pages opened through one show the meeting from a normal request first, then switch to a long poll after 4 seconds without stream events. A long poll is a request that waits up to 20 s for news, then ends, so any proxy passes it. The header then says **Live · polling**, and updates still arrive within about a second. On localhost, or a named tunnel, the stream is used.

**The bare tunnel address** (`https://<random>.trycloudflare.com/`) shows a short page: "Open the link from your meeting chat".

**Without a public address**, links point to `http://localhost:8776` and only open on the organizer's computer. The organizer view shows a yellow banner about it, before everyone agrees ("the link won't be posted") and after ("weren't posted"), and the bot doesn't post the link.

**What the tunnel exposes:** only `/m/<meeting>/…` (the participant page and its API), `/static/…` and that short page at `/`. Everything else asked for through a tunnel gets 404:
- the organizer pages and every organizer API (sessions, meetings, demo start, public URL, a meeting's snapshot, edit log, rotate code, edits);
- Send bot;
- bot logs and data;
- the webhook;
- the audio websocket;
- `/health`.

A test (`test_every_route_but_the_participant_ones_is_blocked_through_a_tunnel`) tries every registered route through a tunnel. The real-tunnel browser test also checks the organizer pages from outside.

A request counts as "through a tunnel" when it carries proxy headers (`Cf-Connecting-Ip`, `X-Forwarded-For`, …) or uses a host name that isn't this computer.

**The one exception: the cloud deployment's login proxy.** There, Caddy asks oauth2-proxy whether the visitor is signed in with an allowed Google account, and only then adds the header `X-LM-Organizer-Secret` with a shared secret (`ORGANIZER_PROXY_SECRET`). A request with the right secret counts as the organizer, not as a tunnel request (`access.is_signed_in_organizer`). Caddy strips the header from all other traffic. On a laptop the secret is empty, so this never applies.

## 3. The meeting page

| Area | What it does |
|---|---|
| **Header** | Meeting title (click to rename; logged), platform, Demo badge, a pulsing **Live** indicator or the recording state (Paused · waiting for Leo, Paused by Ann, Ended, Stopped), elapsed time. Participant avatars with a consent ring and "viewing now" dot (hover for details), **Pause / Resume** (section 3.5), **Stop LiveMinutes** (organizer, section 3.4), **Share** (link, code, QR), ⌘K, theme, and who you are. |
| **Transcript** | Speaker names in a consistent color per person, timestamps, and new lines that slide in. Auto-scroll pauses when you scroll up, and a **Jump to live** pill counts new lines. Search with highlights (`/`), filter by speaker, styled "Multiple speakers" lines (Teams), and click to select a line. A small ✦ count marks lines cited by the summary. |
| **Summary** | Bullets and decisions. Source chips (`00:42`) scroll to and flash the transcript line they came from (section 3.2). Edit inline, approve, view history, delete. Under the heading, the **live notes status**: when the LLM last updated the notes and a countdown to the next update (section 3.1). |
| **Action items** | Cards with the task, owner (avatar), due date (overdue in red; a due date said without a day, like "next meeting", shows as said), status (Pending, Approved, Done; tick to finish) and source chips. Filters: All, Mine, Pending. **Add** a missing one. |
| **Minutes bar** | Every attendee approves with **Approve minutes** ("Approved by 2 of 4 · waiting for Priya, Daniel"; hover for full names). When the approval closes it turns green (**Approved by everyone**) or says how it closed, and the minutes lock. The organizer's **Force approve** closes it early. **Withdraw my approval** takes yours back. A person's edit before the lock shows **Changed after approval** and asks those who had approved to approve again. Details in section 3.3. **Export** downloads Markdown. **Print or save as PDF** lays out real minutes (title, date, attendees, summary, decisions, action items with owners, edit-history note). |
| **Ask** | A chat-style box for questions about past meetings. The knowledge base answers from approved minutes (and the demo meetings, labelled "Demo: synthetic"). A participant gets answers only from their own meeting's approved minutes; the organizer searches every meeting, demo meetings included ([THREAT_MODEL.md section 4](../THREAT_MODEL.md#4-tested-defense)). Answers come with a confidence chip and numbered citations that say which meeting and moment each part came from ([QA.md](QA.md)). It's labelled **Preview · sample data** only while the knowledge base starts, or when it's off (`LIVEMINUTES_KB=0`). Under each answer, **Was this helpful?** 👍 / 👎; on 👎 an optional "What was wrong?" note. Click a pressed thumb again to take the vote back. Every answer and vote is kept in `sessions/<meeting>/ask.jsonl` (append-only; `ui/askfeedback.py`). |
| **People** | Everyone, with consent state (said yes, via someone else, waiting, said no), "viewing now" and "editing". Participants can switch their name here. |

**Sample and Demo labels.** With the live notes on (the LLM with a Gemini key, or the baseline engine, which needs no key; section 3.1), real meetings show their notes with no label; until the first update (or if nothing was transcribed), the panels are empty. A real meeting shows sample summary and action items, clearly labelled "Sample data" with a banner, only when the live notes are off **and** it has no saved notes: a meeting with notes keeps showing them. Demo meetings are labelled "Demo" everywhere: badge, panels, export, print. While the baseline engine runs, a Demo meeting shows the baseline's notes instead of its script, still labelled "Demo" (section 5). Ask is "Preview · sample data" only while the knowledge base starts or when it's off.

**States:** skeletons while loading; empty states for each panel and each meeting state; toasts (saved, undone, link copied, back online); and error screens for a wrong code, too many tries, expired, stopped (someone said no), not shared yet, not found, and connection lost (banner, then automatic reconnect).

![Organizer view with the edit log](ui/organizer-editlog.png)

### 3.1 Live notes from the LLM

The summary and action items of a real meeting come from Jithin's live notes: `1_ingestion/notes.py` runs one of two **engines**:
- **`llm`** (the default): `2_summarization/llm/summarizer.py` with Gemini and the band prompt. Setup: `GEMINI_API_KEY`, `LIVEMINUTES_LLM_PROVIDER=gemini` and `LIVEMINUTES_LLM_MODEL=gemini-3.5-flash-lite` in the repo's `.env` (see `.env.example`), then `dc up -d`.
- **`baseline`** (the rollback, [`notes_baseline.py`](../1_ingestion/notes_baseline.py)): tuned TextRank for the summary and the phrase rules (`3_action_items/baselines/rules.py`) for action items. No key, no API calls, deterministic. Section 3.1.1.

**How often** (settings in `1_ingestion/settings.py`):
- **Every 30 s or every 120 s**, picked per meeting in **Send bot** ("Live notes update every"; `NOTES_INTERVALS`). 30 s is the default; 120 s is what the evals measured and uses a quarter of the calls. One call per update: the lines said since the last update, the last 6 lines before them for context, and the notes so far. The reply is the updated notes for the whole meeting.
- The first update is one picked interval after the first audio. Lines from the last 5 s wait for the next update (`NOTES_SETTLE_MS`); a line transcribed late is sent with the next update.
- **Gemini key**, also picked per meeting in Send bot: **Free** (`GEMINI_API_KEY`, about 500 updates a day) or **Paid** (`GEMINI_API_KEY_PAID`, billed, no daily cap). Only the keys that are set are offered; `LIVE_NOTES_GEMINI_KEY` is the default choice. The choice is hidden while the baseline engine runs.
- One update at a time for the whole bridge, and one last update when the meeting ends. The LLM engine makes at most 10 calls a minute (`NOTES_RPM_LIMIT`); the baseline makes none, so it has no cap.
- Saved in `sessions/<meeting>/notes.json` (the notes and a log of every update) and `llm_items.json` (the item ids). The interval and key picked in Send bot are in `meta.json`.

**The status line** under Summary (and under Action items on phones):

| It says | Meaning |
|---|---|
| Updated 20 s ago · next in 10 s | The last update and the countdown to the next one. The thin bar under it fills up as the next update gets closer. |
| First summary in 25 s | The LLM hasn't run yet for this meeting |
| Updating the summary… | A call is running (the bar slides) |
| Summary update delayed · waiting for the LLM (35 s) | A call has run longer than 20 s (Gemini is slow or retrying a rate limit) |
| Summary update delayed · trying again in 12 s | The last call failed. The page keeps the last notes; the same lines go out again at the next update. The organizer also sees the error. |
| Summary update delayed · it runs as soon as the LLM is free | The update is over 15 s late, e.g. the 10-a-minute cap was reached |
| Live summary is off (organizer only) | No key, or the key was rejected; the reason is shown. A meeting without saved notes shows sample data. |
| Final notes · last updated 3:42 PM | The meeting ended |

**Which engine wrote the notes.** Next to the status line, a chip says **Model: gemini-3.5-flash-lite**, or, in amber, **Fallback: TextRank + rules** while the baseline writes them. A finished meeting shows the engine that wrote its notes, not the one running now.

**For the organizer**, the **Activity** tab starts with **Live notes**: every update with its time, which engine wrote it (a **Gemini** chip, or an amber **Baseline** chip), the part of the meeting it covered, the number of lines, **how long it took**, tokens in and out, and the exact text sent; and the median and last latency and the calls this minute.

**From notes to items** (`1_ingestion/ui/live_notes.py`, once per update, not per page load):
- **Summary:** the LLM writes prose; each sentence becomes one point. A sentence that says decided, agreed, chose, settled or approved is a **decision**.
- **Action items:** task → text, owner → one of the people who said yes ("Jithin Veeragandham" is "Veeragandham, Jithin"; a first name counts if only one person has it, else unassigned, and the text ends with "(owner said: …)"). "by Friday", "tomorrow", "tonight", "November 21" become dates counted from the meeting's day; "next meeting" stays as said.
- **Stable ids:** each new point or item is matched to the last update's (best first, by text similarity). A match keeps its id (`llm-s3`, `llm-a2`) and its version goes up if the wording changed; anything else gets a new id. So an item someone edited, approved or deleted stays frozen by the edit log (section 4) whatever the LLM writes next, and approved minutes stay as approved.
- **Source lines:** the LLM gives none, so the page finds the line each item came from (section 3.2). They follow the transcript when lines merge.

**Failures:** a slow or failing call never blocks the page. Gemini rate limits and server errors are retried inside the call (`llm/providers.py`); after that the call counts as failed, the last notes stay, and the next update resends the same lines. A missing or rejected key turns the notes off (a meeting without saved notes shows sample data, and the page says why); the rest of the bridge keeps running. Switching to the baseline turns them back on without a key.

#### 3.1.1 The baseline engine and the switch

**What the baseline writes.** Each update re-reads the whole meeting so far:
- **Summary:** TextRank with the tuned settings (about 240 words).
- **Action items:** the phrase rules, each item with the lines the rules found it in as its source chips. Every item's owner shows **Owner unclear**, with the rules' guess as a hint ("· guess: Bob"): people assign the owner at review with the normal Edit, and the edit log records it. The export and print say "Owner unclear" too. In the data these are `owner_unclear` and `owner_hint` ([UI_CONTRACT.md](UI_CONTRACT.md#actions_sourcemeeting)).

**Switching, while the bridge runs** (no restart, for every meeting from its next update):
- `GET /live/api/notes-engine` says which engine runs; `POST /live/api/notes-engine {"engine": "llm" | "baseline", "reason": "…"}` switches it (organizer only). It answers the same status as GET.
- From a computer, for the cloud: `deploy/scripts/notes_engine.sh baseline "<reason>"` (or `llm`).
- The last switch is kept in `sessions/.notes_engine` and wins over `LIVE_NOTES_ENGINE` in `.env` (default `llm`).
- The bridge logs `live notes engine: baseline (…), switched by …, reason: …`; in the cloud that line emails the alert address.
- **Automatically:** the daily drift check switches to the baseline when it raises an alarm ([MONITORING.md](../MONITORING.md)).

**Known limitation: a switch replaces the notes.** The baseline rebuilds the notes from the whole transcript, so at its first update the LLM's summary and action items are replaced by the baseline's. Switching back, Gemini goes on from the baseline's notes, so the LLM's earlier items don't come back. Items a person edited, approved or deleted are kept (the edit log freezes them, section 4).

### 3.2 Source chips

Each summary point and action item has a chip like `03:13`. Clicking it scrolls the transcript to the line the item came from and highlights it. The LLM doesn't say which line that is, so [`ui/live_notes.py`](../1_ingestion/ui/live_notes.py) (`best_lines`) finds it:

- **Words:** each line scores the words it shares with the item. Words are lightly stemmed ("testers" = "tester"), and a word said in few lines of the meeting counts more than one said all the time (idf).
- **Action items:** lines from the update the item first appeared in count 3 times (that's when it was said). Lines said by the owner, or naming them, count 1.6 times.
- **One chip:** the best line only (more only on an exact tie).
- **No chip rather than a wrong one:** an action item needs 2 shared words covering 20% of its weight, a summary point 2 words and 15%. Below that the item shows no chip.
- **Kept or matched again:** an item keeps its line, unless the LLM rewords it, its owner changes, or it has no line yet; then it's matched again. Notes saved by an older matcher are matched again once (from the version before the summary threshold change, only their summary points).
- **Never a dead chip:** an id that isn't a transcript line any more is dropped, not shown.

**How well it works.** Measured on the synthetic meetings' gold evidence lines (`5_data/synthetic`, each action item and fact fed in as the LLM's notes, one update per 30 s), on the held-out test split. "Before" is the old word-overlap matcher, which showed up to 2 or 3 chips per item:

| | Items | No chip, before → now | Every chip right, before → now | A wrong chip, before → now |
|---|---|---|---|---|
| Action items | 116 | 6% → 4% | 54% → 89% | 40% → 7% |
| Summary points | 382 | 3% → 3% | 31% → 82% | 66% → 16% |

`tests/test_source_chips.py` checks this, plus a transcript where every item's line is known and the Demo meeting's chips.

**How the thresholds are chosen.** [`tools/tune_source_chips.py`](../1_ingestion/tools/tune_source_chips.py) replays the synthetic meetings through the page's own code (`live_notes.rebuild`) and scores each threshold pair on a grid: 1 to 4 shared words, 5% to 40% of the item's word weight.
- **Objective:** (every chip right) − 2 × (a wrong chip), so a wrong chip counts twice as bad as no chip.
- **Constraint:** only settings that give at least 90% of the items a chip.
- **Split:** chosen on dev. The test split is looked at once, after choosing (`--check test`).

- **Summary points: 2 words, 15%**, the script's dev pick (dev: 6.8% no chip, 81.2% right, 12.0% wrong).
  - The first version used 3 words. That left too many points without a chip: 15.6% on dev and 10.2% on test (76.7% right, 13.1% wrong on test).
  - Lowering it to 2 words gives more points a chip and more right chips. The cost is a few more wrong chips on test (13.1% → 15.7%).
- **Action items: 2 words, 20%**, kept from the first search. That search:
  - ran on the train and dev splits together, with no 90% rule;
  - used an earlier replay that is not in the repo;
  - also set the 3× and 1.6× weights and one chip per item.

  This script does not reproduce that choice:

  | Run | Pick | No chip | Right | Wrong |
  |---|---|---|---|---|
  | Today's setting, train + dev | 2 words, 20% | 2.1% | 86.8% | 11.1% |
  | Script, train + dev, no 90% rule | 2 words, 30% | 8.5% | 84.9% | 6.6% |
  | Script, dev alone | 1 word, 30% | 9.9% | 86.8% | 3.3% |

  Neither script pick was applied. Action items are left as they are, and they already give 96% of items a chip on test.

### 3.3 Approving the minutes

"Everyone" means the attendees: the people who said yes to the recording (the organizer only if they are one). Each approves for themselves, **once the meeting has ended** (or LiveMinutes was stopped) and its last notes update is done. Approving freezes the minutes, so it waits until everything said is in them.

| The minutes bar says | When |
|---|---|
| Draft · you can approve once the meeting ends | The meeting is running: no Approve or Force approve button yet |
| Draft · you can approve once the final notes are written | It just ended; the last notes update is still running (a few seconds) |
| Draft · not approved yet | Nobody has said yes |
| Approved by 2 of 4 · waiting for Priya, Daniel | Open: some have approved |
| **Approved by everyone** (green, Locked) | The last attendee approved |
| Approved by 3 of 4 · closed automatically (Locked) | The 7-day edit window ended with 3 approvals |
| Closed by organizer · approved by 1 of 4 (Locked) | The organizer pressed **Force approve** |
| Not approved (Locked) | The window ended, or the organizer closed it, before anyone approved |

- **Approve minutes** asks you to confirm, then counts you. Approving twice does nothing; two people approving at once both count.
- **Withdraw my approval** takes only yours back. After a close by everyone or by the organizer it reopens the minutes (with a confirm); after an automatic close it is final.
- **Force approve** (organizer only) opens "Force approve the minutes?", with who approved, who didn't and an optional reason. **Close approval now** closes it with whoever approved so far. Nobody is recorded as approving who didn't.
- **Locked:** once closed, every edit is refused, and the page shows the minutes read-only. The banner says "This meeting has ended. The minutes are locked: …".
- **Changed after approval:** only a person's edit before the lock sets it. It clears the approvals given before it, with a note ("Leo edited the minutes, so the approvals of Maya, Daniel were cleared. They need to approve again."). Later LLM updates never change approved minutes, so they never set it.
- **The same words everywhere:** the ⌘K palette (Approve, Withdraw, Force approve; while the meeting runs, a hint instead), the Markdown export, the print view and the home list's chip all say the same as the bar.

When the knowledge-base hooks fire: [INTEGRATION.md section 4](INTEGRATION.md#4-approved-records-only-for-the-knowledge-base).

![The minutes bar: open, approved by everyone, closed by the organizer](ui/approval.png)

### 3.4 Stop LiveMinutes

The organizer's red **Stop LiveMinutes** button in the header (also in ⌘K) asks to confirm, then:
- the bot leaves the call (Attendee's "leave"; a Demo meeting's script stops);
- the session ends the same way as when the meeting ends: the edit window starts, and one last notes update runs with the lines said before Stop;
- after that, no transcript lines and no notes updates: audio still queued is dropped;
- the minutes can be approved now (not before), and edited until they lock.

API: `POST /live/<meeting>/api/stop` (organizer only; 410 if LiveMinutes isn't running there any more). It answers `{"stopped", "ended", "bot_left", "attendee_status"}`. `/api/end` is the same.

### 3.5 Pause and Resume

**Pause** in the header (also in ⌘K) takes the meeting off the record until someone presses **Resume**. The organizer or any attendee who said yes (with their name picked) can press either.
- While paused, the consent gate is closed: audio is dropped on arrival, pieces still queued are dropped, and Attendee pauses recording at the source. With no new transcript lines, the live notes don't update.
- The bot says in the chat who paused ("Paused by Ann Lee: nothing is recorded or transcribed until someone resumes.") and who resumed.
- The page shows **Paused by Ann** in the header and a banner with a **Resume** button.
- Someone joining and saying yes doesn't end the pause. Resume reopens the gate only if everyone present has still said yes; otherwise it waits for them, as usual.
- Pauses and resumes are kept in `consent.jsonl` (`paused` with the reason "paused by …", `unpaused` with who) and in the bridge log.

API: `POST /m/<meeting>/api/pause` (or `/live/…`) with `{"paused": true | false}`. It answers `{"paused", "paused_by", "status"}`; 403 without a name and CSRF token or for someone who didn't say yes, 410 once LiveMinutes has stopped. The snapshot's `session.paused_by` says who paused (null when not paused).

## 4. Editing and the edit log

- **Inline edits:** summary text, and action item text, owner, due date and status. You can also approve, add an action item, delete (with Undo in the toast) and rename the meeting. Once the minutes lock (section 3.3), nothing can be edited.
- **Append-only log:** every change is a new line in `sessions/<meeting>/edits.jsonl`: who, when, item, field, before, after, version. Nothing is overwritten or removed. Undo writes new lines that put the old values back.
- **Conflicts:** every item has a version. If two people edit the same item, the second save is refused, and a dialog shows **their version** next to **yours**: *Keep theirs*, *Edit again* or *Save mine*. While you edit, you see "Maya is editing this too" if someone else opens the same item. Everyone else sees "Maya is editing…" on it.
- **History drawer** (per item): every change with a word-level before/after diff, who and when, and **Undo this change** for the latest one.
- **Edit log tab** (organizer): the whole log, newest first, filterable by person; click an entry to jump to the item.

![History drawer with a diff](ui/history.png)

## 5. Demo mode

A scripted, realistic 5-minute product meeting ([`ui/fixtures/demo_meeting.json`](../1_ingestion/ui/fixtures/demo_meeting.json)) with four invented people. It covers consent, a late joiner who pauses recording (one line said during the pause is really dropped), a plan change (the launch date moves), summary updates and two action items.

It runs **through the real bridge code**:
- people join through `Bridge.on_join_leave`;
- the bot "joins" through `on_bot_state`;
- consent replies go through `on_chat`.

So the consent message, the gate, the late-joiner pause and the link-and-code message are the real ones. The only differences from a real meeting:
- there is no Attendee bot (its API calls are skipped for demo sessions);
- the transcript lines come from the script instead of Groq.

Three commands, with the bot stack set up as in [README section 7](../README.md#7-meeting-bot-optional-demo):

```bash
cd 1_ingestion && dc up -d                                    # if it isn't running
curl -s -X POST "http://localhost:8776/live/api/demo?wait=1"   # prints organizer link, participant link, code
open http://localhost:8776/live                               # or click "Start demo meeting" there
```

Options:
- `?speed=5` runs it 5× faster.
- `?until=200` stops the script at 3:20 and keeps the meeting live there (handy for pausing a demo or for screenshots).

Delete demo meetings any time: `rm -rf 1_ingestion/sessions/demo_*`.

**While the baseline engine runs** (section 3.1.1), a Demo meeting shows the baseline's notes instead of the scripted summary and action items, still labelled "Demo", with the banner "Demo meeting, notes from the baseline engine (the rollback: TextRank + rules). Every action item's owner is unclear: assign it at review." That way a Demo shows what the rollback does. Back on the LLM, Demo meetings show their script again.

## 6. Keyboard shortcuts

| Keys | Does |
|---|---|
| `/` | Search the transcript |
| `j` / `k` | Next / previous line or item (in the list you last used) |
| `e` | Edit the selected summary or action item |
| `⌘`/`Ctrl` + `↵` | Save an edit |
| `Esc` | Cancel the edit, close dialogs, clear the selection |
| `⌘`/`Ctrl` + `K` | Command palette: go to a panel, theme, export, print, copy link or code, approve, withdraw, force approve, pause or resume, stop LiveMinutes, add an action item |
| `?` | Show shortcuts |

Everything is reachable by keyboard: visible focus rings, focus kept inside dialogs and given back, arrow keys in menus and tabs.

## 7. Design

- **Design system:** [`static/css/tokens.css`](../1_ingestion/ui/static/css/tokens.css) holds the colors, type scale, 4 px spacing, radius, shadows and motion.
- **Themes:** light and dark are designed separately. All text meets WCAG AA in both themes; axe-core checks every main screen in both.
- **Theme choice:** Light, Dark or System, remembered per browser, and set before the first paint, so there's no flash of the wrong theme.
- **Motion:** 140–250 ms, and off with `prefers-reduced-motion`.
- **Font:** Inter (variable, vendored).
- **Layouts:**
  - desktop (≥ 1200 px): three columns;
  - tablet (768–1199 px): two columns with tabs;
  - phone (< 768 px): one panel with tabs at the bottom, and edit buttons on the tapped item.
- **No build step:** plain ES modules and CSS, served as files. Nothing is loaded from a CDN.
- **Vendored files, with their licenses:**
  - Inter (OFL-1.1): `static/vendor/inter/`
  - qrcode-generator (MIT): `static/vendor/qrcode/`
  - Lucide icons (ISC): `static/vendor/lucide/`, used by `static/js/icons.js`
  - axe-core (MPL-2.0, tests only): `tests/vendor/axe/`

![Phone, light and dark](ui/phone.png)

## 8. Security notes

- **Escaping:** all transcript and user text is shown with `textContent` (never `innerHTML`). The Markdown export escapes `< > | * _ [ ] # \` and backticks. Pages send a strict Content-Security-Policy (no inline scripts except one nonce'd theme line, no inline styles, `frame-ancestors 'none'`), `nosniff`, and `Referrer-Policy: same-origin`.
- **Writes:** every write needs a same-origin request (Origin / `Sec-Fetch-Site` checked) and a CSRF token:
  - participants: tied to their cookie;
  - organizer: a per-start token in the page.
- **Read only:** without the code you see nothing. With the code but no name you can read but not edit.
- **Access codes:** only a salted PBKDF2-SHA256 hash is stored (`sessions/<meeting>/access.json`). The plain code is kept in memory only, so the share dialog can show it. Codes are never logged.
- **Ask answers and votes** are kept with the meeting they were asked in (`ask.jsonl`: who asked, the question, the answer, its sources, each vote and note). If someone says no, they're deleted with the rest of the meeting.
- **Rate limits** (memory, per bridge):
  - code tries: 6 per 5 min per address and meeting, and 40 per hour per meeting;
  - saves: 90 per minute per viewer;
  - questions and answer feedback (one limit for both): 20 per minute per viewer and meeting.
- **The viewer cookie** is signed (HMAC-SHA256 with `UI_SECRET`, or a random key in `sessions/.ui_secret`), HttpOnly, SameSite=Lax, Secure over https, and scoped to `/m/<meeting>`. It's checked against the current code generation and expiry on every request.

## 9. Tests

From the repo root (packages: `requirements.txt` section 4):

```bash
.venv/bin/python -m pytest 1_ingestion/tests                   # unit + API + contract tests, live notes (scripted LLM)
.venv/bin/python -m playwright install chromium                # once, for the browser tests
.venv/bin/python -m pytest 1_ingestion/tests -m e2e            # browser tests: Demo, participants, conflict, undo, approval, stop, pause and resume, chips, export, print, Ask feedback, axe
.venv/bin/python 1_ingestion/tests/e2e/screenshots.py OUT_DIR  # every screen, light + dark, 1440/1024/768/390 px
```

**Contract test** (`tests/test_contract.py`): checks whatever is in `ui/adapters.py` against [UI_CONTRACT.md](UI_CONTRACT.md), including a meeting with the LLM's live notes. Run it after plugging in real code (see [INTEGRATION.md](INTEGRATION.md)).

**Live notes tests:** `tests/test_notes.py` (the notes job with a fake LLM: first update, only new lines, settling, skips, failures, the rate cap, turned off without a key), `tests/test_llm_ui.py` (items, stable ids, edits and approvals that later LLM runs can't change, status, failures, Demo untouched), `tests/test_notes_split.py` (a task said across two updates), `tests/test_notes_engine.py` (the baseline engine without an LLM, deterministic, a switch mid-meeting, the saved engine), `tests/test_baseline_fallback.py` (baseline items with their lines and "Owner unclear", assigning the owner, export, switching back, Demo under the baseline), `tests/e2e/test_llm_e2e.py` (the page with a scripted LLM, both themes, phone, axe, and a switch to the baseline and back on a running meeting). With a real Gemini key: `.venv/bin/python 1_ingestion/tests/llm_live_check.py` runs the demo transcript through Gemini and checks the same things for real, with each update's latency.

**Approval, Stop and chips:**
- `tests/test_approval.py`: every approval rule (one by one, all approve, the hold until the meeting ends, auto close after 7 days with a simulated clock, nobody approved, Force approve, withdraw, double click, two at once, meeting wiped, the hook firing once with the right list, locked minutes refusing edits, LLM updates after approval changing nothing).
- `tests/test_stop.py`: the bot leaves, organizer only, no transcript line or notes update after Stop, editing and approving still work, Demo.
- `tests/test_source_chips.py`: chips on a transcript where each item's line is known, rewording, the Demo meeting, and the gold evidence lines (section 3.2).
- `tests/e2e/test_approval_e2e.py`: three participant browsers and the organizer in Demo mode, approving one by one with live counts, everyone → green, Force approve, Stop, chips jumping to their lines; light and dark, desktop and phone, axe.

**Sharing, the cloud and the knowledge base:**
- `tests/test_share.py`: the link and code in the meeting chat (once per meeting, no public address, Make a new code), yes on behalf of someone else, two LiveMinutes bots in one call, `tunnel.sh`, the gap between bot messages.
- `tests/test_cloud_features.py`: the Stop LiveMinutes button, the per-meeting Gemini key and update interval, the login proxy's organizer header, the model a finished meeting shows, the log line of a switch to the baseline.
- `tests/test_knowledge.py`: the knowledge base through the real API (keyword-only): nothing answered before everyone approves, withdrawals, the organizer's close, deletion, Postgres or memory store, the demo meetings.
- `tests/e2e/test_share_e2e.py`: a real meeting without a public address: the warning, no link posted, then **Make a new code** posts it.
- `tests/e2e/test_tunnel.py`: two participants through a real Cloudflare quick tunnel (skipped without `cloudflared`).

**Unit and API tests** (`tests/test_ui.py`) cover:
- access codes (right, wrong, rate limit, expiry, consent withdrawn, new code);
- the name cookie (signature, CSRF);
- permissions (no cookie, code but no name, tunnel requests, cross-site writes);
- the edit log (append only, versions, conflicts, undo, delete/restore, approval, bad input);
- Pause and Resume (who can, the gate stays closed while paused, chat messages, `consent.jsonl`, after Stop);
- Ask answers kept in `ask.jsonl` with an `answer_id`, and votes on them (latest vote counts, take back, bad vote, unknown answer, CSRF);
- XSS escaping, CSP, export, adapter and contract shapes, disk read-back, SSE, and the Demo consent flow.

**The browser tests** (`tests/e2e/`) run a real bridge web server. They fail on any console error, page error, failed request or HTTP 5xx.

## 10. Known limitations

- **Names aren't logins.** Anyone with the code can pick any consented name. Real sign-in (e.g. the meeting platform's own identity) is future work.
- **Ask feedback isn't acted on yet.** Votes and notes are kept and counted by the daily drift check ([MONITORING.md](../MONITORING.md)), but nothing alarms on them.
- **Live notes:** the LLM writes the summary as prose, so points are its sentences; a sentence it rewrites heavily can get a new id (if someone had edited the old one, both show). Owners must be people who said yes, so a task for someone who never joined is unassigned (with "owner said: …" in the text). With the notes off (no key and the LLM engine), real meetings without saved notes show sample data.
- **Switching the notes engine replaces the notes** (section 3.1.1): the LLM's items don't come back after a switch to the baseline and back, except those a person edited, approved or deleted.
- **Rate limits, codes in memory and presence are per bridge process.** A bridge restart forgets them: the code still works (its hash is on disk), but the share dialog can't show it until the organizer makes a new one.
- **The organizer view is "whoever can open localhost:8776"** on the organizer's computer. That's the same trust model as the old live view. In the cloud it is whoever signs in with an allowed Google account (section 2).
- **Through a quick tunnel, updates come by long poll, not the stream** (Cloudflare doesn't pass Server-Sent Events on quick tunnels). That's about one request per change per viewer: fine for a meeting, but quick tunnels also cap 200 requests in flight, so a large audience needs a named Cloudflare tunnel or a real server.
- **Demo transcript lines are scripted.** The audio, cutting and Groq parts of the pipeline aren't exercised by Demo mode.
- **The meeting title is "Untitled meeting"** until someone renames it (the bot doesn't know the calendar title).
- **The bot still posts its older organizer-only link at join** (existing behavior, covered by an existing test), before the new link-and-code message. `ORGANIZER_LINK_IN_CHAT=0` turns it off; the cloud does, since there a signed-in organizer who opens the participants' link goes on to their own view.
