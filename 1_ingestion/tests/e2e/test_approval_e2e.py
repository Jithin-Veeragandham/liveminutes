"""Browser tests for approving the minutes (every attendee approves for themselves), Force approve, Stop LiveMinutes
and the source chips, in Demo mode: three participants' browsers plus the organizer's, light and dark, desktop and
phone. Every test fails on any console error, page error, failed request or HTTP 5xx, and runs axe on the new states.

Run from the repo root:  .venv/bin/python -m pytest 1_ingestion/tests -m e2e -k approval
"""

import json
import re
import time
from pathlib import Path

import pytest
from playwright.sync_api import expect

from axe_helper import run_axe
from test_e2e import WIDE

pytestmark = pytest.mark.e2e
PHONE = {"width": 390, "height": 844}
SCRIPT = json.loads((Path(__file__).resolve().parents[2] / "ui" / "fixtures" / "demo_meeting.json").read_text())
EVERYONE = ["Maya Chen", "Daniel Okafor", "Priya Raman", "Leo Martins"]


def new_context(browser, viewport, theme_name):
    # bypass_csp only lets the test inject axe-core; reduced motion: axe measures colors on a still page
    return browser.new_context(viewport=viewport, color_scheme=theme_name, bypass_csp=True, reduced_motion="reduce")


def participant(browser, server, watch, demo, name, viewport=WIDE, theme_name="light"):
    """A participant's browser: open the link, type the code, pick a name."""
    ctx = new_context(browser, viewport, theme_name)
    page = watch.attach(ctx.new_page(), name.split()[0].lower())
    page.goto(server.base + f"/m/{demo['id']}")
    expect(page.get_by_role("textbox", name="Character 1 of 6")).to_be_focused()
    page.keyboard.type(demo["code"].replace("-", "").lower())
    expect(page.get_by_role("heading", name="Who are you?")).to_be_visible()
    page.get_by_role("listitem").filter(has_text=name).click()
    expect(page.locator(".meeting-title")).to_have_text("Orbit 2.0 launch sync")
    expect(page.locator("html")).to_have_attribute("data-theme", theme_name)
    return ctx, page


def organizer(browser, server, watch, demo, viewport=WIDE, theme_name="light"):
    ctx = new_context(browser, viewport, theme_name)
    page = watch.attach(ctx.new_page(), "organizer")
    page.goto(demo["organizer_url"])
    expect(page.locator(".meeting-title")).to_have_text("Orbit 2.0 launch sync")
    expect(page.locator("html")).to_have_attribute("data-theme", theme_name)
    return ctx, page


def wait_until_ended(server, sid, timeout=60):
    end = time.time() + timeout
    while time.time() < end:
        if server.get(f"/live/{sid}/api/snapshot")["session"]["status"] == "ended":
            return
        time.sleep(0.3)
    raise AssertionError("the demo meeting didn't end")


def bar(page, phone):
    """The minutes bar (on a phone it sits on top of the Summary tab)."""
    if phone:
        tabbar = page.get_by_role("navigation", name="Sections")
        if page.locator(".panel--summary").is_hidden():
            tabbar.get_by_role("button", name="Summary").click()
    return page.locator(".minutes-bar")


def approve_in(page, phone):
    b = bar(page, phone)
    b.get_by_role("button", name=re.compile("^Approve (minutes|again)$")).click()
    page.get_by_role("dialog", name="Approve the minutes?").get_by_role("button", name="Approve", exact=True).click()


def edit_as(page, name):
    """The organizer records their edits (and approval) as `name`, an attendee."""
    page.locator(".me-btn").click()
    page.get_by_role("menuitemradio", name=name).click()
    expect(page.locator(".me-btn")).to_contain_text(name.split()[0])


def shown_items(page):
    return page.evaluate("""() => [...document.querySelectorAll('.panel--summary .item[data-item], .action-card[data-item]')]
        .map((el) => el.dataset.item + ': ' + el.querySelector('.item-text').textContent)""")


