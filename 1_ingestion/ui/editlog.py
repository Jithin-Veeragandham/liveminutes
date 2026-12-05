"""Edits to a meeting's summary, action items, title and minutes: an append-only log per meeting.

sessions/<id>/edits.jsonl, one JSON line per changed field:
  {"seq", "ms", "who", "role", "change", "op", "kind", "item", "field", "before", "after", "version", "undo_of"?}
  op: create | update | delete | undo | approve | signoff | close | reopen.
  One save that changes 2 fields = 2 lines, same "change" id.

Nothing is ever rewritten or removed, so the history is complete. The current state is the generated
items (ui/adapters.py) with the log replayed on top. Every item has a version: a save must name the
version it started from (base_version); if someone saved in between, it is refused with Conflict, and
the page shows both versions instead of silently overwriting. Undo writes new lines that put the old
values back (it never deletes a line), and only for an item's latest change.

Protecting people's work from later LLM runs (docs/INTEGRATION.md, "Rules that protect edits"):
  - The first log line for a generated item carries "base": the whole item as generated at that moment.
    From then on the item is rebuilt from that base plus the log, never from the adapter again: a later
    LLM run can't change any field of an item a person edited, approved or deleted, and the item stays
    even if the adapter stops returning it.
  - The first approval of the minutes stores every item as it is then ("frozen", in that approval's line).
    From then on the minutes no longer follow the live notes: an untouched generated item shows as it was
    frozen, an item the LLM adds later is not shown, and one it drops stays. Later LLM updates change nothing.

Approving the minutes (docs/INTEGRATION.md section 4; the routes are in ui/routes.py, approve):
  - Everyone = the attendees, the people who said yes to recording. Each approves separately: an op "signoff"
    line (after {"by", "ms"}; null = withdrawn). Approving twice adds nothing.
  - A person's edit (a summary item, an action item or the title) clears every approval given before it: those
    people are listed in "cleared" until they approve again, and the minutes show "changed after approval".
    That is the only thing that sets it: the live notes can't (see the freeze above).
  - The approval closes once, with an op "close" line on field "approved": after {"how", "ms", "by",
    "approved_by", "attendees", "missing", "reason"}, plus "record" (what the knowledge base gets) if anyone
    approved. how: "everyone" (the last attendee approved; if that was while the meeting still ran, it closes when
    the meeting ends: ui/routes.py close_if_due), "auto" (the edit window ended: whoever had approved
    by then; nobody = "Not approved", no record) or "organizer" (closed early by the organizer, with whoever had
    approved so far: nobody is recorded as approving who didn't). Closed minutes are locked: edits are refused.
  - Withdrawing an approval after the close (allowed for "everyone" and "organizer" closes, while the edit window
    is open) writes an op "reopen" line (after null) next to the withdrawal: the minutes are open again.
  - Older logs read the same way: an op "approve" line on field "approved" (one person's approval, or the
    first every-attendee version's {"mode": "everyone" | "forced"}) is a close.
"""

import asyncio
import hashlib
import json
import os
import re
import secrets
from datetime import date

import settings
from ui.access import now_ms

STATUSES = {"summary": ("draft", "approved"), "action": ("pending", "approved", "done")}
EDITABLE = {"summary": ("text", "status"), "action": ("text", "owner", "due", "status"), "meeting": ("title",)}
TEXT_LIMIT = {"summary": 600, "action": 300}
OWNER_LIMIT, TITLE_LIMIT = 80, 120
# The fields of an item that belong to the record (what the adapters return, plus status). Used for the
# frozen "base" of an edited item and for the approved record.
ITEM_FIELDS = {"summary": ("id", "text", "type", "status", "source_line_ids", "version"),
               "action": ("id", "text", "owner", "due", "status", "source_line_ids", "version")}


def item_record(item):
    return {k: item.get(k) for k in ITEM_FIELDS.get(item.get("kind"), ()) if k in item}


class Invalid(Exception):
    pass


class NotFound(Exception):
    pass


class Conflict(Exception):
    """Someone else saved this item after the version the editor started from."""

    def __init__(self, item, last_change, reason="changed"):
        super().__init__(reason)
        self.item, self.last_change, self.reason = item, last_change, reason


class Locked(Exception):
    """The minutes' approval is closed: nothing in them can change any more."""


