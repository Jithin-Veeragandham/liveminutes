"""All bridge settings in one place. After editing: dc up -d --build liveminutes-bridge"""

import os
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
ENV_FILE = HERE.parent / ".env"  # shared by the whole repo

# Secrets (GROQ_API_KEY, ATTENDEE_API_KEY) come from the repo's .env, see .env.example.
# In Docker, compose passes them in as environment variables instead.
if ENV_FILE.exists():
    for line in ENV_FILE.read_text().splitlines():
        if "=" in line and not line.startswith("#"):
            key, value = line.split("=", 1)
            os.environ.setdefault(key.strip(), value.strip())

GROQ_API_KEY = os.environ.get("GROQ_API_KEY", "")
ATTENDEE_API_KEY = os.environ.get("ATTENDEE_API_KEY", "")

# ---- Where things are ----
# Defaults are for Docker. Running bridge.py on your own machine: set ATTENDEE_URL=http://localhost:8000.
ATTENDEE_URL = os.environ.get("ATTENDEE_URL", "http://attendee-app-local:8000")
BIND_HOST = os.environ.get("BIND_HOST", "127.0.0.1")  # the Docker image sets 0.0.0.0
WS_PORT = 8775          # audio from the bot, wss:// (Attendee only streams to TLS websockets)
WEBHOOK_PORT = 8776     # webhooks from Attendee + the live view, plain http://
CERT_DIR = HERE / "certs"         # made by make_certs.sh
SESSIONS_DIR = HERE / "sessions"  # one folder per bot: transcript.txt, pieces.jsonl, consent.jsonl, ...
LIVE_VIEW_URL = "http://localhost:8776"  # posted in the meeting chat as <url>/live/<bot_id>; "" = don't post
# Also post the organizer's own link (<LIVE_VIEW_URL>/live/<bot_id>) in the chat. The cloud turns it off: there the
# participants' link is the site, and a signed-in organizer who opens it goes on to their view (deploy/vm/Caddyfile).
ORGANIZER_LINK_IN_CHAT = os.environ.get("ORGANIZER_LINK_IN_CHAT", "1") != "0"
# The bridge as the bot (inside Docker) reaches it. Used by the live view's "Send bot" tab, like send_bot.sh.
# Bridge running on your own machine instead of in Docker: BRIDGE_HOST=host.docker.internal
BRIDGE_HOST = os.environ.get("BRIDGE_HOST", "liveminutes-bridge")

# ---- Groq speech-to-text (free tier: 20 requests/min, 7,200 audio-seconds/hour, 10 s billed minimum) ----
GROQ_URL = "https://api.groq.com/openai/v1/audio/transcriptions"
GROQ_MODEL = "whisper-large-v3-turbo"
# Groq's limits are 20/min AND 7,200 billed s/hour, so bursts above 12/min are fine as long as the
# hour's audio budget holds. Meetings of 3-5 people needed up to 16 uploads/min (Nov 2026 logs):
# with the old flat 12/min, lines queued for up to 50 s.
RPM_LIMIT = 19             # uploads per rolling minute across all speakers (Groq: 20)
AUDIO_S_PER_HOUR = 7000    # billed audio-seconds per rolling hour (Groq: 7,200; each upload >= 10 s)
BILLED_MIN_S = 10          # Groq bills every upload as at least this long
MAX_IN_FLIGHT = 3          # uploads running at the same time
# Also: 2,000 uploads per day (x-ratelimit-remaining-requests in pieces.jsonl). A 30 min meeting used ~320.
# Whisper invents these on near-silence; dropped when Groq also thinks it may not be speech.
HALLUCINATIONS = {"thank you.", "thanks for watching!", "thank you for watching.", "you", "bye.", "."}

# ---- Cutting live audio into pieces for upload ----
RATE = 16000           # samples per second (16-bit mono), what Attendee sends and Whisper wants
SPEECH_DBFS = -45.0    # a chunk louder than this counts as speech
MIN_VOICED_MS = 300    # a piece with less speech than this is a click or noise: skipped
PAUSE_MS = 700         # this much quiet ends a piece...
MIN_PIECE_S = 2.0      # ...once it is at least this long
END_OF_TURN_MS = 1500  # this much quiet ends even a short piece
MAX_PIECE_S = 10.0     # cut here at the latest (Groq bills 10 s anyway)
MAX_MERGED_S = 25.0    # pieces that queued up behind the rate limit are merged up to this length
PREROLL_MS = 200       # keep this much audio from just before speech starts

# ---- Transcript ----
MERGE_GAP_MS = 3000    # same speaker, pause up to this: one transcript line (0 = one line per piece)
LABEL_GRACE_MS = 1200  # Teams: wait this long after a piece for late "who is speaking" webhooks
MIN_TALK_MS = 400      # Teams: someone must talk this long in a piece (and 25% of it) to be named

