"""Meeting minutes as Markdown: title, date, attendees, summary, decisions, action items with owners,
and a note on the edit history. All text from people (transcript, edits) is escaped, so the file can't
carry HTML or break the table into something else when a Markdown viewer shows it."""

import re
from datetime import date, datetime, timedelta, timezone

STATUS_WORDS = {"pending": "Pending", "approved": "Approved", "done": "Done"}
_SPECIAL = re.compile(r"([\\`*_\[\]#|~])")


def esc(text):
    text = " ".join(str(text or "").split())
    text = text.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")
    return _SPECIAL.sub(r"\\\1", text)


def _tz(offset_min):
    """offset_min is the browser's Date.getTimezoneOffset() (minutes behind UTC, e.g. 300 for New York)."""
    try:
        offset = max(-14 * 60, min(14 * 60, int(offset_min)))
    except (TypeError, ValueError):
        offset = 0
    return timezone(-timedelta(minutes=offset))


def _when(ms, tz, fmt):
    return datetime.fromtimestamp(ms / 1000, tz).strftime(fmt) if ms else ""


def _clock(ms, tz):
    return _when(ms, tz, "%I:%M %p").lstrip("0")


def _mmss(seconds):
    s = max(0, int(seconds or 0))
    return f"{s // 60:02d}:{s % 60:02d}"


def _names(names):
    return ", ".join(esc(n) for n in names)


def approval_status(minutes, when, wait=None):
    """The minutes' approval in one sentence (export, and the same words as the page's minutes bar and print view).
    when(ms) -> "Dec 5, 2026 at 3:14 PM"; wait: session.approve_wait ("live", "final_notes" or None)."""
    c = minutes.get("closed")
    if c:
        names, of = c.get("approved_by") or [], len(c.get("attendees") or []) or len(c.get("approved_by") or [])
        missing = f" Not approved by {_names(c['missing'])}." if c.get("missing") and names else ""
        reason = f" Reason: {esc(c['reason'])}" if c.get("reason") else ""
        on = when(c["ms"]) if c.get("ms") else ""
        if c["how"] == "everyone":
            return f"Approved by everyone ({_names(names)}), {on}."
        if c["how"] == "auto":
            if not names:
                return f"Not approved: nobody approved before the edit window ended ({on})."
            return f"Approved by {len(names)} of {of} ({_names(names)}), closed automatically when the edit window ended ({on}).{missing}"
        if c["how"] == "organizer":
            if not names:
                return f"Closed by the organizer ({esc(c.get('by') or 'Organizer')}) {on}: not approved, nobody had approved.{reason}"
            return f"Closed by the organizer ({esc(c.get('by') or 'Organizer')}) {on}, approved by {len(names)} of {of} ({_names(names)}).{missing}{reason}"
        return f"Approved by {_names(names)} {on}."   # an older log: one person's approval
    approvals = [a["name"] for a in minutes.get("approvals") or []]
    attendees = minutes.get("attendees") or []
    out = "Draft, not approved yet."
    if wait == "live" and not approvals:
        out += " The minutes can be approved once the meeting ends."
    elif wait == "final_notes" and not approvals:
        out += " The minutes can be approved once the final notes are written."
    elif attendees:
        out += f" Approved by {len(approvals)} of {len(attendees)}"
        out += f" ({_names(approvals)})" if approvals else ""
        out += f"; waiting for {_names(minutes.get('waiting') or [])}." if minutes.get("waiting") else "."
    cleared = minutes.get("cleared") or []
    if cleared:
        by = cleared[-1].get("by")
        out += (f" Changed after approval: {esc(by)} edited the minutes, so the approval{'s' if len(cleared) > 1 else ''} of "
                f"{_names([c['name'] for c in cleared])} {'were' if len(cleared) > 1 else 'was'} cleared.")
    return out


def markdown(snap, tz_offset_min=0, exported_ms=None):
    tz = _tz(tz_offset_min)
    session, minutes = snap["session"], snap["session"]["minutes"]
    lines = {l["id"]: l for l in snap["lines"]}
    out = [f"# {esc(session['title'])}", ""]

    start, end = session.get("started_ms"), session.get("ended_ms")
    when = _when(start, tz, "%a, %b %d, %Y").replace(" 0", " ")
    if start:
        when += f", {_clock(start, tz)}"
        if end and end > start:
            when += f" to {_clock(end, tz)} ({max(1, round((end - start) / 60000))} min)"
    platform = {"meet": "Google Meet", "teams": "Microsoft Teams"}.get(session.get("platform"), "Meeting")
    out.append(f"*Meeting minutes · {platform}" + (f" · {when}" if when else "") + "*")
    out.append("")

    attendees = [p["name"] for p in snap["people"] if p.get("decision") == "yes"]
    out.append(f"**Attendees:** {', '.join(esc(n) for n in attendees) or 'none recorded'}  ")
    status = approval_status(minutes, lambda ms: f"{_when(ms, tz, '%b %d, %Y').replace(' 0', ' ')} at {_clock(ms, tz)}",
                             session.get("approve_wait"))
    out.append(f"**Status:** {status}")
    out.append("")

    if session.get("demo"):
        out += ["> Demo meeting: the people and the conversation are invented (LiveMinutes Demo mode).", ""]
    elif snap["summary"].get("sample") or snap["actions"].get("sample"):
        out += ["> Summary and action items are **sample data** (the summarizer isn't connected yet), not from this meeting.", ""]

    def sources(item):
        times = list(dict.fromkeys(_mmss(lines[i]["start"]) for i in item.get("source_line_ids", []) if i in lines))
        return f" *(at {', '.join(times)})*" if times else ""

    points = [i for i in snap["summary"]["items"] if i.get("type") != "decision"]
    decisions = [i for i in snap["summary"]["items"] if i.get("type") == "decision"]
    out.append("## Summary")
    out += [f"- {esc(i['text'])}{sources(i)}" for i in points] or ["- (nothing yet)"]
    out.append("")
    out.append("## Decisions")
    out += [f"- {esc(i['text'])}{sources(i)}" for i in decisions] or ["- (none recorded)"]
    out.append("")

    out.append("## Action items")
    actions = snap["actions"]["items"]
    if actions:
        out += ["| # | Task | Owner | Due | Status |", "|---|---|---|---|---|"]
        for n, a in enumerate(actions, 1):
            due = ""
            if a.get("due"):
                try:
                    due = date.fromisoformat(a["due"]).strftime("%a, %b %d").replace(" 0", " ")
                except ValueError:
                    due = esc(a["due"])
            out.append(f"| {n} | {esc(a['text'])} | {esc(a.get('owner')) or ('Owner unclear' if a.get('owner_unclear') else 'Unassigned')} | {due or '-'} | "
                       f"{STATUS_WORDS.get(a.get('status'), esc(a.get('status')))} |")
    else:
        out.append("- (none)")
    out.append("")

    out.append("## Edit history")
    log = snap.get("log") or {}
    if log.get("changes"):
        people = ", ".join(esc(p) for p in log.get("people", []))
        out.append(f"{log['changes']} change{'s' if log['changes'] != 1 else ''} by {people}. "
                   "Every change (who, when, before and after) is kept in the meeting's edit log.")
    else:
        out.append("No edits: these are the notes as generated.")
    out += ["", "---", f"*Exported from LiveMinutes on {_when(exported_ms, tz, '%b %d, %Y').replace(' 0', ' ')}"
            f" at {_clock(exported_ms, tz)}.*" if exported_ms else "*Exported from LiveMinutes.*", ""]
    return "\n".join(out)