@pytest.mark.parametrize("theme_name,viewport", [("light", WIDE), ("dark", PHONE)], ids=["light-desktop", "dark-phone"])
def test_everyone_approves_one_by_one_then_the_minutes_lock(browser, server, watch, theme_name, viewport):
    phone = viewport is PHONE
    demo = server.demo(speed=20)
    sid = demo["id"]
    pages, contexts = {}, []
    octx, org = organizer(browser, server, watch, demo, viewport, theme_name)
    contexts.append(octx)
    for name in EVERYONE[:3]:
        c, p = participant(browser, server, watch, demo, name, viewport, theme_name)
        contexts.append(c)
        pages[name] = p
    wait_until_ended(server, sid)
    everyone = [org, *pages.values()]
    for p in everyone:
        expect(bar(p, phone)).to_contain_text("Approved by 0 of 4 · waiting for Maya, Daniel, Priya, Leo", timeout=10_000)
    expect(bar(org, phone).get_by_role("button", name=re.compile("^Approve"))).to_have_count(0)   # "Organizer" isn't an attendee
    before = shown_items(pages["Maya Chen"])

    # one by one: every browser sees the count go up, live
    approve_in(pages["Maya Chen"], phone)
    for p in everyone:
        expect(bar(p, phone)).to_contain_text("Approved by 1 of 4 · waiting for Daniel, Priya, Leo", timeout=10_000)
    expect(bar(pages["Maya Chen"], phone).get_by_role("button", name="Withdraw my approval")).to_be_visible()
    approve_in(pages["Daniel Okafor"], phone)
    for p in everyone:
        expect(bar(p, phone)).to_contain_text("Approved by 2 of 4 · waiting for Priya, Leo", timeout=10_000)
    # Daniel clicks again (a double click): nothing changes; there's no Approve button for him any more
    expect(bar(pages["Daniel Okafor"], phone).get_by_role("button", name=re.compile("^Approve"))).to_have_count(0)
    approve_in(pages["Priya Raman"], phone)
    for p in everyone:
        expect(bar(p, phone)).to_contain_text("Approved by 3 of 4 · waiting for Leo", timeout=10_000)
    if not phone:
        problems = run_axe(pages["Priya Raman"], f"{theme_name} minutes bar, 3 of 4")[0]
        assert not problems, "\n".join(problems)
    assert server.get(f"/test/hooks/{sid}") == []                       # nothing for the knowledge base yet

    # Leo approves on the organizer's computer (the organizer records as Leo): everyone approved, green, locked
    edit_as(org, "Leo Martins")
    approve_in(org, phone)
    for p in everyone:
        b = bar(p, phone)
        expect(b).to_have_attribute("data-state", "everyone", timeout=10_000)
        expect(b).to_contain_text("Approved by everyone")
        expect(b.locator("h2")).to_have_text("Minutes approved")
    hooks = server.get(f"/test/hooks/{sid}")
    assert hooks == [{"hook": "minutes_approved", "sid": sid, "approved_by": EVERYONE, "closed": "everyone"}]
    # locked: no edit buttons, no Add, the title can't be renamed; the minutes are as they were
    maya = pages["Maya Chen"]
    if phone:
        maya.get_by_role("navigation", name="Sections").get_by_role("button", name="Summary").click()
    expect(maya.get_by_role("button", name="Edit (E)")).to_have_count(0)
    expect(maya.locator(".meeting-title")).to_be_disabled()
    maya.locator(".panel--summary .item").first.click()
    maya.keyboard.press("e")
    expect(maya.locator(".toast").filter(has_text="locked")).to_be_visible()
    expect(maya.locator(".panel--summary textarea")).to_have_count(0)
    assert shown_items(maya) == before
    expect(maya.locator(".banner").filter(has_text="The minutes are locked")).to_be_visible()
    problems = run_axe(maya, f"{theme_name} approved by everyone")[0] if not phone else []
    # the home page's chip and the palette match
    org.goto(server.base + "/live")
    expect(org.locator(".meeting-row").filter(has_text="Orbit 2.0").first.locator('[data-testid="approval-chip"]')).to_have_text("Approved by everyone")
    if not phone:
        problems += run_axe(org, f"{theme_name} home with approval chip")[0]
    assert not problems, "\n".join(problems)
    for c in contexts:
        c.close()
    watch.closing = True
    watch.check()


