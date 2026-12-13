"""HTTP routes for the UI (all on the bridge's port 8776).

Pages
  /m/<id>                participant view: access code, then pick your name, then the meeting page
  /live, /live/<id>      organizer home and meeting page (the only UI: the old live.html / home.html are gone)
API (same handlers; participant = cookie + CSRF token, organizer = this computer + organizer token)
  /m/<id>/api/<action>   me, code, name, forget-name, snapshot, stream (SSE), poll (long poll), edit, create,
  /live/<id>/api/<action>  delete, undo, approve, presence, ask, ask-feedback, pause, history, export.md; organizer only: editlog, rotate-code
Live updates: the page renders from a plain GET (snapshot), then listens on the event stream. Where the stream
doesn't get through (Cloudflare quick tunnels don't support Server-Sent Events), it falls back to the long poll.
  /live/api/demo  /live/api/meetings  /live/api/public-url  /live/api/ui-config   (organizer only)
Guard (middleware)
  Requests through a tunnel or by a foreign host name may only reach /m/... and /static/... (404 otherwise).
  Every write must come from our own page (Origin), and carry the CSRF token. HTML pages get a strict CSP.
"""

import asyncio
import json
import logging
import re
import secrets
from pathlib import Path

from aiohttp import web

import settings
from live_view import BOT_ID
from ui import access, adapters, askfeedback, demo, editlog, export, hub, link_text, live_notes, view_url
from ui.meeting import Meeting, read_meta, write_meta

log = logging.getLogger("ui")
BACKGROUND = web.AppKey("ui_background", asyncio.Task)
AUTO_CLOSE = web.AppKey("ui_auto_close", asyncio.Task)
AUTO_CLOSE_EVERY_S = 60     # how often every meeting is checked for an ended edit window
_hook_tasks = set()  # running hook calls (kept so they aren't garbage-collected half-way)


async def call_hook(name, *args):
    """Call an optional adapter hook (sync functions run in a thread, async ones are awaited).
    A failing hook is logged and never breaks the page."""
    fn = getattr(adapters, name, None)
    if fn is None:
        return None
    try:
        if asyncio.iscoroutinefunction(fn):
            return await fn(*args)
        return await asyncio.get_running_loop().run_in_executor(None, fn, *args)
    except Exception:
        log.exception("adapter hook %s failed", name)
        return None


def fire_hook(name, *args):
    if getattr(adapters, name, None) is None:
        return None
    task = asyncio.get_running_loop().create_task(call_hook(name, *args))
    _hook_tasks.add(task)
    task.add_done_callback(_hook_tasks.discard)
    return task


def approval_closed(sid, rows):
    """The approval of a meeting's minutes closed: the knowledge base indexes them (adapters.minutes_approved), once
    per close. Only if somebody approved: a close with nobody's approval ("Not approved") has no record."""
    record = next((r.get("record") for r in rows or [] if r.get("op") == "close"), None)
    if record:
        return fire_hook("minutes_approved", sid, record)
    return None


def approval_reopened(sid):
    """An approval was withdrawn after the close: the minutes aren't approved any more."""
    return fire_hook("minutes_unapproved", sid)


def window_end_ms(m):
    """When the meeting's edit window ends (and its access code expires): ui/access.expires_ms. None while live."""
    return access.expires_ms(m.sid, m.live)


# Why the minutes can't be approved yet (approving and Force approve; withdrawing is always allowed).
APPROVE_WAIT = {
    "live": "You can approve the minutes once the meeting ends.",
    "final_notes": "The final notes are still being written. You can approve the minutes in a moment.",
}


def approval_wait(m):
    """None if the minutes can be approved now, else why not ("live" or "final_notes", see APPROVE_WAIT).
    Approving freezes the minutes against later LLM updates, so it waits until nothing more can come in: the
    meeting has ended (or LiveMinutes was stopped) and its last notes update is done (Bridge.on_bot_state)."""
    if m.live:
        return "live"
    final = getattr(m.s, "final_notes", None) if m.s is not None else None
    if final is not None and not final.done():
        return "final_notes"
    return None


def record_base(m, st=None, summary=None, actions=None):
    """The meeting part of an approved record (editlog adds the approval, the summary and the action items)."""
    if st is None:
        summary, actions, st = state_of(m)
    return {"meeting_id": m.sid, "title": st["meeting"]["title"], "platform": m.platform, "demo": m.demo,
            "sample": bool(summary["sample"] or actions["sample"]),
            "started_ms": m.started_ms(), "ended_ms": m.ended_ms(), "attendees": m.consented(),
            "transcript": [{k: l[k] for k in ("id", "speaker", "start", "end", "text")} for l in m.lines()]}


def state_of(m):
    """(summary source, actions source, edit-log state) of a meeting, with every item's source lines pointing at
    the meeting's current transcript lines (a line's id changes when a later piece merges into it)."""
    summary, actions = adapters.summary_source(m), adapters.actions_source(m)
    st = editlog.get(m.sid).state(summary["items"], actions["items"], m.default_title(), m.consented())
    line_of = m.line_of_piece()
    for it in st["summary"] + st["actions"]:
        ids = []
        for lid in it.get("source_line_ids") or []:
            ms = int(lid[1:]) if isinstance(lid, str) and lid[1:].isdigit() else None
            line = line_of.get(ms)
            if line and line not in ids:
                ids.append(line)
        it["source_line_ids"] = ids   # an id that is no line (any more): no chip, rather than a dead one
    return summary, actions, st


