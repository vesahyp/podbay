"""The phone app (mobile/app/) on an emulated iPhone 16 over made-up data,
with no AWS: Playwright serves the app's files and answers /api/ from
tests/fixtures/mobile/. The messages there are out of insert order and mix
chat messages, Head Jeeves' own lines and replies to board lines.

    make mobile-fixture                       shots + checks, into .shots/
    ... python scripts/mobile_fixture.py --app DIR --prefix before --no-check
    ... python scripts/mobile_fixture.py --part installed     one part alone

The parts (screens, stuck, installed, blur, sites) are independent, each with its
own browser, so they can run at the same time.

--app points at another copy of the app (an old commit, for a before
shot). Checks: the chat is in time order, each line reply shows in the
chat once and its answer only in the line's sheet, the sheet is in time
order, and the session that waits on a question is orange on the board
and the Machine tab, and the tab bar stays at the screen's bottom edge
when scrolled and after a reply sheet with the keyboard up closes (see
stuck_viewport), and whole on every tab when the page is shorter than the
screen (see short_pages, in WebKit).
"""

from __future__ import annotations

import argparse
import asyncio
import base64
import json
import mimetypes
import sys
import time
from datetime import datetime, timedelta
from pathlib import Path

from playwright.async_api import async_playwright

REPO = Path(__file__).resolve().parent.parent
FIX = REPO / "tests" / "fixtures" / "mobile"
OUT = REPO / ".shots"
ORIGIN = "https://app.podbay.test"
# The Sites tab's made-up file (scripts/sites_fixture.py).
SITES = json.loads((FIX / "sites.json").read_text())
TIME_KEYS = ("created", "delivered_at", "replied_at")
# podbay/model.py WAITING_ORANGE, the colour of a session that asks.
sys.path.insert(0, str(REPO))
from podbay.model import WAITING_ORANGE as WAITING_HEX  # noqa: E402

WAITING_RGB = "rgb({}, {}, {})".format(*(int(WAITING_HEX[i:i + 2], 16) for i in (1, 3, 5)))


def shifted() -> tuple[dict, dict]:
    """The fixture moved so its newest message is 3 minutes old, so the
    day labels read Today and Yesterday on every run."""
    state = json.loads((FIX / "state.json").read_text())
    msgs = json.loads((FIX / "messages.json").read_text())
    newest = max(m[k] for m in msgs["messages"] for k in TIME_KEYS if m.get(k))
    delta = int(time.time()) - 180 - newest
    for m in msgs["messages"]:
        for k in TIME_KEYS:
            if m.get(k):
                m[k] += delta
    now = int(time.time()) - 20
    for p in (state.get("pushes") or {}).get("items") or []:
        p["at"] += now - state["generated_at"]
    # The accounts' login ends and window resets keep their distance to now.
    for a in state.get("accounts") or []:
        for d, k in [(a, "login_ends_at")] + [(w, "resets_at") for w in a["windows"]]:
            if d.get(k):
                d[k] = (datetime.fromisoformat(d[k]) + timedelta(seconds=now - state["generated_at"])).isoformat()
    state["generated_at"] = now
    return state, msgs


# A board line id as podbay notify --line sends it: a session id, the key
# of headlines.json.
SESSION_ID = "07b643a0-5a8b-4b70-814d-fef34079c12b"


async def push_taps(page, state: dict, check) -> None:
    """A tapped push opens its line's sheet with the answer buttons. sw.js
    saves the tap's target in the "podbay-open" cache; this writes the same
    entry and checks that the page takes it in each way iOS brings the app
    up: started at its root with the hash dropped (app closed), made visible
    again (app in the background), and the worker's message. Headless
    Chromium shows no notifications, so scripts/sw_check.mjs proves the
    worker's half."""
    decision = state["board"]["sections"]["decision"][0]
    old = decision["id"]
    decision["id"] = SESSION_ID
    state["lines"][SESSION_ID] = state["lines"].pop(old)

    async def save(hash_: str, age_ms: int = 0) -> None:
        await page.evaluate("""([hash, age]) => caches.open("podbay-open").then(c => c.put("/__open",
            new Response(JSON.stringify({hash, at: Date.now() - age}), {headers: {"Content-Type": "application/json"}})))""",
                            [hash_, age_ms])

    async def sheet_for_line() -> tuple[bool, list[str]]:
        try:
            await page.wait_for_selector(".sheet .opts", timeout=4000)
        except Exception:  # noqa: BLE001
            return False, []
        opts = await page.locator(".sheet .opts button").all_inner_texts()
        quote = await page.locator(".sheet .quote").inner_text() if await page.locator(".sheet .quote").count() else ""
        return quote.strip() != "" and SESSION_ID in await page.evaluate("location.hash"), opts

    hash_ = f"#line/{SESSION_ID}"
    want = decision["options"]

    # App closed: iOS starts it at its root, without the hash.
    await page.goto(f"{ORIGIN}/#board", wait_until="networkidle")
    await save(hash_)
    await page.goto(f"{ORIGIN}/", wait_until="networkidle")
    ok, opts = await sheet_for_line()
    check("push tap, app closed: opens the line's sheet at the root URL", ok and opts == want, (ok, opts))
    await page.screenshot(path=str(OUT / "mobile-fixture-after-push-tap.png"))
    gone = await page.evaluate('caches.open("podbay-open").then(c => c.match("/__open")).then(r => !r)')
    check("push tap: the saved target is used once", gone)

    # App in the background: it becomes visible again.
    await page.goto(f"{ORIGIN}/#machine", wait_until="networkidle")
    await save(hash_)
    await page.evaluate('document.dispatchEvent(new Event("visibilitychange"))')
    ok, opts = await sheet_for_line()
    check("push tap, app in the background: opens the line's sheet", ok and opts == want, (ok, opts))

    # App open: the worker posts the line.
    await page.goto(f"{ORIGIN}/#thread", wait_until="networkidle")
    await page.evaluate(f'navigator.serviceWorker.dispatchEvent(new MessageEvent("message", {{data: {{type: "open", hash: {json.dumps(hash_)}}}}}))')
    ok, opts = await sheet_for_line()
    check("push tap, app open: the worker's message opens the line's sheet", ok and opts == want, (ok, opts))

    # A target from an old tap does not move the app.
    await page.goto(f"{ORIGIN}/#machine", wait_until="networkidle")
    await save(hash_, age_ms=10 * 60 * 1000)
    await page.goto(f"{ORIGIN}/#machine", wait_until="networkidle")
    await page.wait_for_timeout(500)
    check("push tap: an old saved target is ignored", await page.locator(".sheet").count() == 0
          and await page.evaluate("location.hash") == "#machine")


