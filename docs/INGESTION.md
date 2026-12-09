# 1. Ingestion (meeting bot): full reference

Folder: [1_ingestion/](../1_ingestion/). The open-source [Attendee](https://github.com/attendee-labs/attendee) meeting bot joins Google Meet or Teams and streams audio to `bridge.py`, which runs the consent gate, cuts audio at pauses, and transcribes each piece with Groq `whisper-large-v3-turbo`.

```
Google Meet / Teams
   │  bot joins (Chrome inside Docker), waits in the lobby until admitted
   ▼
Attendee  (localhost:8000)
   │  audio over wss://   Meet: one stream per person   Teams: one mixed stream
   │  webhooks over http: names, chat replies, "who is speaking" events, bot state
   ▼
bridge.py  (liveminutes-bridge container)
   1. consent: pause the bot, ask in chat, keep nothing until everyone says yes
   2. cut audio at pauses (2–10 s pieces)
   3. upload each piece to Groq (max 19/min and 7,000 billed s/hour, fits the free tier)
   ▼
"[mm:ss] Name: text" printed live + sessions/<bot_id>/transcript.txt
```

## 1.1 Files

All in `1_ingestion/`. The bridge's Python files, in the order audio flows through them. The transcript path needs only `aiohttp`; the live notes and the knowledge base add the packages listed under `Dockerfile` below:

| File | What |
|---|---|
| `settings.py` | **Every setting**, one commented line each (ports, Groq model and rate limit, audio cutting, consent timers, the shared live view, the live notes: update intervals, engine, Gemini keys). See [1.5](#15-configuration) |
| `bridge.py` | The main program: receives Attendee's audio and webhooks, runs the consent flow, uploads pieces to Groq |
| `chat.py` | Reading consent replies (`yes`, `no`, `Room 4B yes`) and writing the bot's consent message |
| `audio.py` | Cutting each audio stream into 2–10 s pieces at pauses |
| `session.py` | One meeting: who is in it, consent state, Teams speaker labels, the transcript and its files |
| `notes.py` | The live notes job: sends new transcript lines to the notes engine at each update and keeps the notes ([UI.md section 3.1](UI.md#31-live-notes-from-the-llm)) |
| `notes_baseline.py` | The baseline notes engine (the rollback): TextRank + the action-item phrase rules, no key |
| `live_view.py` | JSON endpoints the meeting pages use (Send bot, Bot logs, sessions, long-poll data). The old `home.html` / `live.html` pages were replaced by `ui/` (docs/UI.md). |
| `ui/` | The participants' shared live view (`/m/<id>`, link + access code), the redesigned organizer pages (`/live`), editing with an append-only edit log, and Demo mode. See [UI.md](UI.md) |
| `tunnel.sh` | Shares the participant pages through a free Cloudflare quick tunnel and gives its address to the running bridge ([UI.md](UI.md#2-sharing-outside-this-computer)) |

Everything else:

| File | What |
|---|---|
| `send_bot.sh` | Sends an Attendee bot to a Meet or Teams link, wired to the bridge (same request as the live view's Send bot tab) |
| `make_account.sh` | Creates a verified Attendee login + API key and writes the key to the repo's `.env` (no browser sign-up) |
| `make_certs.sh` | Local TLS certs (Attendee only accepts `wss://`) |
| `Dockerfile` + `Dockerfile.dockerignore` | Image for the bridge (`liveminutes-bridge`): python:3.12-slim, non-root, `/health` check. Built from the repo root for the shared `requirements.txt`. Installs its section 1 (ingestion) plus pinned summa (TextRank), rank-bm25, nltk, psycopg and pgvector. Copies the parts of `2_summarization/` (as `summarization/`), `3_action_items/` (as `action_items/`) and `4_qa/` (as `qa/`) the live notes and knowledge base need, and adds CPU-only torch, transformers and the bge-small embedding model (`--build-arg KB_EMBEDDINGS=0` leaves them out) |
| `compose.local.yaml` | Our additions to Attendee's compose: the bridge container, the bot trusting our certs, two Attendee settings |
| `../.env.example`, `../requirements.txt` | At the repo root, shared by all components: the API key template (see [1.5](#15-configuration)) and Python packages |
| `tests/test_consent.py` | Offline unit tests for consent replies, vouching and chat formatting (Attendee mocked, no Groq) |
| `tests/test_live.py` | Offline unit tests for the live view: page data, Send bot (link checks, request body, cross-site refusal) and the merged bot logs |
| `tests/test_ui.py`, `tests/e2e/` | Tests for `ui/`: API tests (pytest) and browser tests with Playwright + axe-core ([UI.md](UI.md#9-tests)) |
| `tests/consent_sim.py` | Offline: mock Attendee API + fake webhooks/audio. Scenarios `yes_late`, `no`, `timeout`, `teams` |
| `tests/replay_to_bridge.py` | Offline: replays a WAV as two fake Meet participants |
| `tools/receiver/` | Raw per-speaker WAV recorder + offline faster-whisper. **No consent step.** |
| `patches/*.patch` | Our changes to Attendee, applied at setup: Teams speaker detection, and the chat opening right after joining (see setup step 1) |
| `attendee/` | Attendee itself, cloned at setup (gitignored) |

## 1.2 How the bridge works

- **Meet:** one audio stream per person. The name comes from the stream, so it never has to guess who spoke.
- **Teams:** one mixed stream. A piece ends at a pause **or where a different person starts talking**: when a speech-start event arrives and the piece being built already holds someone else's speech, it is cut at that event's timestamp (`cut_at_speaker_change`). The event comes ~0.5 s late, but the piece is usually still being built then. Each piece is labelled from speech start/stop events: a name, `Multiple speakers (A, B)` (now mostly when two people talk at the same moment, which one mixed stream can't separate), or `Unknown speaker`. Those events arrive ~0.7 s after the audio, so a piece goes to Groq at once and is named when Groq answers (waiting out what's left of `LABEL_GRACE_MS`, 1.2 s after speech end, usually nothing). Before, it waited the full 1.2 s and only then uploaded.
- **Consent** (on by default, `--no-consent` for tests):
  - Audio is dropped on arrival until **everyone present** has replied yes. The bot is also paused inside Attendee.
  - The chat message lists everyone in the meeting, one per line. Meeting rooms, phone lines and other bots can't type, so someone present answers for them with the name and yes: `Conference Room 4B yes` (also `yes for Room 4B`, or part of a name if it fits only one participant). One message counts for one participant: an exact name wins, and part of a name counts only if it fits nobody else, our own bot included. Our bot never needs a yes (Attendee leaves it out of the participant list), and a message naming it is ignored: with two LiveMinutes bots in a call, "LiveMinutes yes" counts for the bot called exactly "LiveMinutes" and never also for "LiveMinutes - Aatmaj". The bot confirms ("Noted: yes for …, from …") and `consent.jsonl` records who vouched.
  - Late joiner → everyone paused until they (or someone for them) say yes.
  - Anyone says no, for themselves or as `<name> no` → "Recording stopped.", the bot leaves, and the session is deleted here and in Attendee (only `consent.jsonl` is kept).
  - No answer → reminder after 2 min, leave after 2 more.
- **Groq pacing:** pieces end at a 0.7 s pause or at 10 s (the billing minimum). Pieces with < 0.3 s of speech are skipped. Uploads stay inside both of Groq's free-tier limits: at most 19 per rolling minute (Groq: 20) and 7,000 billed audio-seconds per rolling hour (Groq: 7,200; every upload counts as at least 10 s). The old flat 12/min queued lines for up to 50 s in 3–5 person meetings, which needed up to 16 uploads/min. Backlog is still merged and 429s retried. Groq also allows 2,000 uploads a day; a 30 min meeting uses ~320 (`left_req_day` in `pieces.jsonl` shows what's left).
- **Context:** each speaker's last 40 words go in as the Whisper `prompt`.
- **Merging:** back-to-back pieces from the same speaker with ≤ 3 s pause become one transcript line (`MERGE_GAP_MS` in `settings.py`).
- **Live notes:** every 30 s or 120 s (picked per meeting in Send bot; 30 s by default) the bridge sends the transcript lines that came in since the last update, plus the notes so far, to the notes engine (`notes.py`). The default engine is the LLM summarizer (`2_summarization/llm/summarizer.py`; provider, model and key from `.env`: `GEMINI_API_KEY`, `LIVEMINUTES_LLM_PROVIDER=gemini`, `LIVEMINUTES_LLM_MODEL=gemini-3.5-flash-lite`), with the Gemini key (free or paid) also picked in Send bot. The other is the baseline (`notes_baseline.py`: TextRank + phrase rules, no key), switched to at runtime with `POST /live/api/notes-engine` ([UI.md section 3.1.1](UI.md#311-the-baseline-engine-and-the-switch)). The meeting page shows them as the **Summary** and **Action items**, with "Updated … ago · next in … s" and a countdown bar; the organizer's **Activity** tab lists every update with its engine, range, lines, time taken, tokens and the exact text sent ([UI.md section 3.1](UI.md#31-live-notes-from-the-llm)). A line transcribed late is sent with the next update. Saved in `sessions/<bot_id>/notes.json`; one last update runs when the meeting ends. Notes off (no key, LLM engine) → the bridge runs as before, and a meeting without saved notes shows sample data. Demo without a meeting: `python tests/replay_transcript.py sessions/<bot_id>/transcript.txt`, then open http://localhost:8777/live/bot_replayDemo.
- **Live view:** http://localhost:8776/live lists the meetings, with **Start demo meeting** and **Send bot to a meeting**. The **Send bot** dialog takes a Meet or Teams link, a bot name, the Gemini key and the notes interval, sends the bot (the same request as `send_bot.sh`), then shows its logs: Attendee's own record of the bot (joining, waiting room, fatal errors and why), what the bridge saw (webhooks, people, consent, chat) and every Groq upload. Only the page itself can send bots: the endpoint takes JSON only, from `localhost` (or `LIVE_VIEW_URL`), so another website can't use your Attendee key. Each meeting opens at `/live/<bot_id>`: the meeting page ([UI.md](UI.md)) with the transcript, summary, action items and people, plus the organizer tabs (Edit log, Activity, Bot logs). It updates by Server-Sent Events, or by long poll where those don't get through. The bot posts this organizer link in the meeting chat after the consent message (unless `ORGANIZER_LINK_IN_CHAT=0`). It's `localhost`, so it opens only on the computer running the bridge. Finished sessions are read back from `sessions/`.

## 1.3 Output (what downstream components read)

`1_ingestion/sessions/<bot_id>/` (gitignored):

| File | Contents |
|---|---|
| `transcript.txt` | `[mm:ss] Name: text`, sorted by start time, same-speaker runs merged. **This is the input for [2](SUMMARIZATION.md), [3](PROJECT.md#3-action-items) and [4](PROJECT.md#4-qa-knowledge-base).** |
| `pieces.jsonl` | Per upload: speaker, timings (`start_ms`, `speech_end_ms`, `done_ms`), audio length, text, dropped hallucinations |
| `consent.jsonl` | Every consent event: who, what they typed, decision, who vouched, time |
| `events.jsonl` | Raw Attendee webhooks |
| `captions.txt` | The platform's own captions, for comparison |
| `pieces/NNNN.wav` | The uploaded audio pieces |

The meeting app adds its own files to the same folder ([UI.md](UI.md)): `edits.jsonl` (people's edits and approvals), `ask.jsonl` (the Ask panel's answers and people's 👍 / 👎 on them), `access.json` (the access code's hash), `meta.json` (settings picked in Send bot, UI notes), and the live notes `notes.json` and `llm_items.json`. When someone says no, all of these are deleted too: only `consent.jsonl` is kept.

## 1.4 Setup (once per machine)

Everything runs in Docker: Attendee (app, worker, scheduler, Postgres, Redis) and the bridge are one compose project on one network. The bot reaches the bridge as `liveminutes-bridge`, and the bridge calls Attendee as `attendee-app-local`. That is the same layout you'd use when deploying (see [7. Infra](PROJECT.md#7-infra)).

**You need:** Docker ≥ 26 with Compose (Docker Desktop on Windows/macOS), git, openssl, bash, and a free Groq account for the speech-to-text key (see [1.5](#15-configuration)). On Windows, run every command in **Git Bash**. Attendee's bot image is Intel-only, so on Apple Silicon it runs under emulation.

All commands run from `1_ingestion/`. To save typing, define this once per terminal:

```bash
cd 1_ingestion
dc() { (cd attendee && docker compose -f dev.docker-compose.yaml -f ../compose.local.yaml "$@"); }
```

**1. Get Attendee** at the tested commit. `core.autocrlf=false` matters on Windows: without it Attendee's scripts get Windows line endings and the worker crashes with `bash\r: No such file or directory`.
```bash
git clone -c core.autocrlf=false https://github.com/attendee-labs/attendee.git attendee
git -C attendee checkout eaacec16f2939b595f196b3957a717bbb0ed23e9
for p in patches/*.patch; do git -C attendee apply "../$p"; done   # git -C attendee status then lists 1 changed file
```
The patches are our only changes to Attendee (the cloud deploy applies any new one by itself, deploy/vm/up.sh).

**`teams-speaker-clock.patch`:** Attendee's Teams bot decides who is speaking by checking which audio sources were heard in the last 50 ms, but it compared the sources' timestamps (the browser's `performance` clock) with `Date.now()` (the wall clock). When those drift apart, which happens when Docker resyncs its clock, nobody is ever "recent": no speech events, and every Teams line becomes "Unknown speaker". The patch compares on the same clock.

**`teams-chat-open-early.patch`:** the Teams bot opens the meeting chat on a 5-second timer after joining, and the
consent request can only be posted once Teams has loaded the chat input. The patch opens it right away.

**2. Create the repo's `.env`.** It must exist before any `dc` command: `compose.local.yaml` loads it for the bridge, and `dc exec` (step 4) fails with `env file .../.env not found` without it.
```bash
[ -f ../.env ] || cp ../.env.example ../.env
grep -v '^ATTENDEE_API_KEY=' ../.env > ../.env.tmp && mv ../.env.tmp ../.env
```
The `grep` line removes an old `ATTENDEE_API_KEY=` line, so `make_account.sh` (step 5) appends the new key. That's needed on macOS: the script's in-place edit (`sed -i`) only works with GNU sed, and without this line the key is created in Attendee but never written to `.env`.

**2b. Build the images** (Attendee + bridge). The first build takes 10–20 min (Chrome, X server, audio libraries). Later builds are cached.
```bash
dc build
```

**3. Create Attendee's settings and the local TLS certs** (Attendee only sends audio to `wss://`):
```bash
dc run --rm -T attendee-app-local python init_env.py > attendee/.env
bash make_certs.sh
```
**One Attendee database per computer.** Docker names Attendee's database volume `attendee_postgres` in every clone (the compose project is always the folder name `attendee`). `attendee/.env` holds the key that encrypts each project's webhook secret in that database. So if this computer already ran Attendee from another clone (`docker volume ls` shows `attendee_postgres`), copy that clone's `attendee/.env` here instead of running `init_env.py` again.

**4. Start Attendee and set up its database:**
```bash
dc up -d postgres redis attendee-app-local attendee-worker-local attendee-scheduler-local
dc exec -T attendee-app-local python manage.py migrate
```
Check: http://localhost:8000 shows Attendee's login page.

**5. Create your Attendee login and API key.** This makes the account with the email already verified (no confirmation link), creates an API key and writes it to the repo's `.env` (made in step 2) as `ATTENDEE_API_KEY`. It prints the password for http://localhost:8000.
```bash
bash make_account.sh you@example.com
```
(Alternative: sign up in the browser at http://localhost:8000/accounts/signup/, get the confirmation link with `dc logs attendee-app-local | grep confirm-email`, create a key under **API Keys**, and paste it into `.env`.)

**6. Add your Groq key** to `.env` in the repo root: `GROQ_API_KEY=gsk_...` (get one at https://console.groq.com/keys; see [1.5](#15-configuration)). The file was created from `.env.example` in step 2. Then start the bridge:
```bash
dc up -d liveminutes-bridge
```

**7. Check it's all up:**
```bash
dc ps                                   # 6 services "Up"; liveminutes-bridge "(healthy)"
curl http://127.0.0.1:8776/health       # -> ok
```

## 1.5 Configuration

Settings live in three files:

| File | What | In git? | Who writes it |
|---|---|---|---|
| [`1_ingestion/settings.py`](../1_ingestion/settings.py) | **Everything that isn't a secret:** ports, Groq model and rate limit, audio cutting, transcript merging, consent timers, live view link, live notes (intervals, rate cap, engine). One commented line per setting | yes | You, when you want to change a setting. Then `dc up -d --build liveminutes-bridge` (seconds) |
| `.env` (repo root) | **Secrets and per-machine values**, for the whole repo: API keys, the public address, switches (table below). Template: [`.env.example`](../.env.example) | **no** (gitignored) | You: `cp .env.example .env` in the repo root and fill in the keys (or `make_account.sh` creates it and fills in the Attendee key) |
| `1_ingestion/attendee/.env` | Attendee's own config (Django secret, credentials encryption key) | **no** | Generated once by setup step 3. Don't edit or share it; losing it means recreating the Attendee database |

The defaults are for Docker. Only two values differ when you run `bridge.py` on your own machine, so those two are environment variables: `ATTENDEE_URL` (set it to `http://localhost:8000`) and `BIND_HOST` (the Docker image sets `0.0.0.0`). `send_bot.sh` and the live view's Send bot tab likewise use `ATTENDEE_URL` and `BRIDGE_HOST` (how the bot reaches the bridge; default `liveminutes-bridge`).

`.env` format: `KEY=value`, one per line, no quotes, no spaces around `=`, `#` for comments.

**Getting the keys**

| Key | Where to get it |
|---|---|
| `ATTENDEE_API_KEY` | **Easiest:** `bash make_account.sh you@example.com` (setup step 5) writes it for you. **By hand:** http://localhost:8000 → log in → **API Keys** (left sidebar) → **Create API Key** → copy it (shown only once). The key belongs to your local Attendee, so every teammate makes their own. |
| `GROQ_API_KEY` | https://console.groq.com/keys → sign in (Google/GitHub is fine) → **Create API Key** → copy (starts with `gsk_`). The free tier is enough. Each teammate can use their own key; the free limits are per key. |

**`.env` variables**

| Variable | Required | What |
|---|---|---|
| `ATTENDEE_API_KEY` | **yes** | Attendee API key (above) |
| `GROQ_API_KEY` | **yes** | Groq key for Whisper (above) |
| `GEMINI_API_KEY` | for the LLM notes | Gemini key (free tier) for the live notes and the Ask panel's answer LLM. Without it: notes off, unless the baseline engine runs |
| `GEMINI_API_KEY_PAID` | no | A billed Gemini key, offered as **Paid** in Send bot |
| `LIVE_NOTES_GEMINI_KEY` | no | The default key choice in Send bot: `free` (default) or `paid` |
| `LIVEMINUTES_LLM_PROVIDER`, `LIVEMINUTES_LLM_MODEL` | with the LLM | `gemini` and `gemini-3.5-flash-lite` for the bridge |
| `ANTHROPIC_API_KEY` | no | Only for offline runs with the Anthropic provider (the bridge image has no Anthropic SDK) |
| `LIVE_NOTES` | no | `0` turns the live notes off (no LLM calls at all) |
| `LIVE_NOTES_ENGINE` | no | `llm` (default) or `baseline`. A runtime switch (`sessions/.notes_engine`) wins over it |
| `PUBLIC_BASE_URL` | no | The participants' public address (e.g. a tunnel); `tunnel.sh` can set it while the bridge runs ([UI.md](UI.md#2-sharing-outside-this-computer)) |
| `VIEW_ACCESS_DAYS` | no | Days the access code works after the meeting ends (default 7) |
| `UI_SECRET` | no | Signs viewer cookies; empty: a random key in `sessions/.ui_secret` |
| `ORGANIZER_PROXY_SECRET` | cloud only | Shared with the login proxy, so signed-in organizers reach the organizer pages |
| `ORGANIZER_LINK_IN_CHAT` | no | `0`: the bot doesn't post the organizer-only link (the cloud sets it) |
| `LIVEMINUTES_KB` | no | `0` turns the knowledge base off (the Ask panel shows sample answers) |
| `LIVEMINUTES_KB_DEMO` | no | `0`: don't preload the 20 invented demo meetings into the knowledge base |
| `LIVEMINUTES_KB_LLM` | no | `0`: Ask answers are extractive only, no answer LLM |
| `LIVEMINUTES_DB_URL` | cloud only | Postgres + pgvector for the knowledge base; empty: kept in memory |
| `ATTENDEE_URL`, `BIND_HOST`, `BRIDGE_HOST` | no | Only when the bridge runs outside Docker (above) |
| `ATTENDEE_WEBHOOK_SECRET` | no | Only for `tools/receiver` |

After changing `.env`, restart the bridge: `dc up -d liveminutes-bridge`.

Ports in use: 8000 Attendee, 8775/8776 bridge (8776 also serves the live view), 8765/8766 `tools/receiver`.

## 1.6 Run a meeting

1. **Start or open a meeting** and copy its link.
   - Teams: the organizer must allow anonymous/guest joins. School/work tenants may block this; a personal Teams account is more reliable.
   - Meet: host from a personal Gmail; school accounts may block guest bots.
2. **Send the bot:** open http://localhost:8776/live → **Send bot**, paste the link, press **Send bot**. Its logs appear below the form; if it never gets in, they say why (e.g. `could not join (meeting not found)`). Or from a terminal:
   ```bash
   bash send_bot.sh "<meeting link>"            # prints the bot id, e.g. bot_6Ydolj3iAUxeHn0s
   ```
3. **Admit "LiveMinutes"** from the lobby (it takes 20–60 s to appear).
4. **Consent in chat.** The bot posts a message listing everyone in the meeting. Each person replies `yes` (or `no` to stop and delete). For a meeting room, phone line or another bot, someone present replies with its name and yes: `Conference Room 4B yes`. Recording starts once everyone is covered; a late joiner pauses it until they're covered too. Anyone who said yes (or the organizer) can also press **Pause** on the meeting page to go off the record until someone presses **Resume** ([UI.md section 3.5](UI.md#35-pause-and-resume)).
5. **Open the live view.** Right after the consent message the bot posts `Live transcript (organizer's computer only): http://localhost:8776/live/<bot_id>`. Click it on the computer running the bridge (or open http://localhost:8776/live). It shows the transcript, who has said yes, and everything the bot does.
   Prefer a terminal? `dc logs -f --no-log-prefix liveminutes-bridge` prints the same lines.
6. **Talk.** Lines appear about 1.2–1.5 s after each pause (0.7 s to notice the pause + ~0.5 s Groq), in the live view and in `sessions/<bot_id>/transcript.txt`. Every upload's timings are in `sessions/<bot_id>/pieces.jsonl` (`delay_after_speech_end_s`, `groq_ms`, `label_wait_ms`) and in the Send bot tab's logs.
7. **End:** end the meeting or remove the bot from it. To make it leave from here:
   ```bash
   curl -X POST -H "Authorization: Token $(sed -n 's/^ATTENDEE_API_KEY=//p' ../.env)" http://localhost:8000/api/v1/bots/<bot_id>/leave
   ```
   To rejoin the same meeting, run `bash send_bot.sh` again (each join is a new bot id and a new session folder).

## 1.7 Day to day

| Task | Command |
|---|---|
| Start after a reboot | Start Docker Desktop, then `dc up -d` (no rebuild needed) |
| Stop everything | `dc down` (data in Postgres and `sessions/` is kept) |
| After editing any `.py` or `.html` file | `dc up -d --build liveminutes-bridge` (seconds) |
| See sessions / transcripts | http://localhost:8776/live |
| Bridge log only, last 5 min | `dc logs --since 5m liveminutes-bridge` |

Offline tests (consent replies, vouching, chat formatting, live view; no meeting or Groq needed):
```bash
dc build liveminutes-bridge
docker run --rm -v "$(pwd)/tests:/app/tests:ro" --entrypoint python liveminutes-bridge:dev -m unittest tests.test_consent tests.test_live   # Windows Git Bash: $(pwd -W)
```

## 1.8 Troubleshooting

| Symptom | Cause / fix |
|---|---|
| `Groq 403 ... Access denied. Please check your network settings.` | A VPN (or datacenter network) is on. Groq blocks those IPs. Turn the VPN off; no restart needed. Pieces that failed are lost. |
| `attendee-worker-local` exits, log says `bash\r: No such file or directory` | Attendee was cloned with Windows line endings. In `attendee/`: `git config core.autocrlf false && git rm -q --cached -r . && git reset -q --hard`, then `dc build` and `dc up -d`. |
| Bot never shows up in the lobby | Guest/anonymous join is blocked for that meeting or tenant. Check `dc logs attendee-worker-local`. Try a personal account. |
| `send_bot.sh` returns `401` / `Invalid token` | `ATTENDEE_API_KEY` in the repo's `.env` is empty or stale. Run `bash make_account.sh <email>` again. |
| Consent never completes | Someone (or a room/bot) hasn't been covered. The bot reminds after 2 min and leaves after 4. Answer for rooms/bots with `<name> yes`. |
| `make_certs.sh` fails on Windows with a subject error | Run it from Git Bash, not PowerShell. |
| `./make_certs.sh: permission denied` (macOS/Linux) | The scripts are committed without the executable bit. Run them with `bash`, e.g. `bash make_certs.sh`. |
| `Bind for 127.0.0.1:8000 failed: port is already allocated` | Another container or program uses port 8000. Find it with `docker ps` (look for `:8000->`) and stop it, then `dc up -d` again. |
| `liveminutes-bridge` keeps restarting, log says `GROQ_API_KEY is missing` | Put your Groq key in the repo's `.env`, then `dc up -d liveminutes-bridge`. The live view (port 8776) is served by the bridge, so it is down until then. |

**Without Docker (bridge on the host).** For quick debugging you can run `bridge.py` directly instead of the container: `uv venv --python 3.12 .venv && uv pip install --python .venv/bin/python -r ../requirements.txt`, then `ATTENDEE_URL=http://localhost:8000 .venv/bin/python bridge.py`, and send bots with `BRIDGE_HOST=host.docker.internal bash send_bot.sh <link>`. Stop the bridge container first (`dc stop liveminutes-bridge`); don't run both at once.

## 1.9 Known gaps

- Live tests so far: Meet (~1 min, one person on two devices) and Teams (3 short calls, one person, 2026-11-06). A 10+ minute test with two real people is still needed.
- Teams two-speaker labelling and room/bot vouching are untested live (vouching is covered by `tests/test_consent.py`).
- A piece Groq rejects (e.g. 403 on VPN) is dropped, not retried.
- Whisper still produces "Thank you." on noisy Teams audio. A VAD (e.g. Silero) before upload would fix this.
- Attendee's local mode runs all bots in one worker. The cloud deployment runs bots on separate, autoscaled bot servers (see [7. Infra](PROJECT.md#7-infra) and [deploy/README.md](../deploy/README.md)).
- Licence: Attendee is Elastic License 2.0. Building on it is fine, but we can't host Attendee itself as a service for others.