def close_if_due(m, now=None):
    """Close the approval automatically if the meeting's edit window has ended ("auto": with whoever approved by
    then). Idempotent. Returns the new log lines ([] if nothing to do). Called on every page build and write, and
    every minute for all meetings (start_background), so it happens even when nobody has the meeting open."""
    if m.live or m.declined or not m.folder.is_dir():
        return []
    log_ = editlog.get(m.sid)
    if log_.is_closed():
        return []
    end = window_end_ms(m)
    if end is None or (now or access.now_ms()) < end:
        return []
    rows = log_.close_now(lambda: state_of(m)[2], "LiveMinutes", "system", "auto", lambda: record_base(m))
    if rows:
        after = rows[0]["after"]
        log.info("minutes %s: the edit window ended; approval closed automatically (approved by %s of %s)",
                 m.sid, len(after["approved_by"]), len(after["attendees"]))
        try:
            approval_closed(m.sid, rows)
        except RuntimeError:   # no event loop (a script): the knowledge base rebuilds from all_approved_minutes()
            pass
    return rows

HERE = Path(__file__).parent
STATIC, TEMPLATES = HERE / "static", HERE / "templates"
PUBLIC_PATHS = re.compile(r"^/(m/[A-Za-z0-9_-]{1,64}(/[A-Za-z0-9._-]*)*|static/[A-Za-z0-9._/-]+|favicon\.ico)$")
ORGANIZER_PAGE = re.compile(r"^/live/([A-Za-z0-9_-]{1,64})$")
WRITES = {"POST", "PUT", "PATCH", "DELETE"}
STREAM_HEARTBEAT_S = 15   # a "ping" event at least this often, so the page can tell a silent stream from a live one
POLL_WAIT_S = 20          # a long poll waits this long for a change (Cloudflare closes requests after 100 s)
STREAM_HEADERS = {"Content-Type": "text/event-stream; charset=utf-8", "Cache-Control": "no-cache, no-transform",
                  "X-Accel-Buffering": "no", "Content-Encoding": "identity"}
SECURITY_HEADERS = {"X-Content-Type-Options": "nosniff", "Referrer-Policy": "same-origin",
                    "X-Frame-Options": "DENY", "Permissions-Policy": "camera=(), microphone=(), geolocation=()"}


def fail(status, state, message, **extra):
    """An error the page can show: {"state", "error", ...} with an HTTP status."""
    body = json.dumps({"state": state, "error": message, **extra})
    exc = {400: web.HTTPBadRequest, 401: web.HTTPUnauthorized, 403: web.HTTPForbidden, 404: web.HTTPNotFound,
           409: web.HTTPConflict, 410: web.HTTPGone, 429: web.HTTPTooManyRequests, 502: web.HTTPBadGateway}[status]
    headers = {"Retry-After": str(extra["retry_after"])} if "retry_after" in extra else None
    return exc(text=body, content_type="application/json", headers=headers)


class Viewer:
    def __init__(self, role, name, payload=None):
        self.role, self.name, self.payload = role, name, payload

    @property
    def can_edit(self):
        return bool(self.name)

    @property
    def key(self):
        return f"{self.role}:{self.name}:{(self.payload or {}).get('k', '')}"

    def csrf(self):
        return access.ORGANIZER_TOKEN if self.role == "organizer" else access.csrf_for(self.payload or {})

    def info(self):
        return {"role": self.role, "name": self.name, "can_edit": self.can_edit, "csrf": self.csrf()}


# Which meetings Ask may answer from (THREAT_MODEL.md, threat #7; specification AC5). Anyone with the link and code
# is a participant, guests included, and a name is not a login, so a participant gets answers from this meeting's
# approved minutes only. The organizer keeps every approved meeting (and the demo set).
PARTICIPANT_ASK_NOTE = ("Answers come only from this meeting's approved minutes, once everyone has approved them. "
                        "Other meetings are not searched.")


def ask_scope(m, v):
    """None = every approved meeting (the organizer); else the set of meeting ids this viewer may ask about."""
    return None if v.role == "organizer" else {m.sid}


def ask_info_for(v):
    """The Ask panel's note and suggested questions for this viewer. The suggestions are about the demo meetings,
    which a participant can't search, so a participant gets none."""
    info = adapters.ask_info()
    if v.role == "organizer" or info.get("sample"):
        return info
    return {**info, "note": PARTICIPANT_ASK_NOTE, "suggestions": []}


# ================= pages =================

def page(template, title, entry, config, body_class=""):
    nonce = secrets.token_urlsafe(16)
    cfg = json.dumps(config).replace("<", "\\u003c").replace(">", "\\u003e").replace("&", "\\u0026")
    html = (TEMPLATES / template).read_text()
    for key, value in {"NONCE": nonce, "TITLE": title, "ENTRY": entry, "CONFIG": cfg, "BODY_CLASS": body_class}.items():
        html = html.replace("{{" + key + "}}", value)
    csp = (f"default-src 'self'; script-src 'self' 'nonce-{nonce}'; style-src 'self'; img-src 'self' data: blob:; "
           "font-src 'self'; connect-src 'self'; object-src 'none'; base-uri 'none'; frame-ancestors 'none'; "
           "form-action 'self'")
    return web.Response(text=html, content_type="text/html",
                        headers={"Content-Security-Policy": csp, "Cache-Control": "no-store", **SECURITY_HEADERS})