def fixture_me() -> dict:
    return {"email": "owner@example.com", "test": False, "can_send_until": int(time.time()) + 86400, "passkeys": 1, "enrol_open": False}


async def fixture_context(p, app_dir: Path, state: dict, msgs: dict, me: dict, engine: str = "chromium", css: dict | None = None):
    """A signed-in iPhone 16 browser context that serves the app from
    `app_dir` and answers /api/ from the given fixture objects. `css` maps
    text in app.css to what the installed app makes of it, for values the
    engine cannot emulate."""
    async def serve(route):
        url = route.request.url[len(ORIGIN):].split("?")[0].split("#")[0]
        if url.startswith("/api/"):
            body = {"/api/state": state, "/api/me": me, "/api/messages": msgs, "/api/stats": {"days": []},
                    "/api/sites": SITES if state.get("sites") else None}.get(url)
            if body is None:
                return await route.fulfill(status=404, json={"error": "fixture"})
            return await route.fulfill(json=body)
        if url == "/config.js":
            return await route.fulfill(body='window.PODBAY = {"region": "eu-north-1", "clientId": "fixture"};', content_type="text/javascript")
        path = app_dir / (url.lstrip("/") or "index.html")
        if not path.is_file():
            return await route.fulfill(status=404, body="")
        body = path.read_bytes()
        if url == "/app.css":
            for was, now in (css or {}).items():
                body = body.replace(was.encode(), now.encode())
        return await route.fulfill(body=body, content_type=mimetypes.guess_type(path.name)[0] or "application/octet-stream")

    browser = await getattr(p, engine).launch()
    device = dict(p.devices["iPhone 16"])
    ctx = await browser.new_context(**device, service_workers="block")
    await ctx.add_init_script("window.__PRERENDER__ = true")  # tracker off
    auth = {"access": "fixture", "refresh": "fixture", "exp": int(time.time() * 1000) + 3600_000, "email": "owner@example.com", "clientId": "fixture"}
    await ctx.add_init_script(f"localStorage.setItem('podbay.auth', {json.dumps(json.dumps(auth))});")
    await ctx.route(f"{ORIGIN}/**", serve)
    await ctx.route("https://cognito-idp.**", lambda r: r.fulfill(status=400, json={}))
    return browser, ctx


async def costs_checks(page, check) -> None:
    """The Costs screen over the fixture's made-up spend part: the Machine
    tab's card opens it, the account tiles switch, 30 days draws 30 bars,
    a service chip hides its segments, a bar tap shows that day, and the
    stale account says so."""
    await page.goto(f"{ORIGIN}/#machine", wait_until="networkidle")
    await page.evaluate("localStorage.removeItem('podbay.costs')")
    await page.click("[data-costs]")
    await page.wait_for_selector("#costs-chart svg")
    check("costs: the Machine card opens the Costs screen", "#costs" in page.url)
    check("costs: the run date shows", "Tue 3 Nov" in (await page.inner_text("#costs-run")))
    await page.click("[data-crange='30']")
    check("costs: 30 days draws 30 bars", await page.locator("#costs-chart [data-cbar]").count() == 30)
    colour = await page.get_attribute("[data-csvc='CloudFront'] svg rect", "stroke")
    before = await page.locator(f"#costs-chart rect[fill='{colour}']").count()
    await page.click("[data-csvc='CloudFront']")
    after = await page.locator(f"#costs-chart rect[fill='{colour}']").count()
    check("costs: a service chip hides its segments", before > 0 and after == 0, (before, after))
    await page.click("[data-csvc='CloudFront']")
    await page.locator("#costs-chart [data-cbar='25']").dispatch_event("click")
    detail = await page.inner_text("#costs-chart .rdetail")
    check("costs: a bar tap shows the day's services", "All services" in detail and "S3" in detail, detail[:120])
    await page.click("[data-cacct='home']")
    check("costs: a stale account says so", "home is stale" in (await page.inner_text("#main")))
    await page.click("[data-cacct='shop']")


async def accounts_checks(page, check) -> None:
    """The Claude accounts card over three made-up accounts: a login near
    its end, a fresh one and a logged-out one. Every bar fills toward the
    point where it runs out, and each row's text stays on one line."""
    await page.goto(f"{ORIGIN}/#machine", wait_until="networkidle")
    await page.wait_for_selector(".accts .acctrow")
    rows = await page.locator(".accts .acctrow").evaluate_all("""els => els.map(e => { const b = e.querySelector('.bar b'), r = e.querySelector('.r');
        return [e.querySelector('.k').textContent, parseFloat(b.style.width), b.className, r.textContent,
                r.getClientRects()[0].height < 20 && r.scrollWidth <= r.clientWidth + 1]; })""")
    logins = [r[1:4] for r in rows if r[0] == "Login"]
    check("accounts: a login near its end is nearly full and amber, a fresh one nearly empty, a logged-out one full and red",
          logins == [[93, "warn", "ends in 2 d"], [1, "", "ends in 30 d"], [100, "hot", "logged out"]], logins)
    windows = [r[1:4] for r in rows if r[0] != "Login"]
    check("accounts: a window row says what its number is", windows == [
        [42, "", "42% used, resets in 2 h"], [100, "hot", "100% used, resets in 23 h"],
        [15, "", "15% used, resets in 3 d"], [0, "", "0% used"]], windows)
    check("accounts: every row's text is on one line", all(r[4] for r in rows), rows)