def test_force_approve_after_stop_with_whoever_approved(browser, server, watch, tmp_path):
    demo = server.demo(speed=6)
    sid = demo["id"]
    octx, org = organizer(browser, server, watch, demo, WIDE, "dark")
    mctx, maya = participant(browser, server, watch, demo, "Maya Chen", WIDE, "dark")
    dctx, dan = participant(browser, server, watch, demo, "Daniel Okafor", WIDE, "dark")
    pctx, priya = participant(browser, server, watch, demo, "Priya Raman", WIDE, "dark")
    everyone = [org, maya, dan, priya]
    # while the meeting runs nobody can approve: no Approve or Force approve button, a hint instead
    for p in everyone:
        b = p.locator(".minutes-bar")
        expect(b).to_contain_text("Draft · you can approve once the meeting ends", timeout=10_000)
        expect(b.get_by_role("button", name=re.compile("^(Approve|Force approve)"))).to_have_count(0)
    problems = run_axe(maya, "dark minutes bar while live")[0]
    for p in (maya, org):                                                # ⌘K: a hint instead of the commands
        p.keyboard.press("Meta+k" if p.evaluate("navigator.platform").startswith("Mac") else "Control+k")
        p.get_by_role("combobox", name="Search commands").fill("approve")
        options = p.get_by_role("option")
        hint = options.filter(has_text="Approve minutes: you can approve once the meeting ends")
        expect(hint).to_have_count(1)
        expect(options.filter(has_text=re.compile("^(Approve minutes|Force approve: close the approval now)$"))).to_have_count(0)
        hint.click()
        expect(p.locator(".toast").filter(has_text="You can approve once the meeting ends.")).to_be_visible()
    # Leo joins late and says yes (147 s into the script), and the action items said later (219 s, 233 s) show:
    # nothing froze the minutes early
    expect(maya.locator('.action-card[data-item="a1"]')).to_be_visible(timeout=40_000)
    expect(maya.locator('.action-card[data-item="a2"]')).to_be_visible(timeout=15_000)

    # Stop LiveMinutes: confirm, the bot leaves, the meeting ends; no more lines
    stop = org.get_by_role("button", name="Stop LiveMinutes")
    expect(stop).to_be_visible()
    stop.click()
    box = org.get_by_role("dialog", name="Stop LiveMinutes?")
    expect(box).to_contain_text("The bot leaves the meeting now")
    problems += run_axe(org, "dark stop dialog")[0]
    box.get_by_role("button", name="Stop LiveMinutes").click()
    expect(org.locator(".toast").filter(has_text="LiveMinutes stopped")).to_be_visible()
    for p in everyone:
        expect(p.locator(".state-chip")).to_contain_text("Ended", timeout=10_000)
    expect(stop).to_be_hidden()
    lines = maya.locator(".line").count()
    items = shown_items(maya)
    time.sleep(3)                                                        # the script would have said more by now
    assert maya.locator(".line").count() == lines
    assert server.get(f"/live/{sid}/api/snapshot")["session"]["status"] == "ended"
    assert shown_items(maya) == items

    # now everyone can approve: the buttons are back and the count starts
    for p in everyone:
        expect(p.locator(".minutes-bar")).to_contain_text("Approved by 0 of 4 · waiting for Maya, Daniel, Priya, Leo", timeout=10_000)
    expect(org.locator(".minutes-bar").get_by_role("button", name=re.compile("^Force approve"))).to_be_visible()
    approve_in(maya, False)
    for p in everyone:
        expect(p.locator(".minutes-bar")).to_contain_text("Approved by 1 of 4 · waiting for Daniel, Priya, Leo", timeout=10_000)

    # editing still works after Stop (before the lock); Daniel's approval and Maya's edit...
    approve_in(dan, False)
    for p in everyone:
        expect(p.locator(".minutes-bar")).to_contain_text("Approved by 2 of 4", timeout=10_000)
    first = dan.locator(".panel--summary .item").first
    first.hover()
    first.get_by_role("button", name="Edit (E)").click()
    dan.locator(".panel--summary textarea").fill("Daniel fixed this point after Stop.")
    dan.get_by_role("button", name="Save").click()
    # ...clears the approvals given before it, with a note, so people approve again
    for p in everyone:
        expect(p.locator(".minutes-bar")).to_contain_text("Approved by 0 of 4", timeout=10_000)
    expect(maya.locator(".minutes-bar .mb-note")).to_contain_text("Daniel edited the minutes after you approved. Please approve them again.")
    expect(priya.locator(".minutes-bar .mb-note")).to_contain_text("Daniel edited the minutes, so the approvals of Maya, Daniel were cleared")
    expect(org.locator(".minutes-bar")).to_contain_text("Changed after approval")
    approve_in(maya, False)
    for p in everyone:
        expect(p.locator(".minutes-bar")).to_contain_text("Approved by 1 of 4 · waiting for Daniel, Priya, Leo", timeout=10_000)

    # Force approve: a clearly labelled button, a confirm dialog naming who approved and who didn't
    org.locator(".minutes-bar").get_by_role("button", name=re.compile("^Force approve")).click()
    box = org.get_by_role("dialog", name="Force approve the minutes?")
    expect(box).to_contain_text("approved by 1 of 4 (Maya Chen)")
    expect(box).to_contain_text("Daniel Okafor, Priya Raman, Leo Martins are recorded as not approved")
    problems += run_axe(org, "dark force approve dialog")[0]
    box.get_by_role("textbox", name="Reason (optional)").fill("Agreed by email")
    box.get_by_role("button", name="Close approval now").click()
    for p in everyone:
        b = p.locator(".minutes-bar")
        expect(b).to_contain_text("Closed by organizer · approved by 1 of 4", timeout=10_000)
        expect(b).to_have_attribute("data-state", "partial")
    assert server.get(f"/test/hooks/{sid}") == [
        {"hook": "minutes_approved", "sid": sid, "approved_by": ["Maya Chen"], "closed": "organizer"}]
    expect(dan.get_by_role("button", name="Edit (E)")).to_have_count(0)
    problems += run_axe(org, "dark closed by organizer")[0]

    # the export and the print view say the same
    with org.expect_download() as dl:
        org.locator(".minutes-bar").get_by_role("button", name="Export").click()
    text = open(dl.value.path(), encoding="utf-8").read()
    assert "**Status:** Closed by the organizer (Organizer)" in text and "approved by 1 of 4 (Maya Chen)" in text
    assert "Not approved by Daniel Okafor, Priya Raman, Leo Martins." in text and "Reason: Agreed by email" in text
    org.evaluate("() => { window.print = () => {}; }")
    org.keyboard.press("Meta+k" if org.evaluate("navigator.platform").startswith("Mac") else "Control+k")
    org.get_by_role("combobox", name="Search commands").fill("print")
    org.keyboard.press("Enter")
    org.emulate_media(media="print")
    expect(org.locator("#print-minutes")).to_contain_text("approved by 1 of 4 (Maya Chen)")
    expect(org.locator("#print-minutes .pm-brand")).to_contain_text("Approved, closed")
    org.emulate_media(media="screen")
    # Maya withdraws: the minutes reopen and the knowledge base forgets them
    maya.locator(".minutes-bar").get_by_role("button", name="Withdraw my approval").click()
    maya.get_by_role("dialog", name="Withdraw your approval?").get_by_role("button", name="Withdraw").click()
    for p in everyone:
        expect(p.locator(".minutes-bar")).to_contain_text("Approved by 0 of 4", timeout=10_000)
    assert server.get(f"/test/hooks/{sid}")[-1] == {"hook": "minutes_unapproved", "sid": sid}
    for c in (mctx, dctx, pctx, octx):
        c.close()
    watch.closing = True
    assert not problems, "\n".join(problems)
    watch.check()