def locked_message(minutes):
    how = (minutes.get("closed") or {}).get("how")
    why = {"everyone": "everyone approved them", "auto": "the edit window ended",
           "organizer": "the organizer closed the approval"}.get(how, "the approval is closed")
    return f"The minutes are locked because {why}. Nothing in them can be changed now."


CONTENT_KINDS = ("summary", "action", "meeting")   # what a person's edit changes; clears earlier approvals
CLOSED_HOW = ("everyone", "auto", "organizer")


def close_value(after, line=None):
    """The close in effect, as {"how", "ms", "by", "approved_by", "attendees", "missing", "reason"}, from a line's
    "after" on field "approved" (None = open). Older logs: one person's approval ({"by", "ms"}) or the first
    every-attendee version ({"mode": "everyone" | "forced", "signed", "missing", "reason"})."""
    if not after:
        return None
    if after.get("how"):
        return {"how": after["how"], "ms": after.get("ms"), "by": after.get("by"),
                "approved_by": list(after.get("approved_by") or []), "attendees": list(after.get("attendees") or []),
                "missing": list(after.get("missing") or []), "reason": after.get("reason") or ""}
    record = (line or {}).get("record") or {}
    mode = after.get("mode")
    if mode in ("everyone", "forced"):
        names = list(after.get("signed") or [])
    else:
        names = [after["by"]] if after.get("by") else []
    missing = list(after.get("missing") or [])
    return {"how": "organizer" if mode == "forced" else "everyone" if mode == "everyone" else "single",
            "ms": after.get("ms") or (line or {}).get("ms"), "by": after.get("by") if mode == "forced" else None,
            "approved_by": names, "attendees": list(record.get("attendees") or names + missing),
            "missing": missing, "reason": after.get("reason") or ""}


def _text(value, limit, field):
    text = " ".join(str(value if value is not None else "").split())
    if not text:
        raise Invalid(f"{field} can't be empty.")
    if len(text) > limit:
        raise Invalid(f"{field} is too long (at most {limit} characters).")
    return text


def validate(kind, changes):
    """Clean, checked values for the fields being changed. Raises Invalid."""
    if kind not in EDITABLE:
        raise Invalid("Unknown item kind.")
    if not isinstance(changes, dict) or not changes:
        raise Invalid("Nothing to change.")
    out = {}
    for field, value in changes.items():
        if field not in EDITABLE[kind]:
            raise Invalid(f"{field} can't be edited here.")
        if field == "text":
            out[field] = _text(value, TEXT_LIMIT[kind], "Text")
        elif field == "title":
            out[field] = _text(value, TITLE_LIMIT, "Title")
        elif field == "owner":
            owner = " ".join(str(value or "").split())
            if len(owner) > OWNER_LIMIT:
                raise Invalid("Owner name is too long.")
            out[field] = owner
        elif field == "due":
            due = str(value or "").strip()
            if due:
                try:
                    due = date.fromisoformat(due).isoformat()
                except ValueError:
                    raise Invalid("Due date must look like 2026-11-21.") from None
            out[field] = due
        elif field == "status":
            if value not in STATUSES[kind]:
                raise Invalid(f"Status must be one of: {', '.join(STATUSES[kind])}.")
            out[field] = value
    return out


def _read(path):
    rows = []
    if path.exists():
        for line in path.read_text().splitlines():
            try:
                rows.append(json.loads(line))
            except ValueError:
                pass  # a half-written last line (power cut) is skipped, never "fixed" in place
    return rows


