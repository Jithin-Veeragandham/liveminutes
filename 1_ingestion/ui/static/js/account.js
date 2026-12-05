// The signed-in organizer's account (cloud deployment only: deploy/README.md). On a laptop there is no account,
// /live/api/ui-config returns account: null, and the pages look as before.
import { h, clear } from "./util.js";
import { avatar, menu } from "./ui.js";
import * as theme from "./theme.js";

let pending = null;

export function loadAccount() {
  pending = pending || fetch("/live/api/ui-config", { cache: "no-store" })
    .then((r) => (r.ok ? r.json() : {}))
    .then((c) => c.account || null)
    .catch(() => null);
  return pending;
}

export function accountName(acc) {
  return (acc.email || "").split("@")[0].replace(/[._-]+/g, " ").trim() || acc.email;
}

// Menu items: who is signed in, and Sign out. Added to an existing menu (the meeting page's) or used alone.
export function accountItems(acc) {
  return [
    { heading: acc.email },
    { label: "Sign out", icon: "log-out", danger: true, run: () => { window.location.href = acc.sign_out; } },
  ];
}

// The organizer home's header button: avatar + menu (account, theme, sign out).
export function accountButton(acc) {
  const b = h("button", { class: "me-btn", type: "button", attrs: { "aria-haspopup": "menu", "aria-label": `Account: ${acc.email}` } });
  clear(b).appendChild(avatar(accountName(acc), { size: "" }));
  b.addEventListener("click", () => {
    const c = theme.choice();
    menu(b, [
      { heading: acc.email },
      "sep",
      { heading: "Theme" },
      { label: "Light", icon: "sun", checked: c === "light", run: () => theme.set("light") },
      { label: "Dark", icon: "moon", checked: c === "dark", run: () => theme.set("dark") },
      { label: "System", icon: "monitor", checked: c === "system", run: () => theme.set("system") },
      "sep",
      { label: "Sign out", icon: "log-out", danger: true, run: () => { window.location.href = acc.sign_out; } },
    ], { label: "Account" });
  });
  return b;
}

