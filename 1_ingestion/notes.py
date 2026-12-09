"""Live meeting notes: a running summary + action items, updated during the meeting by the LLM summarizer.

Every NOTES_INTERVAL_S (settings.py) the transcript lines that came in since the last update go to the LLM
together with the notes so far (2_summarization/llm/summarizer.py, the same code as the offline command), and
the updated notes replace the old ones. One LLM call at a time for the whole bridge, and never more than
NOTES_RPM_LIMIT calls in a minute.

sessions/<bot_id>/notes.json   the latest notes + a log of every call (what was sent, how long it took, tokens)

The live view shows the summary, the action items, a countdown to the next update, the rate-limit use and
the call log (live_view.notes_view).
"""

import asyncio
import importlib.util
import json
import sys
import time
from collections import deque

import settings
from session import mmss, now_ms

MAX_HISTORY = 200   # calls kept in notes.json / shown on the page


def load_summarizer():
    """(llm_summarizer module, the summarization settings module). The summarization folder has its own
    settings.py, which would clash with ours by name, so that one is loaded under another name."""
    folder = settings.SUMMARIZATION_DIR
    if str(folder) not in sys.path:
        sys.path.append(str(folder))   # appended: our own settings.py stays first on the path
    from llm import summarizer as llm_summarizer
    spec = importlib.util.spec_from_file_location("summarization_settings", folder / "settings.py")
    summ = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(summ)
    return llm_summarizer, summ


def saved_engine():
    """The engine chosen by the last switch (sessions/.notes_engine), or None."""
    try:
        engine = (settings.SESSIONS_DIR / ".notes_engine").read_text().strip()
    except OSError:
        return None
    return engine if engine in settings.NOTES_ENGINES else None


def meta_of(s):
    """The meeting's meta.json (written by Send bot: Gemini key, update interval), {} if none."""
    try:
        meta = json.loads((s.dir / "meta.json").read_text())
        return meta if isinstance(meta, dict) else {}
    except (OSError, ValueError, AttributeError):
        return {}


class NotesState:
    """One meeting's notes and update bookkeeping."""

    def __init__(self, summarizer):
        self.summarizer = summarizer     # llm_summarizer.LLMSummarizer or notes_baseline.BaselineSummarizer
        self.notes = None                # llm_summarizer.Notes, None until the first update
        self.part = 0                    # updates done
        self.sent_until_ms = 0           # the latest start of a line sent so far
        self.sent = set()                # (start ms, speaker, text) of every line sent. A line transcribed late
                                         # (Groq backlog, retries) that starts before sent_until_ms is still sent
                                         # next time; with only a time watermark it was skipped for good.
        self.next_due_ms = None          # when the next update runs
        self.busy = False                # a call is running now
        self.busy_since_ms = None        # when it started (the page says "delayed" if it runs long)
        self.error = None                # the last call's error, cleared by the next good one
        self.updated_ms = None
        self.history = []                # one dict per call (or skipped update), newest last
        self.lines = []                  # every line sent so far (the baseline engine re-reads them all)
        self.key = None                  # Gemini key name for this meeting ("free" / "paid")
        self.interval_s = settings.NOTES_INTERVAL_S   # seconds between updates, picked when the bot was sent
        self.provider = None             # the provider its summarizer uses (usage / tokens per update)
        self.context = []                # last lines of the previous update, sent again as context