class EditLog:
    def __init__(self, sid):
        self.sid = sid
        self.path = settings.SESSIONS_DIR / sid / "edits.jsonl"
        self.entries = _read(self.path)
        self.lock = None

    # ---------- state ----------
    def state(self, summary, actions, title, attendees=None):
        """Replay the log over the generated items. Returns {"summary": [...], "actions": [...],
        "meeting": {...}, "minutes": {...}, "by_id": {...}}; deleted and hidden items are only in by_id.
        attendees: the people who approve the minutes (who said yes to recording), in order."""
        by_id, order = {}, []

        def add(item, kind, origin):
            it = {**item, "kind": kind, "version": int(item.get("version") or 1), "origin": origin,
                  "edited_by": None, "edited_ms": None, "last_change": None, "deleted": False}
            if kind == "summary":
                it.setdefault("status", "draft")
                it.setdefault("type", "point")
            else:
                it.setdefault("status", "pending")
                it.setdefault("owner", "")
                it.setdefault("due", "")
            it.setdefault("source_line_ids", [])
            by_id[it["id"]] = it
            order.append(it["id"])

        for item in summary:
            add(item, "summary", "generated")
        for item in actions:
            add(item, "action", "generated")
        by_id["meeting"] = {"id": "meeting", "kind": "meeting", "title": title, "version": 1,
                            "edited_by": None, "edited_ms": None, "last_change": None}
        minutes = by_id["minutes"] = {"id": "minutes", "kind": "minutes", "version": 1,
                                      "edited_by": None, "edited_ms": None, "last_change": None}

        touched = set()      # generated items a person changed: frozen to their logged base
        approvals = {}       # attendee -> when they approved (standing approvals only)
        cleared = {}         # attendee -> {"name", "ms", "by", "edit_ms"}: an approval a later edit cleared
        closed, close_line = None, None
        frozen_ms = None

        def freeze(items, ms):
            """From the first approval on, generated items nobody touched show as they were then (see the module doc)."""
            nonlocal frozen_ms
            keep = {}
            for kind, key in (("summary", "summary"), ("action", "actions")):
                for rec in items.get(key, []):
                    keep[rec["id"]] = (kind, rec)
            for item_id, (kind, rec) in keep.items():
                it = by_id.get(item_id)
                if it is None:
                    add(rec, kind, "generated")
                elif it.get("origin") == "generated" and item_id not in touched:
                    for k in ITEM_FIELDS[kind]:
                        if k in rec:
                            it[k] = rec[k]
            for item_id in order:
                it = by_id[item_id]
                if it.get("origin") == "generated" and item_id not in touched and item_id not in keep:
                    it["hidden"] = True   # the LLM added it after the minutes were frozen
            order[:] = list(keep) + [i for i in order if i not in keep]   # in the order they were frozen
            frozen_ms = ms

        for e in self.entries:
            if e.get("kind") == "minutes":
                field = e.get("field")
                if field == "signoff":
                    who = e.get("who")
                    if e.get("after"):
                        approvals[who] = int(e["after"].get("ms") or e.get("ms") or 0)
                        cleared.pop(who, None)
                        if e.get("frozen") and frozen_ms is None:
                            freeze(e["frozen"], int(e.get("ms") or 0))
                    else:
                        approvals.pop(who, None)
                elif field == "approved":
                    closed, close_line = close_value(e.get("after"), e), e
                    if closed and closed["how"] == "single":   # an older log: that one approval stands
                        for n in closed["approved_by"]:
                            approvals.setdefault(n, int(closed.get("ms") or 0))
                minutes["version"] = int(e.get("version") or minutes["version"])
                minutes["edited_by"], minutes["edited_ms"], minutes["last_change"] = e.get("who"), e.get("ms"), e.get("change")
                continue
            if e.get("kind") in CONTENT_KINDS and not closed:
                # a person changed the minutes: approvals given before this have to be given again
                for name, ms in approvals.items():
                    cleared[name] = {"name": name, "ms": ms, "by": e.get("who"), "edit_ms": e.get("ms")}
                approvals.clear()
            if e.get("base") and e.get("kind") in ITEM_FIELDS:
                base = {**e["base"], "id": e["item"]}
                if e["item"] in by_id:
                    it = by_id[e["item"]]
                    for k in ITEM_FIELDS[e["kind"]]:
                        if k in base:
                            it[k] = base[k]
                else:  # the adapter no longer returns it: it stays, as the person left it
                    add(base, e["kind"], "generated")
                touched.add(e["item"])
            if e.get("op") == "create":
                if e["item"] not in by_id:
                    add({**(e.get("after") or {}), "id": e["item"]}, e["kind"], "added")
                it = by_id[e["item"]]
                it["created_by"] = e.get("who")
            else:
                it = by_id.get(e.get("item"))
                if it is None:
                    continue  # its generated item is gone; the lines stay in the log
                field = e.get("field")
                if field:
                    it[field] = e.get("after")
                if field == "status":
                    approved = e.get("after") == "approved"
                    it["approved_by"] = e.get("who") if approved else None
                    it["approved_ms"] = e.get("ms") if approved else None
            it.pop("hidden", None)
            it["version"] = int(e.get("version") or it["version"])
            it["edited_by"], it["edited_ms"], it["last_change"] = e.get("who"), e.get("ms"), e.get("change")

        if closed and frozen_ms is None and (close_line or {}).get("record"):
            freeze(close_line["record"], int(closed.get("ms") or 0))   # an older log: the record was the freeze

        required = list(closed["attendees"]) if closed and closed["attendees"] else list(attendees or [])
        standing = [{"name": n, "ms": ms} for n, ms in sorted(approvals.items(), key=lambda x: x[1])]
        names = [a["name"] for a in standing]
        live = [by_id[i] for i in order if not by_id[i]["deleted"] and not by_id[i].get("hidden")]
        content = sorted([i["id"], i["version"]] for i in live) + [["meeting", by_id["meeting"]["version"]]]
        minutes.update({
            "attendees": required,
            "approvals": standing,
            "waiting": [] if closed else [n for n in required if n not in names],
            "cleared": [] if closed else sorted(cleared.values(), key=lambda x: x["ms"]),
            "changed_since": bool(cleared) and not closed,
            "closed": closed,
            "approved": closed if closed and closed["approved_by"] else None,
            "locked": bool(closed),
            "frozen_ms": frozen_ms,
            # what an approval was given for: changes with any edit (and, before the freeze, with any LLM update)
            "content_version": hashlib.sha1(json.dumps(content).encode()).hexdigest()[:12],
        })
        return {"summary": [i for i in live if i["kind"] == "summary"],
                "actions": [i for i in live if i["kind"] == "action"],
                "meeting": by_id["meeting"], "minutes": minutes, "by_id": by_id}

    # ---------- writing ----------
    def _lock(self):
        if self.lock is None:
            self.lock = asyncio.Lock()
        return self.lock

    def _append(self, rows):
        if not self.path.parent.is_dir():
            raise NotFound("This meeting was deleted.")
        with open(self.path, "a") as f:
            f.write("".join(json.dumps(r, ensure_ascii=False) + "\n" for r in rows))
            f.flush()
            os.fsync(f.fileno())
        self.entries.extend(rows)
        return rows

    def _rows(self, who, role, op, kind, item, fields, version, undo_of=None):
        change = "c" + secrets.token_hex(5)
        ms = now_ms()
        rows = []
        for field, before, after in fields:
            row = {"seq": len(self.entries) + len(rows) + 1, "ms": ms, "who": who, "role": role, "change": change,
                   "op": op, "kind": kind, "item": item, "field": field, "before": before, "after": after,
                   "version": version}
            if undo_of:
                row["undo_of"] = undo_of
            rows.append(row)
        return rows

    def _with_base(self, rows, it):
        """The first log line for a generated item carries the whole item as generated (see the module doc)."""
        if rows and it.get("origin") == "generated" and not any(e.get("item") == it["id"] for e in self.entries):
            rows[0]["base"] = item_record(it)
        return rows

    def _last_change(self, item_id):
        rows = [e for e in self.entries if e.get("item") == item_id]
        if not rows:
            return None
        last = rows[-1]
        return {"change": last["change"], "who": last["who"], "ms": last["ms"],
                "fields": [e["field"] for e in rows if e["change"] == last["change"]]}

    def _current(self, get_state, item_id, base_version):
        st = get_state()
        if st["minutes"]["locked"]:
            raise Locked(locked_message(st["minutes"]))
        it = st["by_id"].get(item_id)
        if it is None or it.get("hidden"):
            raise NotFound("No such item.")
        if base_version is not None and int(base_version) != it["version"]:
            raise Conflict(it, self._last_change(item_id))
        return it

    async def update(self, get_state, who, role, item_id, base_version, changes):
        async with self._lock():
            it = self._current(get_state, item_id, base_version)
            if it.get("kind") == "minutes":
                raise Invalid("Approve or withdraw the minutes with the minutes bar.")
            if it.get("deleted"):
                raise Invalid("This item was deleted.")
            clean = validate(it["kind"], changes)
            fields = [(f, it.get(f), v) for f, v in clean.items() if it.get(f) != v]
            if not fields:
                return []
            op = "approve" if clean.get("status") == "approved" and len(fields) == 1 else "update"
            rows = self._rows(who, role, op, it["kind"], item_id, fields, it["version"] + 1)
            return self._append(self._with_base(rows, it))

    async def create(self, get_state, who, role, kind, fields):
        if kind != "action":
            raise Invalid("Only action items can be added.")
        async with self._lock():
            if get_state()["minutes"]["locked"]:
                raise Locked(locked_message(get_state()["minutes"]))
            clean = validate(kind, {"owner": "", "due": "", "status": "pending", **fields})
            item_id = "u" + secrets.token_hex(4)
            after = {**clean, "source_line_ids": []}
            return self._append(self._rows(who, role, "create", kind, item_id, [(None, None, after)], 1))

    async def delete(self, get_state, who, role, item_id, base_version):
        async with self._lock():
            it = self._current(get_state, item_id, base_version)
            if it["kind"] not in ("summary", "action") or it.get("deleted"):
                raise Invalid("This item can't be deleted.")
            rows = self._rows(who, role, "delete", it["kind"], item_id, [("deleted", False, True)], it["version"] + 1)
            return self._append(self._with_base(rows, it))

    async def undo(self, get_state, who, role, item_id, change):
        async with self._lock():
            st = get_state()
            if item_id == "minutes":
                raise Invalid("Approvals aren't undone: withdraw your approval instead.")
            if st["minutes"]["locked"]:
                raise Locked(locked_message(st["minutes"]))
            it = st["by_id"].get(item_id)
            rows = [e for e in self.entries if e.get("item") == item_id and e.get("change") == change]
            if it is None or not rows:
                raise NotFound("No such change.")
            if it.get("last_change") != change:
                raise Conflict(it, self._last_change(item_id), reason="newer")
            if rows[0]["op"] == "create":
                fields = [("deleted", it.get("deleted", False), True)]
            else:
                fields = [(e["field"], it.get(e["field"]), e["before"]) for e in rows if e.get("field")]
            return self._append(self._rows(who, role, "undo", it["kind"], item_id, fields, it["version"] + 1,
                                           undo_of=change))

    # ---------- approving the minutes (module doc; the rules for who and when are in ui/routes.py) ----------
    async def approve(self, get_state, who, role, content_version=None, make_record=None, can_close=True):
        """`who` (an attendee) approves the minutes as they are now. Closes the approval ("everyone") if that was
        the last attendee, unless can_close is False (the meeting still runs: someone may still join and say yes;
        it closes when the meeting ends, ui/routes.py close_if_due). Returns the new lines ([] if they had
        approved already)."""
        async with self._lock():
            st = get_state()
            minutes = st["minutes"]
            if who in [a["name"] for a in minutes["approvals"]]:
                return []                                            # approving twice does nothing
            if minutes["locked"]:
                raise Locked(locked_message(minutes))
            if content_version is not None and str(content_version) != minutes["content_version"]:
                raise Conflict(minutes, self._last_change("minutes"), reason="minutes_changed")
            after = {"by": who, "ms": now_ms()}
            rows = self._rows(who, role, "signoff", "minutes", "minutes", [("signoff", None, after)],
                              minutes["version"] + 1)
            if minutes["frozen_ms"] is None:   # the first approval: the minutes stop following the live notes
                rows[0]["frozen"] = {"summary": [item_record(i) for i in st["summary"]],
                                     "actions": [item_record(i) for i in st["actions"]]}
            self._append(rows)
            st = get_state()
            if can_close and not st["minutes"]["waiting"]:   # the last one (or no consent list: this one is everyone)
                rows += self._close(st, who, role, "everyone", make_record)
            return rows

    async def withdraw(self, get_state, who, role, window_open=True):
        """`who` takes their approval back. After a close ("everyone" or "organizer") that reopens the minutes.
        Returns (lines, reopened)."""
        async with self._lock():
            minutes = get_state()["minutes"]
            mine = next((a for a in minutes["approvals"] if a["name"] == who), None)
            if mine is None:
                return [], False
            closed = minutes["closed"]
            rows = []
            if closed:
                if closed["how"] == "auto" or not window_open:
                    raise Locked("The edit window has ended, so the approval is final.")
                rows += self._rows(who, role, "reopen", "minutes", "minutes", [("approved", closed, None)],
                                   minutes["version"] + 1)
            rows += self._rows(who, role, "signoff", "minutes", "minutes", [("signoff", {"by": who, "ms": mine["ms"]}, None)],
                               minutes["version"] + 1 + len(rows))
            if len(rows) == 2:
                rows[1]["change"] = rows[0]["change"]                # one change: withdrawn and reopened
                rows[1]["seq"] = rows[0]["seq"] + 1
            return self._append(rows), bool(closed)

    async def close(self, get_state, who, role, how, make_record=None, reason="", content_version=None):
        """Close the approval now with whoever has approved ("organizer" or "auto"). [] if it is closed already."""
        async with self._lock():
            return self.close_now(get_state, who, role, how, make_record, reason, content_version)

    def close_now(self, get_state, who, role, how, make_record=None, reason="", content_version=None):
        """close() without waiting for the lock: for code that can't await (the auto close in a page build).
        Safe in the bridge's single event loop: no write here or in the locked methods awaits half-way."""
        st = get_state()
        if st["minutes"]["closed"]:
            return []
        if content_version is not None and str(content_version) != st["minutes"]["content_version"]:
            raise Conflict(st["minutes"], self._last_change("minutes"), reason="minutes_changed")
        return self._close(st, who, role, how, make_record, reason)

    def _close(self, st, who, role, how, make_record=None, reason=""):
        if how not in CLOSED_HOW:
            raise ValueError(how)
        minutes = st["minutes"]
        names = [a["name"] for a in minutes["approvals"]]
        attendees = minutes["attendees"] or names
        after = {"how": how, "ms": now_ms(), "by": who if how == "organizer" else None, "approved_by": names,
                 "attendees": attendees, "missing": [n for n in attendees if n not in names],
                 "reason": " ".join(str(reason or "").split())[:300]}
        rows = self._rows(who, role, "close", "minutes", "minutes", [("approved", None, after)], minutes["version"] + 1)
        if names:   # what the knowledge base gets (adapters.minutes_approved); nobody approved: nothing to index
            rows[0]["record"] = {
                **(make_record() if make_record else {}),
                "approved_by": names, "approved_ms": after["ms"], "closed": how,
                "approval": {**after, "approvals": minutes["approvals"]},
                "minutes_version": minutes["version"] + 1,
                "summary": [item_record(i) for i in st["summary"]], "actions": [item_record(i) for i in st["actions"]]}
        return self._append(rows)

    def has_approvals(self):
        """Whether anyone ever approved (cheap: from the log alone)."""
        return any(e.get("field") == "signoff" for e in self.entries)

    def is_closed(self):
        """Whether the approval is closed now, from the log alone (cheap: no items are built)."""
        closed = None
        for e in self.entries:
            if e.get("kind") == "minutes" and e.get("field") == "approved":
                closed = e.get("after")
        return bool(closed)

    def approved_record(self):
        """The approved minutes record in effect now, or None (open, reopened, or closed with nobody's approval).
        approved_by is always a list (older logs had one name)."""
        current, records = None, {}
        for e in self.entries:
            if e.get("kind") == "minutes" and e.get("field") == "approved":
                current = e.get("after")
                if current and e.get("record"):
                    records[int(current.get("ms") or 0)] = e["record"]
        record = records.get(int(current.get("ms") or 0)) if current else None
        if record and isinstance(record.get("approved_by"), str):
            record = {**record, "approved_by": [record["approved_by"]]}
        return record

    # ---------- reading ----------
    def changes(self, item_id=None, who=None):
        """Log lines grouped by change, newest first. Optionally for one item, or one person."""
        groups = {}
        for e in self.entries:
            if item_id and e.get("item") != item_id:
                continue
            if who and e.get("who") != who:
                continue
            g = groups.setdefault(e["change"], {"change": e["change"], "who": e.get("who"), "role": e.get("role"),
                                                "ms": e.get("ms"), "op": e.get("op"), "kind": e.get("kind"),
                                                "item": e.get("item"), "version": e.get("version"),
                                                "undo_of": e.get("undo_of"), "seq": e.get("seq", 0), "fields": []})
            g["fields"].append({"field": e.get("field"), "before": e.get("before"), "after": e.get("after")})
        return sorted(groups.values(), key=lambda g: (-(g["ms"] or 0), -(g["seq"] or 0)))

    def people(self):
        return sorted({e.get("who") for e in self.entries if e.get("who")})


_LOGS = {}
SID = re.compile(r"^[A-Za-z0-9_-]{1,64}$")


def get(sid):
    """The edit log of a meeting (cached). A wiped session (someone said no) starts empty again."""
    log = _LOGS.get(sid)
    if log is None or (log.entries and not log.path.exists()):
        log = _LOGS[sid] = EditLog(sid)
    return log


def forget(sid):
    _LOGS.pop(sid, None)