def test_source_chips_jump_to_the_lines_the_items_came_from(browser, server, watch):
    demo = server.demo(speed=20)
    ctx, page = participant(browser, server, watch, demo, "Priya Raman")
    wait_until_ended(server, demo["id"])
    page.reload()
    expect(page.locator(".action-card").nth(1)).to_be_visible(timeout=10_000)
    said = {ev["key"]: ev["text"] for ev in SCRIPT["events"] if "say" in ev}
    sources = {}
    for ev in SCRIPT["events"]:
        item = ev.get("summary") or ev.get("action")
        if item:
            sources[item["id"]] = [said[k] for k in item.get("source", [])]
    checked = 0
    for el in page.locator(".panel--summary .item[data-item], .action-card[data-item]").all():
        item_id = el.get_attribute("data-item")
        chips = el.locator(".src-chip")
        assert chips.count() >= 1, item_id
        for n in range(chips.count()):
            chip = chips.nth(n)
            line = page.locator(f'.line[data-id="{chip.get_attribute("data-line")}"]')
            chip.click()
            expect(line).to_have_attribute("aria-current", "true")           # jumped to it
            expect(line).to_have_class(re.compile(r"\bis-flash\b"))          # and highlighted it
            expect(page.locator('.line[aria-current="true"]')).to_have_count(1)
            expect(line).to_be_in_viewport()
            text = line.inner_text()
            assert any(src in text for src in sources[item_id]), (item_id, text)
            checked += 1
    assert checked >= 8
    ctx.close()
    watch.closing = True
    watch.check()