# ---- Consent ----
CONSENT_REQUIRED = "--no-consent" not in sys.argv  # bridge.py --no-consent records without asking (tests)
# Environment variables only so tests/consent_sim.py can use short timers.
REMIND_AFTER_S = int(os.environ.get("CONSENT_REMIND_S", 120))  # remind people who haven't answered
LEAVE_AFTER_S = int(os.environ.get("CONSENT_LEAVE_S", 240))    # then the bot leaves

# ---- Shared live view for participants (ui/, see docs/UI.md) ----
# Where participants open the meeting page, e.g. a Cloudflare quick tunnel: https://<random>.trycloudflare.com
# "" = localhost only (the organizer view says so). tunnel.sh can also set it while the bridge runs.
PUBLIC_BASE_URL = os.environ.get("PUBLIC_BASE_URL", "").strip().rstrip("/")
# Cloud deployment only (deploy/): the login proxy sends this secret with requests from signed-in organizers, so
# they reach the organizer pages through it (ui/access.is_signed_in_organizer). Empty on a laptop.
ORGANIZER_PROXY_SECRET = os.environ.get("ORGANIZER_PROXY_SECRET", "")
VIEW_ACCESS_DAYS = float(os.environ.get("VIEW_ACCESS_DAYS", 7))  # the access code stops working this long after the meeting
UI_SECRET = os.environ.get("UI_SECRET", "")  # signs viewer cookies; "" = a random key kept in sessions/.ui_secret

# ---- Live notes: summary + action items from the LLM during the meeting (notes.py) ----
# Uses 2_summarization/llm/summarizer.py. Provider, model and key come from the repo's .env
# (LIVEMINUTES_LLM_PROVIDER, LIVEMINUTES_LLM_MODEL, GEMINI_API_KEY or ANTHROPIC_API_KEY; see .env.example).
NOTES_ENABLED = os.environ.get("LIVE_NOTES", "1") != "0"   # LIVE_NOTES=0 in .env turns them off
NOTES_INTERVAL_S = 30      # one update per 30 s of meeting: the new lines + the notes so far (the default)
# The choices in Send bot, per meeting. 120 s is what the test evals measured (RELEASE_PLAN.md) and uses a quarter
# of the calls; 30 s updates the page sooner.
NOTES_INTERVALS = (30, 120)
NOTES_INTERVAL_RECOMMENDED = 120
NOTES_SETTLE_MS = 5000     # lines from the last 5 s wait for the next update (they can still arrive out of order)
# Our own caps, shown as the rate-limit bars on the live page. At one call per 30 s a meeting uses ~2/min
# and ~120/hour. Set these to your key's real free-tier limits (Google AI Studio > Usage) if they are lower.
NOTES_RPM_LIMIT = 10       # calls per rolling minute, all meetings together (updates wait if reached)
NOTES_RPD_LIMIT = 1000     # calls per rolling day, shown on the page only
# Where the summarization code is (llm/summarizer.py): the repo's 2_summarization/ when run from the repo, ./summarization/ in Docker.
SUMMARIZATION_DIR = (HERE.parent / "2_summarization" if (HERE.parent / "2_summarization").is_dir()
                     else HERE / "summarization")
# Where the action-item code is (baselines/rules.py): the repo's 3_action_items/, ./action_items/ in Docker.
ACTION_ITEMS_DIR = (HERE.parent / "3_action_items" if (HERE.parent / "3_action_items").is_dir()
                    else HERE / "action_items")
# Which engine writes the live notes:
#   llm       the LLM summarizer (Gemini): the release system
#   baseline  TextRank (tuned) for the summary + the phrase rules for action items: deterministic, no API calls,
#             no key, no quota. The rollback: switch to it with deploy/scripts/notes_engine.sh baseline (or the
#             "Notes engine" GitHub Action, or POST /live/api/notes-engine) while the bridge runs, no restart.
# The last switch is kept in sessions/.notes_engine and wins over this default.
NOTES_ENGINE = os.environ.get("LIVE_NOTES_ENGINE", "llm")
NOTES_ENGINES = ("llm", "baseline")
# Gemini keys the organizer can pick from when sending the bot (Send bot dialog: "Gemini key"), per meeting.
# free: GEMINI_API_KEY (free tier, ~500 calls/day); paid: GEMINI_API_KEY_PAID (billed, no daily cap).
# Only the ones set are offered. LIVE_NOTES_GEMINI_KEY: the default choice.
GEMINI_KEYS = {name: os.environ.get(var, "") for name, var in (("free", "GEMINI_API_KEY"), ("paid", "GEMINI_API_KEY_PAID"))}
GEMINI_KEY_DEFAULT = os.environ.get("LIVE_NOTES_GEMINI_KEY", "free")