def setup(app, bridge):
    sessions = bridge.sessions

    # ---------- helpers ----------
    def meeting(request):
        sid = request.match_info["sid"]
        if not BOT_ID.match(sid):
            raise fail(404, "not_found", "No such meeting.")
        return Meeting(bridge, sid)

    def participant(request, m):
        """The viewer behind the cookie, after checking the meeting may still be opened."""
        if not m.exists:
            raise fail(404, "not_found", "This meeting doesn't exist (or was deleted).")
        if m.declined:
            raise fail(410, "declined", "Recording was stopped at a participant's request, and the notes were deleted.")
        record = access.read_record(m.sid)
        if record is None:
            raise fail(403, "not_shared", "This meeting isn't shared yet: the link and code are posted in the meeting "
                                          "chat once everyone has agreed to recording.")
        expires = access.expires_ms(m.sid, m.live)
        if expires is not None and access.now_ms() > expires:
            raise fail(410, "expired", "These live notes have expired.")
        payload = access.read_cookie(m.sid, request.cookies.get(access.cookie_name(m.sid), ""))
        if not payload or payload.get("g") != record.get("generation"):
            raise fail(401, "need_code", "Enter the access code from the meeting chat.")
        name = payload.get("n")
        return Viewer("participant", name if name in m.consented() else None, payload)

    def organizer(request, m):
        if not m.exists:
            raise fail(404, "not_found", "No such meeting.")
        name = " ".join(request.headers.get("X-LM-Name", "").split())[:80] or "Organizer"
        return Viewer("organizer", name if name in set(m.consented()) | {"Organizer"} else "Organizer")

    def viewer_for(request, m):
        return organizer(request, m) if request.path.startswith("/live/") else participant(request, m)

    def editable(m, v, request):
        if not v.can_edit:
            raise fail(403, "need_name", "Pick your name to edit.")
        if request.headers.get("X-CSRF-Token") != v.csrf():
            raise fail(403, "csrf", "Your session is out of date. Reload the page.")
        if m.declined:
            raise fail(410, "declined", "This meeting was deleted.")
        wait = access.EDITS.hit((m.sid, v.key))
        if wait:
            raise fail(429, "rate_limited", "You're saving very fast. Try again in a moment.", retry_after=wait)

    async def body_of(request, limit=20_000):
        if request.content_type != "application/json":
            raise fail(400, "bad_request", "Send JSON.")
        if (request.content_length or 0) > limit:
            raise fail(400, "bad_request", "Too big.")
        try:
            body = await request.json()
        except ValueError:
            raise fail(400, "bad_request", "Bad JSON.") from None
        if not isinstance(body, dict):
            raise fail(400, "bad_request", "Bad JSON.")
        return body

    def snapshot(m, v):
        close_if_due(m)
        summary, actions, st = state_of(m)
        status, waiting = m.status()
        record = access.read_record(m.sid)
        url, public = view_url(m.sid)
        code = access.CODES.get(m.sid)
        log = editlog.get(m.sid)
        run = demo.RUNS.get(m.sid)
        snap = {
            "session": {
                "id": m.sid, "title": st["meeting"]["title"], "title_version": st["meeting"]["version"],
                "platform": m.platform, "demo": m.demo, "status": status, "waiting": waiting,
                "paused_by": getattr(m.s, "paused_by", None) if m.live else None,
                "started_ms": m.started_ms(), "ended_ms": m.ended_ms(), "server_ms": access.now_ms(),
                "expires_ms": access.expires_ms(m.sid, m.live) if record else None,
                "window_end_ms": window_end_ms(m),   # the edit window: the approval closes by itself then
                # null: the minutes can be approved now; "live" / "final_notes": not yet (approval_wait)
                "approve_wait": approval_wait(m),
                "shared": record is not None, "minutes": st["minutes"],
                "share": {"url": url, "public": public, "code": access.pretty(code) if code else None,
                          # posted | no_public_url (recording started without a tunnel: nothing posted)
                          # | failed (Attendee refused the message) | None (not yet)
                          "chat": read_meta(m.sid).get("chat_link")},
                "dropped_lines": run.dropped if run else 0,
                # the LLM's live notes: last/next update, running, delayed, errors (+ each update, organizer only)
                "llm": live_notes.status(m, adapters.notes_job(), v.role == "organizer"),
            },
            "people": m.people(),
            "lines": m.lines(),
            "summary": {"items": st["summary"], "sample": summary["sample"], "label": summary["label"],
                        "note": summary["note"]},
            "actions": {"items": st["actions"], "sample": actions["sample"], "label": actions["label"],
                        "note": actions["note"]},
            "presence": hub.presence(m.sid),
            "me": v.info(),
            "log": {"changes": len({e["change"] for e in log.entries}), "people": log.people()},
            "ask": ask_info_for(v),
        }
        if v.role == "organizer":
            activity = m.activity()
            snap["activity"] = {"items": activity[-300:], "next": len(activity)}
        return snap

    def edited(m, v, rows):
        hub.set_editing(m.sid, v.name, None)
        hub.touch(m.sid)
        _, _, st = state_of(m)
        item = st["by_id"].get(rows[0]["item"]) if rows else None
        return web.json_response({"ok": True, "item": item, "change": rows[0]["change"] if rows else None,
                                  "minutes": st["minutes"]})

    async def guarded(coro):
        try:
            return await coro
        except editlog.Locked as e:
            raise fail(409, "locked", str(e)) from None
        except editlog.Conflict as c:
            if c.reason == "minutes_changed":
                raise fail(409, "minutes_changed", "The minutes changed since you opened them. Check them, then approve "
                                                   "again.", minutes=c.item, last_change=c.last_change) from None
            raise fail(409, "conflict", "Someone changed this while you were editing." if c.reason == "changed"
                       else "This item changed after that edit, so it can't be undone here.",
                       item=c.item, last_change=c.last_change, reason=c.reason) from None
        except editlog.Invalid as e:
            raise fail(400, "invalid", str(e)) from None
        except editlog.NotFound as e:
            raise fail(404, "not_found", str(e)) from None

    # ---------- participant-only steps ----------
    async def me(request):
        m = meeting(request)
        try:
            v = participant(request, m)
        except web.HTTPException as e:
            return web.Response(status=200, text=e.text, content_type="application/json")
        out = {"state": "ok" if v.name else "need_name", **v.info()}
        if not v.name:
            out["people"] = m.consented()
        return web.json_response(out)

    async def enter_code(request):
        m = meeting(request)
        body = await body_of(request, 2000)
        ip = access.client_ip(request)
        wait = access.CODE_PER_IP.hit((m.sid, ip)) or access.CODE_PER_MEETING.hit(m.sid)
        if wait:
            raise fail(429, "rate_limited", f"Too many tries. Wait {max(1, round(wait / 60))} min and try again.",
                       retry_after=wait)
        try:
            participant(request, m)
        except web.HTTPException as e:
            if json.loads(e.text)["state"] != "need_code":
                raise
        if not access.check_code(m.sid, body.get("code")):
            raise fail(401, "wrong_code", "That code isn't right. Check the meeting chat and try again.")
        record = access.read_record(m.sid)
        value, payload = access.make_cookie(m.sid, record["generation"])
        r = web.json_response({"state": "need_name", "people": m.consented(), "csrf": access.csrf_for(payload)})
        set_cookie(r, request, m.sid, value)
        return r

    async def pick_name(request):
        m = meeting(request)
        v = participant(request, m)
        if request.headers.get("X-CSRF-Token") != v.csrf():
            raise fail(403, "csrf", "Your session is out of date. Reload the page.")
        name = (await body_of(request, 2000)).get("name")
        if name not in m.consented():
            raise fail(400, "invalid", "Pick a name from the list of people who agreed to recording.")
        value, payload = access.make_cookie(m.sid, v.payload["g"], name=name, nonce=v.payload["k"])
        r = web.json_response({"state": "ok", **Viewer("participant", name, payload).info()})
        set_cookie(r, request, m.sid, value)
        return r

    async def forget_name(request):
        m = meeting(request)
        v = participant(request, m)
        if request.headers.get("X-CSRF-Token") != v.csrf():
            raise fail(403, "csrf", "Your session is out of date. Reload the page.")
        value, payload = access.make_cookie(m.sid, v.payload["g"], nonce=v.payload["k"])
        r = web.json_response({"state": "need_name", "people": m.consented(), "csrf": access.csrf_for(payload)})
        set_cookie(r, request, m.sid, value)
        return r

    def set_cookie(response, request, sid, value):
        """The cookie outlives the code on purpose: every request checks it against the code's generation
        and expiry, so it stops working when they do."""
        response.set_cookie(access.cookie_name(sid), value, path=f"/m/{sid}", httponly=True, samesite="Lax",
                            secure=access.is_https(request), max_age=int((settings.VIEW_ACCESS_DAYS + 30) * 86400))

    # ---------- shared: reading ----------
    async def get_snapshot(request):
        m = meeting(request)
        return web.json_response(snapshot(m, viewer_for(request, m)))

    async def stream(request):
        m = meeting(request)
        v = viewer_for(request, m)
        resp = web.StreamResponse(headers=STREAM_HEADERS)
        await resp.prepare(request)

        async def send(event, data):
            await resp.write(f"event: {event}\ndata: {json.dumps(data, separators=(',', ':'))}\n\n".encode())

        snap = snapshot(m, v)
        # 2 KB of padding first: some proxies only start passing a stream on after a first chunk this size
        await resp.write(b":" + b" " * 2048 + b"\n\nretry: 2000\n\n")
        await send("snapshot", snap)
        parts = ("session", "people", "summary", "actions", "presence", "me", "log")

        def fingerprint(p, value):  # the server clock in "session" changes every time: not a change to send
            return json.dumps({k: x for k, x in value.items() if k != "server_ms"} if p == "session" else value, sort_keys=True)
        last = {p: fingerprint(p, snap[p]) for p in parts}
        last_lines = {l["id"]: json.dumps(l, sort_keys=True) for l in snap["lines"]}
        next_activity = snap.get("activity", {}).get("next", 0)
        hub.join(m.sid, v.name)
        try:
            while True:
                s = sessions.get(m.sid)
                await hub.wait(m.sid, hub.version(m.sid), s, s.version if s else None, STREAM_HEARTBEAT_S)
                await asyncio.sleep(0.05)  # let a burst of changes land, then send once
                m = Meeting(bridge, m.sid)
                try:
                    fresh = viewer_for(request, m)
                except web.HTTPException as e:
                    await send("revoked", json.loads(e.text))
                    break
                if fresh.name != v.name:
                    hub.leave(m.sid, v.name)
                    hub.join(m.sid, fresh.name)
                v = fresh
                snap = snapshot(m, v)
                sent = False
                for p in parts:
                    text = fingerprint(p, snap[p])
                    if text != last[p]:
                        last[p] = text
                        await send(p, snap[p])
                        sent = True
                now = {l["id"]: json.dumps(l, sort_keys=True) for l in snap["lines"]}
                upsert = [l for l in snap["lines"] if last_lines.get(l["id"]) != now[l["id"]]]
                remove = [i for i in last_lines if i not in now]
                if upsert or remove:
                    await send("lines", {"upsert": upsert, "remove": remove})
                    last_lines, sent = now, True
                if v.role == "organizer":
                    activity = m.activity(next_activity)
                    if activity:
                        next_activity += len(activity)
                        await send("activity", {"items": activity, "next": next_activity})
                        sent = True
                if not sent:
                    await send("ping", {"t": access.now_ms()})  # a real event: the page's watchdog sees it
        except (ConnectionError, asyncio.CancelledError, RuntimeError):
            pass
        finally:
            hub.leave(m.sid, v.name)
        return resp

    def poll_token(sid):
        s = sessions.get(sid)
        return f"{hub.version(sid)}.{s.version if s else 0}"

    async def poll(request):
        """Long poll: the same events as the stream, for networks where the stream doesn't get through.
        Without ?v= it answers at once with a snapshot. With ?v=<token from the last answer> it waits up to
        POLL_WAIT_S for something to change. ?after=<last line id the page has> asks for new lines only
        (and that last line again, in case it grew); an unknown id gets a full snapshot."""
        m = meeting(request)
        v = viewer_for(request, m)
        seen = request.query.get("v", "")
        hub.seen(m.sid, v.name)
        if seen and seen == poll_token(m.sid):
            s = sessions.get(m.sid)
            await hub.wait(m.sid, hub.version(m.sid), s, s.version if s else None, POLL_WAIT_S)
            await asyncio.sleep(0.05)  # let a burst of changes land
            m = Meeting(bridge, m.sid)
            v = viewer_for(request, m)  # access may have ended while we waited
        token = poll_token(m.sid)       # taken before the snapshot: a change after this shows up next time
        snap = snapshot(m, v)
        after = request.query.get("after", "")[:40]
        ids = [l["id"] for l in snap["lines"]]
        if not seen or (after and after not in ids):
            return web.json_response({"v": token, "events": [["snapshot", snap]]})
        events = [[p, snap[p]] for p in ("session", "people", "summary", "actions", "presence", "me", "log")]
        start = ids.index(after) if after else 0
        events.append(["lines", {"upsert": snap["lines"][start:], "remove": []}])
        if v.role == "organizer":
            try:
                have = max(0, int(request.query.get("act", 0)))
            except ValueError:
                have = 0
            activity = m.activity(have)
            if activity:
                events.append(["activity", {"items": activity, "next": have + len(activity)}])
        return web.json_response({"v": token, "events": events})

    async def history(request):
        m = meeting(request)
        viewer_for(request, m)
        item = request.query.get("item", "")[:40]
        return web.json_response({"item": item, "changes": editlog.get(m.sid).changes(item_id=item)})

    async def editlog_all(request):
        m = meeting(request)
        organizer(request, m)
        who = request.query.get("who") or None
        log = editlog.get(m.sid)
        return web.json_response({"changes": log.changes(who=who), "people": log.people()})

    async def export_md(request):
        m = meeting(request)
        v = viewer_for(request, m)
        snap = snapshot(m, v)
        text = export.markdown(snap, request.query.get("tz", 0), access.now_ms())
        slug = re.sub(r"[^a-z0-9]+", "-", snap["session"]["title"].lower()).strip("-")[:40] or "meeting"
        return web.Response(text=text, content_type="text/markdown", charset="utf-8",
                            headers={"Content-Disposition": f'attachment; filename="minutes-{slug}.md"'})

    # ---------- shared: writing ----------
    async def edit(request):
        m = meeting(request)
        v = viewer_for(request, m)
        editable(m, v, request)
        close_if_due(m)
        body = await body_of(request)
        log = editlog.get(m.sid)
        rows = await guarded(log.update(lambda: state_of(m)[2], v.name, v.role, str(body.get("item", ""))[:40],
                                        body.get("base_version"), body.get("changes")))
        return edited(m, v, rows)

    async def create(request):
        m = meeting(request)
        v = viewer_for(request, m)
        editable(m, v, request)
        close_if_due(m)
        body = await body_of(request)
        rows = await guarded(editlog.get(m.sid).create(lambda: state_of(m)[2], v.name, v.role,
                                                       body.get("kind", "action"), body.get("fields") or {}))
        return edited(m, v, rows)

    async def delete(request):
        m = meeting(request)
        v = viewer_for(request, m)
        editable(m, v, request)
        close_if_due(m)
        body = await body_of(request)
        rows = await guarded(editlog.get(m.sid).delete(lambda: state_of(m)[2], v.name, v.role,
                                                       str(body.get("item", ""))[:40], body.get("base_version")))
        return edited(m, v, rows)

    async def undo(request):
        m = meeting(request)
        v = viewer_for(request, m)
        editable(m, v, request)
        close_if_due(m)
        body = await body_of(request)
        rows = await guarded(editlog.get(m.sid).undo(lambda: state_of(m)[2], v.name, v.role,
                                                     str(body.get("item", ""))[:40], str(body.get("change", ""))[:40]))
        return edited(m, v, rows)

    async def approve(request):
        """The minutes' approval (editlog module doc, docs/INTEGRATION.md section 4). Body:
          {"content_version"}               the caller (an attendee) approves the minutes as they saw them
          {"withdraw": true}                 the caller takes their approval back (reopens a closed approval)
          {"close": true, "reason"?, "content_version"}   organizer only: close now with whoever has approved
        Every attendee approves separately; when the last one does, the approval closes ("everyone").
        Approving and closing wait until the meeting has ended and its last notes update is done (approval_wait):
        409 "meeting_live" / "notes_finishing" before that."""
        m = meeting(request)
        v = viewer_for(request, m)
        editable(m, v, request)
        body = await body_of(request)
        close_if_due(m)
        log_, get_state = editlog.get(m.sid), (lambda: state_of(m)[2])
        make_record = lambda: record_base(m)  # noqa: E731
        version = body.get("content_version")

        def not_yet():
            wait = approval_wait(m)
            if wait:
                raise fail(409, "meeting_live" if wait == "live" else "notes_finishing", APPROVE_WAIT[wait])

        if body.get("close") or body.get("force"):      # the organizer closes the approval early
            if v.role != "organizer":
                raise fail(403, "organizer_only", "Only the organizer can close the approval.")
            not_yet()
            reason = " ".join(str(body.get("reason") or "").split())[:300]
            rows = await guarded(log_.close(get_state, v.name, v.role, "organizer", make_record, reason, version))
            if rows:
                after = rows[0]["after"]
                log.warning("minutes %s: approval closed by the organizer (%s, %s): approved by %s; not by %s; "
                            "reason: %s", m.sid, v.name, access.signed_in_email(request) or "this computer",
                            ", ".join(after["approved_by"]) or "nobody", ", ".join(after["missing"]) or "nobody",
                            after["reason"] or "none given")
                approval_closed(m.sid, rows)
            return edited(m, v, rows)

        required = m.consented()   # everyone who agreed to the recording approves the minutes
        if required and v.name not in required:
            raise fail(403, "not_attendee", "Only the meeting's attendees approve the minutes. Pick your name in the "
                                            "meeting first." if v.role != "organizer" else
                                            "Only the meeting's attendees approve the minutes. To approve as one of "
                                            "them, pick their name in the menu at the top right.")
        if body.get("withdraw"):
            end = window_end_ms(m)
            rows, reopened = await guarded(log_.withdraw(get_state, v.name, v.role,
                                                         window_open=end is None or access.now_ms() < end))
            if reopened:
                log.info("minutes %s: %s withdrew their approval; the approval is open again", m.sid, v.name)
                approval_reopened(m.sid)
            return edited(m, v, rows)
        not_yet()
        rows = await guarded(log_.approve(get_state, v.name, v.role, version, make_record))
        if any(r.get("op") == "close" for r in rows):
            log.info("minutes %s: every attendee approved; approval closed", m.sid)
            approval_closed(m.sid, rows)
        return edited(m, v, rows)

    async def presence(request):
        m = meeting(request)
        v = viewer_for(request, m)
        if not v.can_edit or request.headers.get("X-CSRF-Token") != v.csrf():
            raise fail(403, "need_name", "Pick your name first.")
        if access.PRESENCE.hit((m.sid, v.key)):
            return web.json_response({"ok": False})
        item = (await body_of(request, 1000)).get("item")
        hub.set_editing(m.sid, v.name, str(item)[:40] if item else None)
        return web.json_response({"ok": True})

    async def ask(request):
        m = meeting(request)
        v = viewer_for(request, m)
        if request.headers.get("X-CSRF-Token") != v.csrf():
            raise fail(403, "csrf", "Your session is out of date. Reload the page.")
        wait = access.ASK.hit((m.sid, v.key))
        if wait:
            raise fail(429, "rate_limited", "Too many questions at once. Try again in a moment.", retry_after=wait)
        question = " ".join(str((await body_of(request, 4000)).get("question", "")).split())[:300]
        if not question:
            raise fail(400, "invalid", "Type a question.")
        scope = ask_scope(m, v)
        if asyncio.iscoroutinefunction(adapters.ask_source):
            answer = await adapters.ask_source(question, m, scope=scope)
        else:  # a sync ask_source (an LLM call, say) runs in a thread, so the bridge keeps serving meanwhile
            answer = await asyncio.get_running_loop().run_in_executor(
                None, lambda: adapters.ask_source(question, m, scope=scope))
        if isinstance(answer, dict) and m.exists:   # kept with the meeting, so the answer can get feedback
            answer = {**answer, "answer_id": askfeedback.record_answer(m.sid, v.name or "", v.role, question, answer)}
        return web.json_response(answer)

    async def ask_feedback(request):
        """Thumbs up / down (+ an optional comment) on an answer asked in this meeting (ui/askfeedback.py)."""
        m = meeting(request)
        v = viewer_for(request, m)
        if request.headers.get("X-CSRF-Token") != v.csrf():
            raise fail(403, "csrf", "Your session is out of date. Reload the page.")
        wait = access.ASK.hit((m.sid, v.key))
        if wait:
            raise fail(429, "rate_limited", "Too many at once. Try again in a moment.", retry_after=wait)
        body = await body_of(request, 4000)
        vote = body.get("vote")
        if vote not in askfeedback.VOTES:
            raise fail(400, "invalid", "vote must be up, down or none.")
        row = askfeedback.record_vote(m.sid, str(body.get("answer_id", ""))[:40], v.name or "", v.role, vote,
                                      body.get("comment", ""))
        if row is None:
            raise fail(404, "not_found", "That answer isn't in this meeting any more. Ask again.")
        log.info("ask feedback %s: %s on answer %s%s", m.sid, vote, row["id"], " (with a comment)" if row["comment"] else "")
        return web.json_response({"ok": True, "vote": row["vote"], "comment": row["comment"]})

    # ---------- organizer only ----------
    def organizer_write(request):
        if access.is_browser(request) and request.headers.get("X-CSRF-Token") != access.ORGANIZER_TOKEN:
            raise fail(403, "csrf", "Reload the organizer page.")

    async def rotate_code(request):
        m = meeting(request)
        organizer(request, m)
        organizer_write(request)
        if m.declined or not m.exists:
            raise fail(410, "declined", "This meeting can't be shared.")
        body = await body_of(request, 1000) if request.can_read_body else {}
        code = access.create_code(m.sid)
        url, public = view_url(m.sid)
        posted, why = False, None
        s = sessions.get(m.sid)
        if body.get("post"):
            if s is None or not m.live:
                why = "ended"
            elif not (public or m.demo):
                why = "no_public_url"  # a localhost link is no use to participants: post nothing
            else:
                # The only way the link is posted again after the first time (ui.recording_allowed).
                status = await bridge.say(s, f"New access code. {link_text(url, code)}")
                if isinstance(status, int) and not 200 <= status < 300:
                    why = "chat_failed"  # Attendee refused it
                else:
                    write_meta(m.sid, chat_link="posted")
                    posted = True
        hub.touch(m.sid)
        return web.json_response({"code": access.pretty(code), "url": url, "public": public, "posted": posted,
                                  "not_posted": why})

    async def start_demo(request):
        organizer_write(request)
        try:
            speed = float(request.query.get("speed", 1))
            until = float(request.query["until"]) if "until" in request.query else None
        except ValueError:
            speed, until = 1.0, None
        run = demo.start(bridge, speed, until)
        if request.query.get("wait"):
            for _ in range(int(120 / 0.1)):
                if run.sid in access.CODES or run.done:
                    break
                await asyncio.sleep(0.1)
        code = access.CODES.get(run.sid)
        url, public = view_url(run.sid)
        return web.json_response({"id": run.sid, "speed": run.speed, "organizer_url": f"{request.scheme}://{request.host}/live/{run.sid}",
                                  "participant_url": url, "public": public,
                                  "code": access.pretty(code) if code else None})

    async def meetings(request):
        out = []
        folders = sorted((d for d in settings.SESSIONS_DIR.glob("*") if d.is_dir() and BOT_ID.match(d.name)),
                         key=lambda d: -d.stat().st_mtime)
        for d in folders[:60]:
            m = Meeting(bridge, d.name)
            close_if_due(m)
            st = editlog.get(d.name).state([], [], m.default_title(), m.consented())
            status, waiting = m.status()
            mins = st["minutes"]
            out.append({"id": d.name, "title": st["meeting"]["title"], "demo": m.demo, "status": status,
                        "waiting": waiting, "platform": m.platform, "started_ms": m.started_ms(),
                        "changed_ms": m.changed_ms(), "people": m.consented(), "lines": len(m.rows()),
                        "shared": access.read_record(d.name) is not None,
                        "approved": mins["approved"], "edits": len(editlog.get(d.name).entries),
                        # the home page's approval chip
                        "approval": {"closed": mins["closed"], "approvals": len(mins["approvals"]),
                                     "attendees": len(mins["attendees"])}})
        return web.json_response(out)

    def account(request):
        """Who is signed in (cloud deployment only; on a laptop there is no account: None)."""
        email = access.signed_in_email(request)
        return {"email": email, "sign_out": "/oauth2/sign_out?rd=%2Fsigned-out"} if email else None

    async def ui_config(request):
        base = access.public_base_url()
        job = bridge.notes
        return web.json_response({"public_base_url": base, "fallback": settings.LIVE_VIEW_URL,
                                  "view_access_days": settings.VIEW_ACCESS_DAYS,
                                  "notes_engine": job.engine, "gemini_keys": job.gemini_keys(),
                                  "gemini_key_default": job.default_key(), "account": account(request),
                                  "notes_intervals": list(settings.NOTES_INTERVALS),
                                  "notes_interval_default": settings.NOTES_INTERVAL_S,
                                  "notes_interval_recommended": settings.NOTES_INTERVAL_RECOMMENDED})

    async def public_url(request):
        """Set or clear the participants' address. {"url": "", "only_if": <address>} clears it only if it is
        still that address: tunnel.sh stopping must not wipe the address of a tunnel started after it."""
        organizer_write(request)
        body = await body_of(request, 2000)
        if "only_if" in body and access.public_base_url() != str(body["only_if"] or "").strip().rstrip("/"):
            return web.json_response({"public_base_url": access.public_base_url(), "changed": False})
        try:
            url = access.set_public_base_url(body.get("url"))
        except ValueError as e:
            raise fail(400, "invalid", str(e)) from None
        for sid in list(sessions):
            hub.touch(sid)  # open organizer pages update their sharing warning
        return web.json_response({"public_base_url": url, "changed": True})

    async def stop_meeting(request):
        """The organizer's Stop LiveMinutes button (Bridge.stop): the bot leaves the call and the session ends now,
        the same as when the meeting ends. After that no transcript lines and no notes updates come in; people can
        still edit and approve the minutes until they lock. Works for Demo meetings too (the script stops)."""
        m = meeting(request)
        organizer(request, m)
        organizer_write(request)
        s = sessions.get(m.sid)
        if s is None or not m.live:
            raise fail(410, "ended", "LiveMinutes isn't running in this meeting any more.")
        status = await bridge.stop(s)
        left = isinstance(status, int) and 200 <= status < 300
        log.info("%s: LiveMinutes stopped by the organizer (bot left: %s, Attendee HTTP %s)", m.sid, left, status)
        hub.touch(m.sid)
        return web.json_response({"stopped": True, "ended": True, "bot_left": left, "attendee_status": status})

    async def pause_meeting(request):
        """Pause / Resume (Bridge.pause / resume): {"paused": true | false}. The organizer or anyone who said yes, with
        a name picked. While paused nothing is recorded or transcribed (no new lines, so no notes updates); the chat
        says who paused and who resumed. Answers {"paused", "paused_by", "status"}."""
        m = meeting(request)
        v = viewer_for(request, m)
        if not v.can_edit or request.headers.get("X-CSRF-Token") != v.csrf():
            raise fail(403, "need_name", "Pick your name first.")
        if v.role != "organizer" and v.name not in set(m.consented()):
            raise fail(403, "not_attendee", "Only the meeting's attendees can pause it.")
        s = sessions.get(m.sid)
        if s is None or not m.live or m.declined:
            raise fail(410, "ended", "LiveMinutes isn't running in this meeting any more.")
        pause = bool((await body_of(request, 1000)).get("paused"))
        who = v.name if v.name and v.name != "Organizer" else "the organizer"
        changed = await (bridge.pause(s, who) if pause else bridge.resume(s, who))
        if changed:
            log.info("%s: LiveMinutes %s by %s", m.sid, "paused" if pause else "resumed", who)
        hub.touch(m.sid)
        status, _ = m.status()
        return web.json_response({"paused": bool(s.paused_by), "paused_by": s.paused_by, "status": status})

    async def notes_engine(request):
        """GET: which engine writes the live notes. POST {"engine": "llm" | "baseline", "reason"?}: switch it for
        every meeting from its next update, no restart (the rollback: deploy/scripts/notes_engine.sh, or the drift
        check, monitoring/drift_cusum.py --act). The log line "live notes engine: baseline ..." emails the alert
        address (deploy/terraform/monitoring.tf)."""
        job = bridge.notes
        if request.method == "POST":
            organizer_write(request)
            body = await body_of(request, 1000)
            try:
                job.set_engine(str(body.get("engine") or ""))
            except (ValueError, RuntimeError) as e:
                raise fail(400, "invalid", str(e)) from None
            reason = " ".join(str(body.get("reason") or "").split())[:300] or "none given"
            who = access.signed_in_email(request) or "this server"
            log.warning("live notes engine: %s (%s), switched by %s, reason: %s", job.engine,
                        job.model if job.enabled else job.reason, who, reason)
        return web.json_response(job.status())

    # ---------- pages ----------
    async def participant_page(request):
        sid = request.match_info["sid"]
        if not BOT_ID.match(sid):
            raise web.HTTPNotFound()
        return page("app.html", "LiveMinutes", "app",
                    {"role": "participant", "sid": sid, "api": f"/m/{sid}/api"}, "is-participant")

    def organizer_page(sid):
        return page("app.html", "LiveMinutes · organizer", "app",
                    {"role": "organizer", "sid": sid, "api": f"/live/{sid}/api", "csrf": access.ORGANIZER_TOKEN},
                    "is-organizer")

    def home_page():
        return page("app.html", "LiveMinutes", "home", {"role": "organizer", "csrf": access.ORGANIZER_TOKEN},
                    "is-home")

    def public_home():
        """The bare tunnel address: a short note instead of a raw 404 (the organizer pages aren't reachable here)."""
        nonce = secrets.token_urlsafe(16)
        html = (TEMPLATES / "public-home.html").read_text().replace("{{NONCE}}", nonce)
        csp = (f"default-src 'self'; script-src 'nonce-{nonce}'; style-src 'self'; img-src 'self'; font-src 'self'; "
               "object-src 'none'; base-uri 'none'; frame-ancestors 'none'; form-action 'none'")
        return web.Response(text=html, content_type="text/html",
                            headers={"Content-Security-Policy": csp, "Cache-Control": "no-store", **SECURITY_HEADERS})

    async def favicon(request):
        return web.FileResponse(STATIC / "img" / "logo.svg", headers={"Content-Type": "image/svg+xml"})

    # ---------- the guard ----------
    @web.middleware
    async def guard(request, handler):
        path = request.path
        if access.is_public(request) and not PUBLIC_PATHS.match(path):
            if request.method == "GET" and path in ("/", "/m", "/m/"):
                return public_home()
            raise web.HTTPNotFound()
        if request.method in WRITES and not access.same_origin(request):
            return web.json_response({"state": "csrf", "error": "Cross-site request refused."}, status=403)
        if request.method == "GET" and not access.is_public(request):
            if path == "/live":
                return home_page()
            match = ORGANIZER_PAGE.match(path)
            if match and match[1] != "api":
                return organizer_page(match[1])
        response = await handler(request)
        if path.startswith(("/m/", "/static/", "/live/")) and not response.prepared:
            for k, v in SECURITY_HEADERS.items():
                response.headers.setdefault(k, v)
            if path.startswith("/static/"):
                response.headers["Cache-Control"] = "no-cache"
        return response

    # adapters.background(bridge), if defined: started with the bridge, e.g. a summarizer that runs every
    # few seconds during meetings (docs/INTEGRATION.md). Cancelled when the bridge stops.
    async def start_background(app):
        fn = getattr(adapters, "background", None)
        if fn is not None:
            app[BACKGROUND] = asyncio.get_running_loop().create_task(fn(bridge))
        app[AUTO_CLOSE] = asyncio.get_running_loop().create_task(auto_close_loop())

    async def stop_background(app):
        for key in (BACKGROUND, AUTO_CLOSE):
            task = app.get(key)
            if task is not None:
                task.cancel()

    async def auto_close_loop():
        """Every minute (and once at start-up): close the approval of every meeting whose edit window has ended,
        so the knowledge base gets it even if nobody opens the meeting again."""
        while True:
            for d in sorted(settings.SESSIONS_DIR.glob("*")):
                if d.is_dir() and BOT_ID.match(d.name):
                    try:
                        close_if_due(Meeting(bridge, d.name))
                    except Exception:   # one broken meeting folder never stops the others
                        log.exception("auto close %s failed", d.name)
            await asyncio.sleep(AUTO_CLOSE_EVERY_S)

    app.on_startup.append(start_background)
    app.on_cleanup.append(stop_background)
    app.middlewares.append(guard)
    r = app.router
    r.add_get("/favicon.ico", favicon)
    r.add_static("/static/", STATIC, append_version=False)
    r.add_get("/m/{sid}", participant_page)
    r.add_get("/m/{sid}/", participant_page)
    # the organizer's pages (the guard above answers them first; these make them real routes, organizer only)
    async def organizer_home(request):
        return home_page()

    async def organizer_meeting(request):
        return organizer_page(request.match_info["sid"])
    r.add_get("/live", organizer_home)
    r.add_get(r"/live/{sid:[A-Za-z0-9_-]{1,64}}", organizer_meeting)
    for prefix in ("/m/{sid}/api", "/live/{sid}/api"):
        r.add_get(prefix + "/snapshot", get_snapshot)
        r.add_get(prefix + "/stream", stream)
        r.add_get(prefix + "/poll", poll)
        r.add_get(prefix + "/history", history)
        r.add_get(prefix + "/export.md", export_md)
        r.add_post(prefix + "/edit", edit)
        r.add_post(prefix + "/create", create)
        r.add_post(prefix + "/delete", delete)
        r.add_post(prefix + "/undo", undo)
        r.add_post(prefix + "/approve", approve)
        r.add_post(prefix + "/presence", presence)
        r.add_post(prefix + "/ask", ask)
        r.add_post(prefix + "/ask-feedback", ask_feedback)
        r.add_post(prefix + "/pause", pause_meeting)
    r.add_get("/m/{sid}/api/me", me)
    r.add_post("/m/{sid}/api/code", enter_code)
    r.add_post("/m/{sid}/api/name", pick_name)
    r.add_post("/m/{sid}/api/forget-name", forget_name)
    r.add_get("/live/{sid}/api/editlog", editlog_all)
    r.add_post("/live/{sid}/api/rotate-code", rotate_code)
    r.add_post("/live/{sid}/api/stop", stop_meeting)
    r.add_post("/live/{sid}/api/end", stop_meeting)   # the older name of the same button
    r.add_post("/live/api/demo", start_demo)
    r.add_get("/live/api/meetings", meetings)
    r.add_get("/live/api/ui-config", ui_config)
    r.add_post("/live/api/public-url", public_url)
    r.add_get("/live/api/notes-engine", notes_engine)
    r.add_post("/live/api/notes-engine", notes_engine)