class LiveNotes:
    """Runs the note updates for every session of the bridge."""

    def __init__(self, provider=None, engine=None):
        self.enabled, self.reason = False, ""
        self.calls = deque()             # time (ms) of every LLM call in the last 24 h, for the rate bars
        self.lock = asyncio.Lock()       # one call at a time across all meetings
        self.tokens = {"input": 0, "output": 0}
        self.sessions = {}               # every session that has notes, for a switch of engine
        self.llm_provider = provider     # tests pass a fake one (then used for every key)
        self.providers = {}              # Gemini key name ("free" / "paid") -> provider, made on first use
        self.engine = None
        if not settings.NOTES_ENABLED:
            self.reason = "turned off (LIVE_NOTES=0)"
            return
        try:
            self.mod, summ = load_summarizer()
            self.cfg = dict(summ.LLM, **summ.live_length(),
                            chunk_seconds=settings.NOTES_INTERVAL_S, min_seconds_between_calls=0)
        except Exception as e:           # summarizer code missing or broken: the bridge still runs, the page says why
            self.reason = f"{type(e).__name__}: {e}"
            return
        self.set_engine(engine or saved_engine() or settings.NOTES_ENGINE, save=False)

    def set_engine(self, engine, save=True):
        """Switch the engine that writes the notes, for every meeting, from its next update. A switch replaces
        a running meeting's notes: the baseline rebuilds them from the whole transcript so far (the LLM's summary
        and action items are gone), and the LLM goes on from the notes as they are (the baseline's), so items it
        wrote before a switch to the baseline don't come back. Items a person edited, approved or deleted are
        kept (the edit log freezes them, ui/editlog.py)."""
        if engine not in settings.NOTES_ENGINES:
            raise ValueError(f"engine must be one of {', '.join(settings.NOTES_ENGINES)}")
        if not hasattr(self, "mod"):     # notes turned off or the code is missing
            raise RuntimeError(f"live notes are off: {self.reason}")
        self.enabled, self.reason = False, ""
        try:
            if engine == "baseline":
                import notes_baseline
                self.baseline_modules = notes_baseline.load_modules()
                self.provider, self.model = notes_baseline.NoProvider(), notes_baseline.NAME
            else:
                self.provider = self.provider_for(self.default_key())
                self.model = f"{self.provider.name}:{self.cfg['model']}"
            self.enabled = True
        except SystemExit as e:          # e.g. no API key: the bridge still runs, the page says why
            self.reason = str(e)
        except ModuleNotFoundError as e:  # e.g. the Anthropic provider in the bridge image, which has no SDK
            self.reason = (f"{e}. The bridge image runs Gemini: set LIVEMINUTES_LLM_PROVIDER=gemini and "
                           "GEMINI_API_KEY in the repo's .env, then dc up -d")
        except Exception as e:           # summarizer code missing or broken: same
            self.reason = f"{type(e).__name__}: {e}"
        self.engine = engine
        for s in list(self.sessions.values()):
            if s.notes is not None:
                s.notes.summarizer = self.make_summarizer(s.notes) if self.enabled else None
                s.notes.error = None
                s.touch()
        if save:
            path = settings.SESSIONS_DIR / ".notes_engine"
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(engine)
        return self.status()

    def status(self):
        return {"engine": self.engine, "enabled": self.enabled, "model": getattr(self, "model", ""),
                "reason": self.reason, "gemini_keys": self.gemini_keys(), "gemini_key_default": self.default_key()}

    # ---------- Gemini keys (free / paid), chosen per meeting ----------
    def gemini_keys(self):
        """The key names that are set (the Send bot dialog offers these)."""
        return [k for k, v in settings.GEMINI_KEYS.items() if v]

    def default_key(self):
        keys = self.gemini_keys()
        return settings.GEMINI_KEY_DEFAULT if settings.GEMINI_KEY_DEFAULT in keys else (keys[0] if keys else "free")

    def key_of(self, s):
        """The key picked for this meeting when the bot was sent (meta.json "gemini_key"), else the default."""
        key = meta_of(s).get("gemini_key")
        return key if key in self.gemini_keys() else self.default_key()

    @staticmethod
    def interval_of(s):
        """Seconds between updates picked for this meeting in Send bot (meta.json "notes_interval_s"), else 30."""
        v = meta_of(s).get("notes_interval_s")
        return v if v in settings.NOTES_INTERVALS else settings.NOTES_INTERVAL_S

    def provider_for(self, key):
        if self.llm_provider is not None:
            return self.llm_provider
        if key not in self.providers:
            from llm.providers import make_provider
            api_key = settings.GEMINI_KEYS.get(key) if self.cfg["provider"] == "gemini" else None
            self.providers[key] = make_provider(dict(self.cfg, api_key=api_key))
        return self.providers[key]

    def make_summarizer(self, st):
        if self.engine == "baseline":
            import notes_baseline
            st.provider = notes_baseline.NoProvider()
            return notes_baseline.BaselineSummarizer(self.mod, st.lines, self.baseline_modules)
        st.provider = self.provider_for(st.key)
        return self.mod.LLMSummarizer(self.cfg, provider=st.provider)

    def state(self, s):
        if s.notes is None:
            s.notes = NotesState(None)
            s.notes.key = self.key_of(s)
            s.notes.interval_s = self.interval_of(s)
            s.notes.summarizer = self.make_summarizer(s.notes)
        self.sessions[s.bot_id] = s
        return s.notes

    def calls_since(self, ms):
        return sum(1 for t in self.calls if t >= ms)

    async def watch(self, sessions):
        """Background job: check every session once a second, update the ones that are due."""
        while True:
            for s in list(sessions.values()):
                try:
                    await self.maybe_update(s)
                except Exception as e:   # never let one meeting stop the loop
                    print(f"notes: {s.bot_id}: {type(e).__name__}: {e}", flush=True)
            await asyncio.sleep(1)

    async def maybe_update(self, s, final=False):
        """Send the new lines if an update is due. final=True (the meeting ended): send what's left now."""
        if not self.enabled or s.declined or s.t0_ms is None:
            return
        if getattr(s, "demo", False) and self.engine == "llm":   # Demo: scripted notes. The baseline (rollback) runs
            return                                               # on a Demo like on a real meeting: no API calls
        if getattr(s, "finished", False) and not final:   # the meeting ended (or was stopped): finish() did the last
            return
        st = self.state(s)
        now = now_ms()
        if st.next_due_ms is None:       # first update one interval after the first audio
            st.next_due_ms = s.t0_ms + st.interval_s * 1000
            s.touch()
        if st.busy or (now < st.next_due_ms and not final):
            return
        if self.engine == "llm" and self.calls_since(now - 60_000) >= settings.NOTES_RPM_LIMIT:
            st.next_due_ms = now + 5_000   # our own per-minute cap: try again shortly
            s.touch()
            return
        # Lines still being transcribed can land slightly out of order, so leave the last few seconds for next time.
        settle = 0 if final else settings.NOTES_SETTLE_MS
        new = sorted(l for l in s.lines if (l[0], l[2], l[3]) not in st.sent and l[0] <= now - settle)
        st.next_due_ms = now + st.interval_s * 1000
        if not new:
            if not final:
                self.log(st, {"status": "skipped", "note": "no new speech since the last update"})
                s.touch()
            return
        await self.update(s, st, new)

    async def update(self, s, st, new):
        Line = self.mod.Line
        chunk = [Line(who, (start - s.t0_ms) / 1000, text) for start, _, who, text in new]
        provider = st.provider
        before = dict(provider.usage)
        entry = {"from": mmss(new[0][0] - s.t0_ms), "to": mmss(new[-1][0] - s.t0_ms), "lines": len(chunk),
                 "words": sum(len(l.text.split()) for l in chunk), "sent": st.summarizer.as_transcript(chunk)}
        st.busy, st.busy_since_ms = True, now_ms()
        s.touch()
        started = time.monotonic()
        try:
            async with self.lock:
                if self.engine == "llm":
                    self.calls.append(now_ms())
                while self.calls and self.calls[0] < now_ms() - 86_400_000:
                    self.calls.popleft()
                before_notes = st.notes or self.mod.Notes()
                if self.engine == "llm" and any(hasattr(a, "owner_hint") for a in before_notes.action_items):
                    import notes_baseline        # back on the LLM after the baseline: it reads task, owner, due only
                    before_notes = notes_baseline.plain(before_notes, self.mod)
                notes = await asyncio.to_thread(st.summarizer.update, before_notes, chunk, st.part + 1,
                                                None, st.context)
        except SystemExit as e:          # no API key, or it was rejected: stop the notes (the page says why;
                                         # notes_engine.sh baseline turns them back on without a key)
            st.error = str(e)[:300]
            entry.update(status="error", error=st.error)
            self.enabled, self.reason = False, str(e)
        except Exception as e:           # LLMError, network, ...: keep the old notes, resend these lines next time
            st.error = str(e)[:300]
            entry.update(status="error", error=st.error)
        else:
            st.notes, st.error, st.updated_ms = notes, None, now_ms()
            st.part += 1
            st.lines += chunk
            st.sent.update((l[0], l[2], l[3]) for l in new)
            st.sent_until_ms = max(st.sent_until_ms, new[-1][0])
            st.context = chunk[-self.cfg.get("context_lines", 0):] if self.cfg.get("context_lines") else []
            entry.update(status="ok", engine=self.engine, gemini_key=st.key if self.engine == "llm" else None,
                         summary_words=len(notes.summary.split()), action_items=len(notes.action_items))
        finally:
            st.busy = False
        entry["seconds"] = round(time.monotonic() - started, 2)
        entry["input_tokens"] = provider.usage.get("input_tokens", 0) - before.get("input_tokens", 0)
        entry["output_tokens"] = provider.usage.get("output_tokens", 0) - before.get("output_tokens", 0)
        self.tokens["input"] += entry["input_tokens"]
        self.tokens["output"] += entry["output_tokens"]
        self.log(st, entry)
        if not s.declined:
            self.save(s, st)
        s.touch()

    def log(self, st, entry):
        st.history.append({"time": time.strftime("%H:%M:%S"), "ms": now_ms(), "part": st.part, **entry})
        del st.history[:-MAX_HISTORY]

    def save(self, s, st):
        out = {"model": self.model, "engine": self.engine, "gemini_key": st.key, "updated_ms": st.updated_ms, "interval_s": st.interval_s,
               **(st.notes.to_dict() if st.notes else {"summary": "", "action_items": []}), "history": st.history}
        (s.dir / "notes.json").write_text(json.dumps(out, indent=1))

    async def finish(self, s):
        """The meeting ended: one last update with whatever wasn't sent yet."""
        if self.enabled and not s.declined and s.t0_ms is not None:
            st = self.state(s)
            for _ in range(30):              # wait for a call that is running now
                if not st.busy:
                    break
                await asyncio.sleep(1)
            await self.maybe_update(s, final=True)