async def releases_checks(page, check) -> None:
    """The Release watch screen over the fixture's made-up releases part:
    the Nightly tab's card opens it, a push link (#releases) opens it
    straight, the pushed item says when, and the per-source bars draw."""
    await page.goto(f"{ORIGIN}/#nightly", wait_until="networkidle")
    await page.click("[data-releases]")
    await page.wait_for_selector(".rwitem")
    check("releases: the Nightly card opens the screen", "#releases" in page.url)
    await page.goto(f"{ORIGIN}/#board", wait_until="networkidle")
    await page.goto(f"{ORIGIN}/#releases", wait_until="networkidle")
    await page.wait_for_selector(".rwitem")
    main_text = (await page.inner_text("#main")).lower()
    check("releases: a push link opens the screen", "could remove a part" in main_text and "another runner" in main_text, main_text[:160])
    pushed = await page.inner_text(".rwitem.pushed")
    check("releases: the pushed item says when", "pushed 21.11 10:20" in pushed, pushed[:160])
    n_items = await page.locator(".rwitem").count()
    check("releases: each title links to its source in a new tab",
          await page.locator(".rwitem h3 a[target=_blank][href^='http']").count() == n_items
          and await page.locator(".rwitem a.rwsrc").count() == n_items, n_items)
    check("releases: one bar per source", await page.locator(".bar b.rwall").count() == 2)
    check("releases: the Nightly tab is on", await page.get_attribute(".tab.on", "data-tab") == "nightly")


async def pushes_checks(page, check) -> None:
    """The Pushes tab over the fixture's made-up pushes: newest first, an
    open alarm says so on the tab and the card, a fixed one says OK now,
    a push that reached no device says so, a Head Jeeves push opens its
    board line, a release-watch push its screen, and an outside link in a
    body is a link."""
    await page.goto(f"{ORIGIN}/#board", wait_until="networkidle")
    await page.click("[data-tab='pushes']")
    await page.wait_for_selector(".pitem")
    check("pushes: the tab opens the list", "#pushes" in page.url)
    titles = await page.locator(".pitem h3").all_inner_texts()
    check("pushes: newest first", titles[:1] == ["fixture-mac: Head Jeeves"] and len(titles) == 6, titles)
    check("pushes: the tab badge counts open alarms", (await page.inner_text("[data-tab='pushes'] .badge")) == "1")
    text = (await page.inner_text("#main")).lower()
    check("pushes: open and fixed alarms", "still in alarm: shop-api-down" in text and "ok now" in text, text[:200])
    check("pushes: a push no device took", "no device took it" in text)
    check("pushes: the outside link is a link", await page.locator(".pitem .pbody a[href='https://example.com/runbook']").count() == 1)
    check("pushes: the per-day chart draws", await page.locator(".chartcard svg rect").count() >= 1)
    await page.click("[data-open-push='releases']")
    await page.wait_for_selector(".rwitem")
    check("pushes: a release-watch push opens its screen", "#releases" in page.url)
    await page.goto(f"{ORIGIN}/#pushes", wait_until="networkidle")
    await page.click("[data-open-push='line/fixture-decision']")
    await page.wait_for_selector(".sheet")
    check("pushes: a Head Jeeves push opens its board line", "#line/fixture-decision" in page.url and await page.get_attribute(".tab.on", "data-tab") == "board")
    await page.goto(f"{ORIGIN}/#pushes", wait_until="networkidle")
    await page.click("[data-open-push='board'] h3")
    await page.wait_for_timeout(300)
    check("pushes: a push linked to the board opens the board", await page.get_attribute(".tab.on", "data-tab") == "board", page.url)
    await page.goto(f"{ORIGIN}/#pushes", wait_until="networkidle")
    check("pushes: an alarm push has nothing to open", await page.locator(".pitem:not(.tap)").count() == 3)


# The home-screen app on an iPhone 16: the whole 852 pt screen, no Safari bars.
SCREEN_H = 852
# The iOS keyboard with its suggestion bar, about this tall.
KEYBOARD_H = 300