# Every visible part of the minutes bar: inside the bar, not on top of another part, no button or title cut short.
BAR_LAYOUT = """() => {
  const bar = [...document.querySelectorAll('.minutes-bar')].find((b) => b.offsetParent);
  const R = (e) => e.getBoundingClientRect();
  const vis = (e) => e.offsetParent && R(e).width > 0 && R(e).height > 0;
  const name = (e) => e.tagName === 'BUTTON' ? e.textContent.trim() : e.className;
  const b = R(bar), problems = [];
  const parts = [...bar.querySelectorAll(':scope > *:not(.mb-actions), .mb-actions > *')].filter(vis);
  for (let i = 0; i < parts.length; i++) for (let j = i + 1; j < parts.length; j++) {
    const p = R(parts[i]), q = R(parts[j]);
    if (Math.min(p.right, q.right) - Math.max(p.left, q.left) > 0.5 && Math.min(p.bottom, q.bottom) - Math.max(p.top, q.top) > 0.5)
      problems.push(`${name(parts[i])} overlaps ${name(parts[j])}`);
  }
  for (const e of parts) {
    const r = R(e);
    if (r.left < b.left - 0.5 || r.right > b.right + 0.5 || r.top < b.top - 0.5 || r.bottom > b.bottom + 0.5) problems.push(`${name(e)} outside the bar`);
  }
  for (const e of bar.querySelectorAll('button, h2, .mb-sub, .chip')) if (vis(e) && e.scrollWidth > e.clientWidth + 1) problems.push(`${name(e)} cut short`);
  if (b.left < -0.5 || b.right > innerWidth + 0.5) problems.push('bar wider than the window');
  return {problems, buttons: [...bar.querySelectorAll('button')].filter(vis).map((e) => e.textContent.trim())};
}"""


def test_organizer_name_survives_a_reload_and_the_minutes_bar_fits_every_button(browser, server, watch):
    """The organizer records as an attendee (Maya), so the bar has the most buttons: Export, Force approve and
    Approve minutes, then Withdraw my approval. At every width, light and dark, nothing overlaps or is cut short."""
    demo = server.demo(speed=30)
    wait_until_ended(server, demo["id"])
    octx, org = organizer(browser, server, watch, demo)
    edit_as(org, "Maya Chen")
    org.reload()                                                  # the stream's snapshot says "Organizer": keep Maya
    expect(org.locator(".me-btn")).to_contain_text("Maya")
    approve = org.locator(".minutes-bar").get_by_role("button", name="Approve minutes")
    expect(approve).to_be_visible(timeout=10_000)
    octx.close()
    problems = []
    for state in ("open", "maya approved"):
        if state == "maya approved":
            mctx, maya = participant(browser, server, watch, demo, "Maya Chen")
            approve_in(maya, False)
            expect(maya.locator(".minutes-bar")).to_contain_text("Approved by 1 of 4", timeout=10_000)
            mctx.close()
        want = ["Force approve", "Approve minutes" if state == "open" else "Withdraw my approval"]
        for theme_name in ("light", "dark"):
            for width in (1440, 1280, 1200, 1100, 768, 390, 320):
                ctx = new_context(browser, {"width": width, "height": 900 if width >= 768 else 844}, theme_name)
                ctx.add_init_script(f"localStorage.setItem('lm-org-name:{demo['id']}', 'Maya Chen')")
                page = watch.attach(ctx.new_page(), f"organizer {width}")
                page.goto(demo["organizer_url"])
                b = bar(page, width < 1200)
                expect(b.get_by_role("button", name=want[1])).to_be_visible(timeout=10_000)
                r = page.evaluate(BAR_LAYOUT)
                assert r["buttons"] == (["Export"] if width >= 1200 else []) + want, (state, theme_name, width, r)
                problems += [f"{state} {theme_name} {width}px: {p}" for p in r["problems"]]
                ctx.close()
    assert not problems, "\n".join(problems)
    watch.closing = True
    watch.check()
