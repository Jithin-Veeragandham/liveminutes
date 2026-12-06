// The minutes' approval in words, in one place: the minutes bar, the command palette, the print view and the
// home list all say the same thing (and the Markdown export says it too: ui/export.py approval_status).
//
// Every attendee (who said yes to recording) approves for themselves. The approval closes when the last one
// approves ("everyone"), when the 7-day edit window ends ("auto"), or when the organizer closes it ("organizer").
// A closed approval locks the minutes. It records only the people who really approved.
// Approving (and the organizer's Force approve) waits until the meeting has ended and its last notes update is
// done: session.approve_wait is "live" or "final_notes" until then (ui/routes.py approval_wait).

import { displayName, firstName } from "./util.js";

const list = (names, short = false) => names.map(short ? firstName : displayName).join(", ");

/** Why the minutes can't be approved yet (session.approve_wait), as a short hint. */
export const APPROVE_HINT = {
  live: "You can approve once the meeting ends",
  final_notes: "You can approve once the final notes are written",
};

/**
 * The approval of `m` (session.minutes) as {state, title, label, icon, locked}; `wait` is session.approve_wait.
 * state: "open" | "everyone" (all approved) | "partial" (closed with some) | "none" (closed with nobody).
 */
export function approvalState(m, wait = null) {
  m = m || {};
  const c = m.closed;
  if (c) {
    const by = c.approved_by || [];
    const of = (c.attendees || []).length || by.length;
    if (c.how === "everyone") return { state: "everyone", title: "Minutes approved", label: "Approved by everyone", icon: "badge-check", locked: true };
    if (c.how === "single") return { state: "everyone", title: "Minutes approved", label: `Approved by ${list(by, true)}`, icon: "badge-check", locked: true };
    if (!by.length) {
      return { state: "none", title: "Not approved", icon: "lock", locked: true,
        label: c.how === "auto" ? "Nobody approved before the edit window ended" : "Closed by organizer · nobody had approved" };
    }
    if (c.how === "auto") return { state: "partial", title: "Minutes closed", label: `Approved by ${by.length} of ${of} · closed automatically`, icon: "lock", locked: true };
    return { state: "partial", title: "Minutes closed", label: `Closed by organizer · approved by ${by.length} of ${of}`, icon: "lock", locked: true };
  }
  const attendees = m.attendees || [];
  const approved = (m.approvals || []).map((a) => a.name);
  const open = { state: "open", title: "Meeting minutes", icon: "scroll-text", locked: false };
  if (wait && APPROVE_HINT[wait] && !approved.length) return { ...open, label: `Draft · ${APPROVE_HINT[wait].replace(/^./, (c) => c.toLowerCase())}` };
  if (!attendees.length) return { ...open, label: "Draft · not approved yet" };
  const waiting = m.waiting || attendees.filter((n) => !approved.includes(n));
  return { ...open, label: `Approved by ${approved.length} of ${attendees.length}${waiting.length ? ` · waiting for ${list(waiting, true)}` : ""}` };
}

/** Who approved and who didn't, in full names (the minutes bar's tooltip, the print view). */
export function approvalPeople(m) {
  m = m || {};
  const c = m.closed;
  const approved = c ? c.approved_by || [] : (m.approvals || []).map((a) => a.name);
  const missing = c ? c.missing || [] : m.waiting || [];
  return [approved.length ? `Approved: ${list(approved)}` : "Nobody has approved",
    missing.length ? `${c ? "Not approved" : "Waiting for"}: ${list(missing)}` : null,
    c && c.reason ? `Reason: ${c.reason}` : null].filter(Boolean).join("\n");
}

/** "Maya edited the minutes, so Daniel's approval was cleared." for approvals an edit cleared (open minutes). */
export function clearedNote(m, me) {
  const cleared = (m && !m.closed && m.cleared) || [];
  if (!cleared.length) return "";
  const by = cleared[cleared.length - 1].by;
  const names = cleared.map((x) => x.name);
  if (me && names.includes(me)) return `${by === me ? "You" : firstName(by)} edited the minutes after you approved. Please approve them again.`;
  return `${firstName(by)} edited the minutes, so ${names.length === 1 ? `${firstName(names[0])}'s approval was` : `the approvals of ${list(names, true)} were`} cleared. They need to approve again.`;
}

/** The whole approval in one sentence, the same words as the Markdown export (ui/export.py approval_status).
 *  when(ms) -> "Dec 5, 2026 at 3:14 PM"; wait: session.approve_wait. */
export function approvalSentence(m, when, wait = null) {
  m = m || {};
  const c = m.closed;
  if (c) {
    const names = c.approved_by || [];
    const of = (c.attendees || []).length || names.length;
    const missing = (c.missing || []).length && names.length ? ` Not approved by ${list(c.missing)}.` : "";
    const reason = c.reason ? ` Reason: ${c.reason}` : "";
    const on = c.ms ? when(c.ms) : "";
    if (c.how === "everyone") return `Approved by everyone (${list(names)}), ${on}.`;
    if (c.how === "auto") {
      if (!names.length) return `Not approved: nobody approved before the edit window ended (${on}).`;
      return `Approved by ${names.length} of ${of} (${list(names)}), closed automatically when the edit window ended (${on}).${missing}`;
    }
    if (c.how === "organizer") {
      if (!names.length) return `Closed by the organizer (${displayName(c.by || "Organizer")}) ${on}: not approved, nobody had approved.${reason}`;
      return `Closed by the organizer (${displayName(c.by || "Organizer")}) ${on}, approved by ${names.length} of ${of} (${list(names)}).${missing}${reason}`;
    }
    return `Approved by ${list(names)} ${on}.`;
  }
  const approvals = (m.approvals || []).map((a) => a.name);
  const attendees = m.attendees || [];
  let out = "Draft, not approved yet.";
  if (wait === "live" && !approvals.length) out += " The minutes can be approved once the meeting ends.";
  else if (wait === "final_notes" && !approvals.length) out += " The minutes can be approved once the final notes are written.";
  else if (attendees.length) {
    out += ` Approved by ${approvals.length} of ${attendees.length}${approvals.length ? ` (${list(approvals)})` : ""}`;
    out += (m.waiting || []).length ? `; waiting for ${list(m.waiting)}.` : ".";
  }
  const cleared = m.cleared || [];
  if (cleared.length) {
    const plural = cleared.length > 1;
    out += ` Changed after approval: ${displayName(cleared[cleared.length - 1].by)} edited the minutes, so the approval${plural ? "s" : ""} of ${list(cleared.map((x) => x.name))} ${plural ? "were" : "was"} cleared.`;
  }
  return out;
}

/** The home list's chip, from {closed, approvals (a count), attendees (a count)}; null: no chip. */
export function approvalChip(a) {
  if (!a) return null;
  const c = a.closed;
  if (c) {
    const by = (c.approved_by || []).length;
    const of = (c.attendees || []).length || by;
    if (c.how === "everyone" || c.how === "single") return { cls: "chip--success", icon: "badge-check", text: "Approved by everyone" };
    if (!by) return { cls: "", icon: "lock", text: "Not approved" };
    return { cls: "chip--success", icon: "lock", text: c.how === "auto" ? `Approved by ${by} of ${of} · closed automatically` : `Closed by organizer · approved by ${by} of ${of}` };
  }
  if (a.attendees && a.approvals) return { cls: "", icon: "hourglass", text: `Approved by ${a.approvals} of ${a.attendees}` };
  return null;
}