async def stuck_viewport(p, app_dir: Path, state: dict, msgs: dict, prefix: str, check) -> None:
    """The tab bar at the bottom edge of the screen at every scroll
    position, and after a reply sheet with the keyboard up is closed.
    iOS 26 in standalone mode can keep the keyboard's shorter layout
    viewport after the keyboard is gone (WebKit bug 297779), and anything at
    bottom: 0 then floats mid-screen with the board drawn under it. Here
    that state is made by shrinking the viewport by the keyboard's height
    and leaving it short after the sheet closes; the shot is taken past the
    viewport's end (captureBeyondViewport), so it shows the whole screen as
    the phone does."""
    browser, ctx = await fixture_context(p, app_dir, state, msgs, fixture_me())
    await ctx.add_init_script("Object.defineProperty(navigator, 'standalone', {get: () => true});")
    page = await ctx.new_page()
    await page.set_viewport_size({"width": 393, "height": SCREEN_H})
    cdp = await ctx.new_cdp_session(page)

    async def screen(name: str) -> float:
        """Shot of the whole screen; returns where the tab bar's bottom
        edge is drawn, in pt from the top of the screen."""
        await page.wait_for_timeout(150)
        # Measured first: the capture resizes the page for a moment.
        y, bottom = await page.evaluate("[scrollY, document.querySelector('#tabs').getBoundingClientRect().bottom]")
        shot = await cdp.send("Page.captureScreenshot", {"captureBeyondViewport": True, "clip": {"x": 0, "y": y, "width": 393, "height": SCREEN_H, "scale": 1}})
        (OUT / f"mobile-fixture-{prefix}-screen-{name}.png").write_bytes(base64.b64decode(shot["data"]))
        await page.wait_for_timeout(100)
        return bottom

    await page.goto(f"{ORIGIN}/#board", wait_until="networkidle")
    await page.wait_for_timeout(300)
    end = await page.evaluate("document.documentElement.scrollHeight - innerHeight")
    for name, y in (("top", 0), ("middle", end // 2), ("end", end)):
        await page.evaluate(f"window.scrollTo(0, {y})")
        bottom = await screen(f"board-{name}")
        check(f"tab bar: at the screen's bottom edge, board scrolled to the {name}", abs(bottom - SCREEN_H) <= 1, bottom)
    await page.evaluate(f"window.scrollTo(0, {end // 2})")
    # A Reply button already on screen, so the board keeps its place.
    await page.evaluate("""() => [...document.querySelectorAll('button[data-reply], button.thr')]
        .find(b => { const r = b.getBoundingClientRect(); return r.top > 80 && r.bottom < innerHeight - 120; }).click()""")
    await page.wait_for_selector(".sheet textarea")
    await page.locator(".sheet textarea").focus()
    # A resize here puts the page back at its top; the keyboard does not.
    y = await page.evaluate("scrollY")
    await page.set_viewport_size({"width": 393, "height": SCREEN_H - KEYBOARD_H})
    await page.evaluate(f"window.scrollTo(0, {y})")
    await screen("sheet-keyboard")
    await page.locator(".scrim").click(position={"x": 200, "y": 40})
    await page.wait_for_timeout(700)
    bottom = await screen("sheet-closed")
    check("tab bar: at the screen's bottom edge after the sheet closes, viewport left short", abs(bottom - SCREEN_H) <= 1, bottom)
    await page.evaluate("window.scrollBy(0, 300)")
    bottom = await screen("sheet-closed-scrolled")
    check("tab bar: still at the bottom edge after scrolling on", abs(bottom - SCREEN_H) <= 1, bottom)
    y = await page.evaluate("scrollY")
    await page.set_viewport_size({"width": 393, "height": SCREEN_H})
    await page.evaluate(f"window.scrollTo(0, {y})")
    bottom = await screen("viewport-back")
    check("tab bar: at the bottom edge once the viewport is whole again", abs(bottom - SCREEN_H) <= 1, bottom)
    await browser.close()


# The status bar and the home indicator of the iPhone 16, in pt.
SAFE_TOP, SAFE_BOTTOM = 59, 34
# What the installed app makes of these; Playwright emulates none of them.
INSTALLED_CSS = {
    "env(safe-area-inset-top, 0px)": f"{SAFE_TOP}px",
    "env(safe-area-inset-bottom, 0px)": f"{SAFE_BOTTOM}px",
    "@media (display-mode: standalone)": "@media all",
    "100lvh": f"{SCREEN_H}px",
}


async def short_pages(p, app_dir: Path, state: dict, msgs: dict, prefix: str, check) -> None:
    """The tab bar on every tab of the installed app, in WebKit, with pages
    shorter and longer than the screen.

    With a black-translucent status bar iOS gives the app a viewport one
    status bar short (793 of 852 pt) while the page fits in it, and the
    whole screen when the page is longer. Nothing is drawn below a short
    viewport. Playwright's WebKit does not do this, so fit() applies that
    rule after each step; the short viewport was measured on a phone
    through the app's viewport-stuck events. The shots put the undrawn band
    back under the viewport, as the phone shows it."""
    empty = json.loads(json.dumps(state))
    empty["board"]["sections"] = {}
    empty["board"]["summary"] = "Nothing waits on you."
    empty.update(sessions=[], accounts=[], nightly={"days": [], "jobs": []}, runs={}, releases=None, spend=None, pushes={"days": 30, "items": []})
    one = json.loads(json.dumps(empty))
    one["board"]["sections"] = {"progress": state["board"]["sections"]["progress"][:1]}
    served = dict(empty)
    talk = {**msgs, "messages": []}
    browser, ctx = await fixture_context(p, app_dir, served, talk, fixture_me(), engine="webkit", css=INSTALLED_CSS)
    await ctx.add_init_script("Object.defineProperty(navigator, 'standalone', {get: () => true});")
    page = await ctx.new_page()
    frame = await ctx.new_page()
    await frame.set_viewport_size({"width": 393, "height": SCREEN_H})

    async def fit() -> None:
        content = await page.evaluate("document.documentElement.getBoundingClientRect().height")
        height = SCREEN_H if content > SCREEN_H - SAFE_TOP else SCREEN_H - SAFE_TOP
        if page.viewport_size["height"] != height:
            await page.set_viewport_size({"width": 393, "height": height})
        await page.wait_for_timeout(200)

    async def bar(what: str, name: str, stays_short: bool = False) -> None:
        if not stays_short:
            await fit()
        m = await page.evaluate("""() => ({
            drawn: innerHeight, bar: document.querySelector('#tabs').getBoundingClientRect().bottom,
            tabs: [...document.querySelectorAll('#tabs .tab')].map(t => { const r = document.createRange(); r.selectNodeContents(t); return [t.innerText.trim(), r.getBoundingClientRect().bottom]; })})""")
        shot = base64.b64encode(await page.screenshot()).decode()
        await frame.set_content(f'<meta name="viewport" content="width=device-width"><body style="margin:0;background:#050505"><img width="393" src="data:image/png;base64,{shot}">')
        await frame.screenshot(path=str(OUT / f"mobile-fixture-{prefix}-installed-{name}.png"))
        want = 6 if served.get("sites") else 5
        whole = len(m["tabs"]) == want and all(t and bottom <= m["drawn"] for t, bottom in m["tabs"])
        check(f"installed, {what}: the bar shows all {want} names", whole, m)
        if not stays_short:
            check(f"installed, {what}: the bar ends at the screen's edge", abs(m["bar"] - SCREEN_H) <= 1 and m["drawn"] == SCREEN_H, m)

    async def open_tab(tab: str) -> None:
        await page.click(f"#tabs [data-tab={tab}]")
        await page.wait_for_timeout(150)

    await page.set_viewport_size({"width": 393, "height": SCREEN_H - SAFE_TOP})
    await page.goto(f"{ORIGIN}/#board", wait_until="networkidle")
    await bar("empty Board after launch", "launch")
    await open_tab("machine")
    await fit()
    for tab in ("board", "machine", "nightly", "thread", "pushes", "sites"):
        await open_tab(tab)
        await bar(f"short {tab}", f"short-{tab}")
        if tab in ("board", "nightly"):
            over = await page.evaluate("document.documentElement.scrollHeight - innerHeight")
            check(f"installed, short {tab}: nothing to scroll", over == 0, over)
    served.update(one)
    await page.goto("about:blank")
    await page.goto(f"{ORIGIN}/#machine", wait_until="networkidle")
    await fit()
    await open_tab("board")
    await bar("Board with one line", "one-line")
    await page.evaluate("""() => { for (const h of [true, false]) {
        Object.defineProperty(document, 'hidden', {configurable: true, get: () => h});
        document.dispatchEvent(new Event('visibilitychange')); } }""")
    await page.wait_for_timeout(700)
    await bar("back from the background", "background")
    await page.locator("main button[data-reply]").first.click()
    await page.locator(".sheet textarea").focus()
    await page.set_viewport_size({"width": 393, "height": SCREEN_H - KEYBOARD_H})
    await page.locator(".scrim").click(position={"x": 200, "y": 40})
    await page.wait_for_timeout(700)
    await bar("keyboard opened and closed", "keyboard")
    # Whatever the reason for a short viewport, the names stay inside it.
    await page.set_viewport_size({"width": 393, "height": SCREEN_H - SAFE_TOP})
    await page.wait_for_timeout(300)
    await bar("viewport one status bar short all the same", "stays-short", stays_short=True)

    served.update(state)
    talk.update(msgs)
    await page.goto("about:blank")
    await page.goto(f"{ORIGIN}/#board", wait_until="networkidle")
    for tab in ("board", "machine", "nightly", "thread", "pushes", "sites"):
        await open_tab(tab)
        await fit()
        await page.evaluate("window.scrollTo(0, document.documentElement.scrollHeight)")
        await bar(f"full {tab}, at its end", f"full-{tab}")
        gap = await page.evaluate("""() => { const last = [...document.querySelectorAll('main *')].filter(e => !e.closest('.composer') && e.getClientRects().length)
            .reduce((y, e) => Math.max(y, e.getBoundingClientRect().bottom), 0);
            return (document.querySelector('.composer') || document.querySelector('#tabs')).getBoundingClientRect().top - last; }""")
        check(f"installed, full {tab}: the last item is clear of the bar", gap >= 0, gap)
    await browser.close()


async def sites_checks(p, app_dir: Path, state: dict, msgs: dict, prefix: str, check, real: str | None = None) -> None:
    """The Sites tab in WebKit on an iPhone 16: it fetches its file only when
    it opens, every section draws, and a tap on each kind of row filters,
    with the filter shown as a chip that removes it. `real` swaps in a
    sites.json from the Mac for a local look (the shots stay in .shots/)."""
    global SITES
    if real:
        SITES = json.loads(Path(real).read_text())
    browser, ctx = await fixture_context(p, app_dir, state, msgs, fixture_me(), engine="webkit")
    page = await ctx.new_page()
    errors: list[str] = []
    page.on("pageerror", lambda e: errors.append(str(e)))
    asked: list[str] = []
    page.on("request", lambda r: asked.append(r.url) if "/api/sites" in r.url else None)
    shot = 0

    async def snap(name: str) -> None:
        nonlocal shot
        shot += 1
        height = await page.evaluate("document.documentElement.scrollHeight")
        await page.set_viewport_size({"width": 393, "height": max(852, height)})
        await page.screenshot(path=str(OUT / f"mobile-fixture-{prefix}-sites-{shot:02d}-{name}.png"))
        await page.set_viewport_size({"width": 393, "height": 852})

    async def tap(sel: str) -> None:
        await page.locator(sel).first.click()
        await page.wait_for_timeout(150)

    async def text() -> str:
        return await page.locator("main").inner_text()

    await page.goto(f"{ORIGIN}/#board", wait_until="networkidle")
    check("sites: the file is not fetched before the tab opens", not asked, asked)
    await tap("#tabs [data-tab=sites]")
    await page.wait_for_selector("main .stiles")
    check("sites: the file is fetched when the tab opens", len(asked) == 1, asked)
    await snap("all")
    before = await text()
    for metric in ("c", "i", "err", "v"):
        await tap(f"[data-smetric={metric}]")
        check(f"sites: the {metric} tile picks the list", await page.locator(f".stile.m-{metric}.on, .stile.on[data-smetric={metric}]").count() == 1)
        if metric == "i":
            await snap("impressions")
    # A press and a drag read the day nearest the finger (finding 7).
    chart = page.locator("svg.schart").first
    box = await chart.bounding_box()
    geo = await chart.evaluate("e => ({x: +e.dataset.scx, w: +e.dataset.scw, n: +e.dataset.scn, v: +e.dataset.scv})")
    def at(k: int) -> float:
        return box["x"] + (geo["x"] + k * geo["w"] / (geo["n"] - 1)) / geo["v"] * box["width"]
    async def marker() -> float:
        return await page.locator("svg.schart").first.evaluate("e => { const l = [...e.querySelectorAll('line')].find(x => x.getAttribute('stroke') === '#9a917c'); return l ? +l.getAttribute('x1') : -1; }")
    want = lambda k: geo["x"] + k * geo["w"] / (geo["n"] - 1)
    await page.mouse.move(at(5), box["y"] + box["height"] / 2)
    await page.mouse.down()
    await page.wait_for_timeout(120)
    first = await marker()
    await page.mouse.move(at(17), box["y"] + box["height"] / 2, steps=6)
    await page.wait_for_timeout(120)
    dragged = await marker()
    await page.mouse.up()
    check("sites: a tap on the chart reads the day under it", abs(first - want(5)) < 0.6, (first, want(5)))
    check("sites: a drag moves the reading to the nearest day", abs(dragged - want(17)) < 0.6, (dragged, want(17)))
    check("sites: the reading names the day", "same day before" in await page.locator(".sread").first.inner_text())
    await tap("[data-shtab=loc]")
    await tap("main .brow[data-sfilter]")
    check("sites: a row tap filters every site", await page.locator(".fchip").count() == 1 and await text() != before)
    await snap("filtered")
    await tap(".fchip button")
    check("sites: the chip's × removes the filter", await page.locator(".fchip").count() == 0)
    boxes = [await page.locator("[data-speriod]").nth(k).bounding_box() for k in range(4)]
    check("sites: four periods on one row, each easy to tap",
          len({round(b["y"]) for b in boxes}) == 1 and all(b["height"] >= 44 and b["width"] >= 80 for b in boxes), boxes)
    for k, name in ((0, "7 days"), (2, "3 months"), (3, "6 months"), (1, "28 days")):
        await page.locator("[data-speriod]").nth(k).click()
        await page.wait_for_timeout(150)
        check(f"sites: {name} draws", await page.locator("[data-speriod].on").inner_text() == name)
        if name == "6 months":
            # Half a year: a press still reads the day under the finger.
            await chart.scroll_into_view_if_needed()
            box = await chart.bounding_box()
            geo = await chart.evaluate("e => ({x: +e.dataset.scx, w: +e.dataset.scw, n: +e.dataset.scn, v: +e.dataset.scv})")
            await page.mouse.move(at(100), box["y"] + box["height"] / 2)
            await page.mouse.down()
            await page.wait_for_timeout(120)
            long = await marker()
            await page.mouse.up()
            check("sites: a tap on the 6 month chart reads the day under it", geo["n"] > 91 and abs(long - want(100)) < 1.8, (geo["n"], long, want(100)))
            check("sites: 6 months shows no change", await page.locator("main .d.up, main .d.down").count() == 0)
            await snap("all-6m")
    first_site = await page.locator(".slist .siterow").first.get_attribute("data-ssite")
    await tap(".slist .siterow")
    await page.wait_for_selector("main [data-sback]")
    await snap("site")
    for m in ("s", "pv", "err", "v"):
        await tap(f"[data-sm={m}]")
    for tab in ("page", "loc", "dev", "src"):
        await tap(f"[data-sstab={tab}]")
    total = await page.locator(".stile").first.inner_text()
    await tap("main .brow[data-sfilter=src]")
    check("sites: a source filters the site page", await page.locator(".fchip").count() == 1 and await page.locator(".stile").first.inner_text() != total)
    await tap(".fchip button")
    if await page.locator("[data-sgtab]").count():
        for tab in ("k", "co", "dv", "q"):
            await tap(f"[data-sgtab={tab}]")
        await snap("site-google")
        g_before = await page.locator(".grid3").inner_text()
        await tap("main .grow[data-sgfilter]")
        check("sites: a search row filters Found on Google", await page.locator(".fchip").count() == 1 and await page.locator(".grid3").inner_text() != g_before)
        await snap("site-google-filtered")
        await tap(".fchip button")
        await tap("[data-ssearch]")
        check("sites: Open in Search opens the Search section", await page.locator("[data-ssec=search].on").count() == 1)
    await tap("[data-ssec=search]")
    await snap("search")
    for k in ("pos", "i", "c"):
        await tap(f"[data-sgon={k}]")
    await tap("[data-sgon=c]")
    await tap("[data-sgon=i]")
    hosts = await page.locator("[data-sghost]").count()
    check("sites: Search offers every host with Search Console data", hosts >= 2, hosts)
    await page.locator("[data-sghost]").nth(hosts - 1).click()
    await page.wait_for_timeout(150)
    for tab in ("k", "co", "dv", "q"):
        await tap(f"[data-sgtab={tab}]")
        if await page.locator("main .grow[data-sgfilter]").count():
            await tap("main .grow[data-sgfilter]")
    check("sites: Search filters stack as chips", await page.locator(".fchip").count() >= 2)
    await snap("search-filtered")
    await tap(".fchips .btn")
    check("sites: Clear all removes every chip", await page.locator(".fchip").count() == 0)
    await tap("[data-ssec=insights]")
    await snap("insights")
    if await page.locator(".ins .btn").count():
        await tap(".ins .btn")
    await tap("[data-ssec=health]")
    await snap("health")
    if await page.locator(".hgroup .siterow").count():
        await tap(".hgroup .siterow")
        check("sites: a site in Health opens it", await page.locator("[data-sback]").count() == 1)
    check("sites: a site opened from the list stays named", bool(first_site))
    # Every section in every period, and a site page with its Google card.
    for k, name in ((0, "7d"), (1, "28d"), (2, "3m"), (3, "6m")):
        await page.locator("[data-speriod]").nth(k).click()
        for sec in ("sites", "insights", "search", "health"):
            await tap(f"[data-ssec={sec}]")
            body = await text()
            check(f"sites: {sec} over {name} draws", "NaN" not in body and "Infinity" not in body, sec)
            if name in ("3m", "6m"):
                await snap(f"{sec}-{name}")
        await tap("[data-ssec=sites]")
        if await page.locator(".slist .siterow").count():
            await tap(".slist .siterow")
            if name in ("3m", "6m"):
                await snap(f"site-{name}")
            await tap("[data-sback]")
    check("sites: one fetch for all of it", len(asked) == 1, asked)
    check("sites: no page errors", not errors, errors)
    await browser.close()


async def sites_retry(p, app_dir: Path, state: dict, msgs: dict, check) -> None:
    """A failed fetch of the sites file is tried again when the tab opens
    again and when the refresh is tapped (finding 2)."""
    for how in ("reopen", "refresh"):
        browser, ctx = await fixture_context(p, app_dir, state, msgs, fixture_me(), engine="webkit")
        calls = {"n": 0}

        async def flaky(route):
            calls["n"] += 1
            if calls["n"] == 1:
                return await route.fulfill(status=503, json={"error": "fixture"})
            return await route.fulfill(json=SITES)
        await ctx.route(f"{ORIGIN}/api/sites", flaky)
        page = await ctx.new_page()
        await page.goto(f"{ORIGIN}/#board", wait_until="networkidle")
        await page.locator("#tabs [data-tab=sites]").click()
        await page.wait_for_timeout(400)
        failed = "Could not load" in await page.locator("main").inner_text()
        if how == "reopen":
            await page.locator("#tabs [data-tab=board]").click()
            await page.locator("#tabs [data-tab=sites]").click()
        else:
            await page.locator("#fresh").click()
        await page.wait_for_timeout(600)
        loaded = await page.locator("main .stiles").count() > 0
        check(f"sites: a failed fetch shows its error, and {how} tries again", failed and loaded and calls["n"] == 2, (failed, loaded, calls["n"]))
        await browser.close()


async def blur_checks(p, app_dir: Path, state: dict, msgs: dict, check) -> None:
    """A redraw that removes the focused chat box blurs it first (a removed
    box never blurs, and iOS then keeps the keyboard's short viewport):
    a tab tap, a /me change that redraws the chat, and the passkey 403."""
    me = fixture_me()
    browser, ctx = await fixture_context(p, app_dir, state, msgs, me)
    page = await ctx.new_page()
    await ctx.route(f"{ORIGIN}/api/messages", lambda r: r.fulfill(status=403, json={"error": "passkey"}) if r.request.method == "POST" else r.fallback())
    await page.goto(f"{ORIGIN}/#thread", wait_until="networkidle")
    await page.wait_for_selector("#chat")

    async def focused() -> str:
        """BLURRED when a focusout reached the document while the box was
        still in the page; Chromium drops a removed box's focus silently."""
        await page.wait_for_timeout(400)
        n = await page.evaluate("window.__blurs")
        await page.evaluate("window.__blurs = 0")
        return "BLURRED" if n else "NOT BLURRED"

    async def watch() -> None:
        await page.evaluate("window.__blurs = 0; document.addEventListener('focusout', e => { if (e.target.id === 'chat' && e.target.isConnected) window.__blurs++; })")

    await watch()
    await page.focus("#chat")
    await page.click("#tabs [data-tab=machine]")
    check("blur: a tab tap while the chat box has focus", await focused() == "BLURRED", await focused())
    await page.goto(f"{ORIGIN}/#thread", wait_until="networkidle")
    await page.wait_for_selector("#chat")
    await watch()
    await page.focus("#chat")
    me["passkeys"] = 2
    await page.evaluate("document.dispatchEvent(new Event('visibilitychange'))")
    check("blur: /me changes while the chat box is empty and focused", await focused() == "BLURRED", await focused())
    await page.wait_for_selector("#chat")
    await watch()
    await page.fill("#chat", "hello")
    await page.focus("#chat")
    await page.click("[data-chat-send]")
    check("blur: the passkey 403 on send", await focused() == "BLURRED", await focused())
    await browser.close()


async def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--app", default=str(REPO / "mobile" / "app"))
    ap.add_argument("--prefix", default="after")
    ap.add_argument("--no-check", action="store_true")
    ap.add_argument("--part", choices=("screens", "stuck", "installed", "blur", "sites"), help="run one part; all by default")
    ap.add_argument("--sites", help="a real sites.json for the sites part, for a local look; shots only, never committed")
    args = ap.parse_args()
    app_dir = Path(args.app)
    OUT.mkdir(exist_ok=True)
    state, msgs = shifted()
    me = fixture_me()
    failures: list[str] = []
    errors: list[str] = []

    def check(name: str, ok: bool, detail: object = "") -> None:
        print(f"{'ok  ' if ok else 'FAIL'} {name}" + ("" if ok else f"  {detail}"))
        if not ok:
            failures.append(name)

    async def screens(p) -> None:
        browser, ctx = await fixture_context(p, app_dir, state, msgs, me)
        page = await ctx.new_page()
        page.on("pageerror", lambda e: errors.append(str(e)))

        async def full(name: str) -> None:
            height = await page.evaluate("document.documentElement.scrollHeight")
            await page.set_viewport_size({"width": 393, "height": max(659, height)})
            await page.screenshot(path=str(OUT / f"mobile-fixture-{args.prefix}-{name}.png"))
            await page.set_viewport_size({"width": 393, "height": 659})

        await page.goto(f"{ORIGIN}/#thread", wait_until="networkidle")
        await page.wait_for_timeout(400)
        await page.screenshot(path=str(OUT / f"mobile-fixture-{args.prefix}-thread.png"))
        bottom = await page.evaluate("window.innerHeight + window.scrollY >= document.documentElement.scrollHeight - 4")
        await full("thread-full")

        if not args.no_check:
            ats = await page.locator("#thread-list [data-at]").evaluate_all("els => els.map(e => Number(e.dataset.at))")
            check("chat: every item is in time order", len(ats) > 0 and ats == sorted(ats), ats)
            line_msgs = [m for m in msgs["messages"] if m.get("line") not in (None, "head-jeeves")]
            entries = await page.locator("#thread-list .lref").count()
            check("chat: one compact entry per line reply", entries == len(line_msgs), (entries, len(line_msgs)))
            answers = [m["reply"] for m in line_msgs if m.get("reply") and not m["line"].startswith("new-session:")]
            listed = await page.locator("#thread-list").inner_text()
            check("chat: a line's answer is not in the chat", not any(a in listed for a in answers))
            says = [m["text"] for m in msgs["messages"] if m.get("from") == "head-jeeves"]
            hj = await page.locator("#thread-list .b.hj").all_inner_texts()
            check("chat: say lines are Head Jeeves messages", all(any(s in h for h in hj) for s in says))
            check("chat: opens at the newest message", bottom)

        # A tap on the compact entry opens the line's sheet with its history.
        entry = page.locator("#thread-list .lref").first
        if await entry.count():
            await entry.click()
            await page.wait_for_selector(".sheet")
            await page.wait_for_timeout(200)
            await page.screenshot(path=str(OUT / f"mobile-fixture-{args.prefix}-sheet-from-chat.png"))
            if not args.no_check:
                ats = await page.locator(".sheet [data-at]").evaluate_all("els => els.map(e => Number(e.dataset.at))")
                check("sheet: the line's replies in time order", len(ats) >= 2 and ats == sorted(ats), ats)
            await page.locator(".sheet button[data-close]").first.click()

        await page.locator("button[data-tab=board]").click()
        await page.wait_for_selector("main h1")
        await full("board")
        if not args.no_check:
            check("board: a line shows its replies", await page.locator("button.thr").count() >= 2)
            # The session that waits on a question (tests/fixtures/mobile):
            # orange, in the one --waiting token.
            token = await page.evaluate("getComputedStyle(document.documentElement).getPropertyValue('--waiting').trim()")
            waiting = page.locator(".card.waiting")
            check("board: the session that asks is marked", await waiting.count() == 1)
            if await waiting.count():
                colour = await waiting.first.evaluate("e => getComputedStyle(e).borderLeftColor")
                check("board: drawn in the waiting orange", colour == WAITING_RGB and token.lower() == WAITING_HEX, (colour, token))
        # A long line: folded as it is, a tap shows all of it and its link,
        # a second tap folds it. The before app has no fold: the shots show the cut.
        long_card = page.locator("#line-shipped\\:fixture-import")
        folded_text = await long_card.locator(".line").inner_text()
        await long_card.scroll_into_view_if_needed()
        await long_card.screenshot(path=str(OUT / f"mobile-fixture-{args.prefix}-long-folded.png"))
        await long_card.locator(".line").click()
        await page.wait_for_timeout(200)
        await long_card.screenshot(path=str(OUT / f"mobile-fixture-{args.prefix}-long-unfolded.png"))
        if not args.no_check:
            full_text = state["board"]["sections"]["shipped"][-1]["full"]
            check("board: a cut-off line is folded at first", folded_text.endswith("…") and await long_card.locator("a.link").count() == 1)
            check("board: a tap shows the whole text and the link", await long_card.locator(".line").inner_text() == full_text and await long_card.locator("a.link").is_visible())
            await long_card.locator(".line").click()
            await page.wait_for_timeout(200)
            check("board: a second tap folds it again", await long_card.locator(".line").inner_text() == folded_text)
            short = page.locator("#line-shipped\\:fixture-login .fold")
            check("board: a line that is not cut has no fold", await short.count() == 0)
            login = page.locator("#line-shipped\\:fixture-login dl.wasnow")
            check("board: a shipped line shows was and now under it",
                  await login.count() == 1 and "Was" in await login.inner_text() and "Sign-in sends a one-time code" in await login.inner_text())
            check("board: a decision shows was and now under it", await page.locator(".card.ask dl.wasnow").count() == 1)
        reply = page.locator("button.thr").first
        if await reply.count():
            await reply.click()
            await page.wait_for_selector(".sheet")
            await page.wait_for_timeout(200)
            await page.screenshot(path=str(OUT / f"mobile-fixture-{args.prefix}-sheet.png"))
            await page.locator(".sheet button[data-close]").first.click()

        await page.locator("button[data-tab=machine]").click()
        await page.wait_for_timeout(300)
        await full("machine")
        if not args.no_check:
            rows = page.locator(".srow.waiting")
            check("machine: the asking session's row is orange", await rows.count() == 1)
            if await rows.count():
                colour = await rows.first.locator(".k").evaluate("e => getComputedStyle(e).color")
                check("machine: in the waiting orange", colour == WAITING_RGB, colour)
                check("machine: asking sessions first", "waiting" in (await page.locator(".srow").first.get_attribute("class") or ""))
        if not args.no_check:
            await accounts_checks(page, check)
        card = page.locator("h2:text-is('Claude accounts') + article")
        await card.screenshot(path=str(OUT / f"mobile-fixture-{args.prefix}-accounts.png"))
        if not args.no_check:
            await push_taps(page, state, check)
        if not args.no_check and state.get("spend"):
            await costs_checks(page, check)
            await full("costs")
        if not args.no_check and state.get("releases"):
            await releases_checks(page, check)
            await full("releases")
        if not args.no_check and state.get("pushes"):
            await pushes_checks(page, check)
            await full("pushes")
        check("no page errors", not errors, errors) if not args.no_check else None
        await browser.close()

    async with async_playwright() as p:
        if args.part in (None, "screens"):
            await screens(p)
            state, msgs = shifted()  # push_taps renames a line in it
        if args.part in (None, "stuck"):
            await stuck_viewport(p, app_dir, state, msgs, args.prefix, check)
        if args.part in (None, "installed"):
            await short_pages(p, app_dir, state, msgs, args.prefix, check)
        if args.part in (None, "blur"):
            await blur_checks(p, app_dir, state, msgs, check)
        if args.part in (None, "sites"):
            await sites_retry(p, app_dir, state, msgs, check)
            await sites_checks(p, app_dir, state, msgs, args.prefix, check, args.sites)

    print(f"→ {OUT}/mobile-fixture-{args.prefix}-*.png")
    if failures:
        print(f"{len(failures)} failed")
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(asyncio.run(main()))
