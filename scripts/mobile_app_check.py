"""The live podbay mobile app on an emulated iPhone 16 (Playwright), as the
test user: the sign-in screen, then each tab, a run's log, the reply
sheet, the tracker's beacons and its error report. Screenshots of every
step go to .shots/mobile-app-*.png (not committed).

    make mobile-test

The test user's tokens come from the test client's admin sign-in and
are put in the app's storage before it loads, so no mail is sent.
--send also adds a virtual passkey and sends one message; it needs a
passkey window open (the Makefile target opens one) and checks that the
message reaches the table as queued and marked test.
"""

from __future__ import annotations

import argparse
import asyncio
import base64
import json
import os
import sys
import time
from pathlib import Path

import boto3
from boto3.dynamodb.conditions import Key
from playwright.async_api import async_playwright

REPO = Path(__file__).resolve().parent.parent
OUT = REPO / ".shots"
URL = os.environ["MOBILE_URL"]


def test_tokens() -> dict:
    res = boto3.client("cognito-idp").admin_initiate_auth(
        UserPoolId=os.environ["MOBILE_POOL_ID"], ClientId=os.environ["MOBILE_TEST_CLIENT_ID"],
        AuthFlow="ADMIN_USER_PASSWORD_AUTH",
        AuthParameters={"USERNAME": os.environ["MOBILE_TEST_EMAIL"], "PASSWORD": os.environ["MOBILE_TEST_PASSWORD"]},
    )["AuthenticationResult"]
    return {"access": res["AccessToken"], "refresh": res["RefreshToken"], "exp": int(time.time() * 1000) + res["ExpiresIn"] * 1000,
            "email": os.environ["MOBILE_TEST_EMAIL"], "clientId": os.environ["MOBILE_TEST_CLIENT_ID"]}


async def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--send", action="store_true", help="add a virtual passkey and send one test message")
    args = ap.parse_args()
    OUT.mkdir(exist_ok=True)
    failures: list[str] = []

    async def shot(page, name: str, full: bool = False) -> None:
        """Where the screen scrolls, grow the viewport to the page so every
        card shows and the fixed tab bar stays at the bottom."""
        if full:
            height = await page.evaluate("document.documentElement.scrollHeight")
            await page.set_viewport_size({"width": 393, "height": max(659, height)})
        await page.screenshot(path=str(OUT / name))
        if full:
            await page.set_viewport_size({"width": 393, "height": 659})

    def check(name: str, ok: bool, detail: object = "") -> None:
        print(f"{'ok  ' if ok else 'FAIL'} {name}" + ("" if ok else f"  {detail}"))
        if not ok:
            failures.append(name)

    async with async_playwright() as p:
        browser = await p.chromium.launch()
        device = dict(p.devices["iPhone 16"])
        # The token podbay-mobile-traffic reads to keep check runs out of the
        # app's stats (its events.py, _CHECK_TOKEN).
        device["user_agent"] += " podbay-check"
        beacons: list[str] = []
        errors: list[str] = []

        # 1. Signed out: the sign-in form, with the autofill the house rules ask for.
        ctx = await browser.new_context(**device)
        page = await ctx.new_page()
        page.on("pageerror", lambda e: errors.append(str(e)))
        await page.goto(URL, wait_until="networkidle")
        email = page.locator("input#email")
        check("signed out shows the email form", await email.count() == 1)
        check("the email field invites autofill", await email.get_attribute("autocomplete") == "email" and await email.get_attribute("type") == "email")
        await page.screenshot(path=str(OUT / "mobile-app-0-signin.png"))
        await ctx.close()

        # 1b. A login whose access token ran out an hour ago: the app renews
        # it from the refresh token at the real Cognito, with no sign-in
        # (mobile/app/auth.js; scripts/auth_check.mjs has the offline cases).
        ctx = await browser.new_context(**device)
        stale = dict(test_tokens(), access="expired", exp=int(time.time() * 1000) - 3600_000)
        await ctx.add_init_script(f"if (!sessionStorage.getItem('seeded')) {{ sessionStorage.setItem('seeded', '1'); localStorage.setItem('podbay.auth', {json.dumps(json.dumps(stale))}); }}")
        page = await ctx.new_page()
        page.on("pageerror", lambda e: errors.append(str(e)))
        renewals: list[int] = []

        async def on_response(r) -> None:
            if "cognito-idp" in r.url and "REFRESH_TOKEN_AUTH" in (r.request.post_data or ""):
                renewals.append(r.status)
        page.on("response", on_response)
        await page.goto(f"{URL}/#board", wait_until="networkidle")
        await page.wait_for_selector("main h1", timeout=15000)
        renewed = await page.evaluate("(JSON.parse(localStorage.getItem('podbay.auth') || 'null') || {}).access || ''")
        check("auth: an expired access token is renewed, no sign-in", renewals == [200] and await page.locator("input#email").count() == 0
              and renewed not in ("", "expired"), renewals)
        await ctx.close()

        # 2. Signed in as the test user.
        ctx = await browser.new_context(**device)
        auth = test_tokens()
        await ctx.add_init_script(f"localStorage.setItem('podbay.auth', {json.dumps(json.dumps(auth))});")
        page = await ctx.new_page()
        page.on("pageerror", lambda e: errors.append(str(e)))
        page.on("request", lambda r: beacons.append(r.url) if "/t.gif" in r.url else None)
        await page.goto(f"{URL}/#board", wait_until="networkidle")
        await page.wait_for_selector("main h1", timeout=15000)
        check("board: the decisions section", await page.locator("h2.ask").count() == 1)
        # A shipped card (it has the Found a fault button) has a Tested button.
        shipped = page.locator("article.card:has(button[data-prefill='Found a fault: '])")
        n_shipped = await shipped.count()
        n_tested = await shipped.locator("button[data-tested]").count()
        check(f"board: every shipped card has a Tested button ({n_shipped} cards)", n_tested == n_shipped, n_tested)
        served = await page.evaluate("fetch('/app.js').then(r => r.text())")
        check("app.js served with the Tested button", "data-tested" in served)
        fresh = (await page.locator("#fresh").text_content() or "").strip()
        check("header: the snapshot's age", "ago" in fresh, fresh)
        await shot(page, "mobile-app-1-board.png", full=True)

        # tab is an interaction event (a person was here): a script's
        # el.click() still changes the screen but sends no tab beacon; the
        # real click below sends one.
        tabs_before = sum("e=tab" in b for b in beacons)
        await page.evaluate("document.querySelector('button[data-tab=nightly]').click()")
        await page.wait_for_function("location.hash === '#nightly'")
        await page.wait_for_timeout(1500)
        check("tracker: a script's click opens the tab", await page.evaluate("location.hash") == "#nightly")
        check("tracker: a script's click sends no tab event", sum("e=tab" in b for b in beacons) == tabs_before,
              [b for b in beacons if "e=tab" in b][-2:])

        await page.locator("button[data-tab=machine]").click()
        await page.wait_for_selector("text=CPU load")
        await page.wait_for_timeout(1500)
        check("tracker: a person's click sends the tab event", sum("e=tab" in b for b in beacons) > tabs_before,
              [b for b in beacons if "e=tab" in b][-2:])
        charts = await page.locator(".chartcard svg polyline").count()
        check("machine: three 24 hour charts", charts == 3, charts)
        check("machine: the account bars have widths", await page.locator(".bar b[style*=width]").count() > 0)
        await shot(page, "mobile-app-2-machine.png", full=True)
        await page.locator("h2:text-is('Claude accounts') + article").screenshot(path=str(OUT / "mobile-app-2a-accounts.png"))
        # The AWS costs card opens the Costs screen over the real monthly
        # report: one tile per account, the bars, a tapped day's services.
        if await page.locator("button[data-costs]").count():
            await page.locator("button[data-costs]").click()
            await page.wait_for_selector("#costs-chart svg")
            run = (await page.locator("#costs-run").text_content() or "").strip()
            check("costs: the run date shows", "aws-costs run" in run and "ago" in run, run)
            tiles = await page.locator("button[data-cacct]").count()
            check("costs: one tile per account", tiles >= 1, tiles)
            check("costs: bars drawn", await page.locator("#costs-chart svg rect[fill^='#']").count() > 0)
            await shot(page, "mobile-app-2b-costs.png", full=True)
            await page.locator("#costs-chart rect.hit").last.dispatch_event("click")
            await page.wait_for_selector("#costs-chart .rdetail")
            check("costs: a tapped day shows its services", await page.locator("#costs-chart .rdetail .qrow").count() >= 1)
            await page.locator("#costs-chart").scroll_into_view_if_needed()
            await page.screenshot(path=str(OUT / "mobile-app-2c-costs-day.png"))
        else:
            check("costs: the Machine tab has the AWS costs card", False, "no spend part in the snapshot")

        await page.locator("button[data-tab=nightly]").click()
        await page.wait_for_selector(".ng")
        jobs = await page.locator(".ng .j").count()
        cells = await page.locator(".ng .cell").count()
        check("nightly: 7 cells a job", jobs > 0 and cells == jobs * 7, (jobs, cells))
        await shot(page, "mobile-app-3-nightly.png", full=True)
        # The clavesa run timings: the all-pipelines chart plus one per
        # pipeline, stacked by phase, and a tap shows a bar's phases.
        run_charts = await page.locator("article[id^=runs-]").count()
        check("nightly: the run timings charts", run_charts >= 2, run_charts)
        check("nightly: phase bars drawn", await page.locator("#runs-0 svg rect[fill^='#']").count() > 0)
        if run_charts:
            await page.locator("#runs-0 rect.hit").last.dispatch_event("click")
            await page.wait_for_selector("#runs-0 .rdetail")
            rows = await page.locator("#runs-0 .rdetail .prow").count()
            check("nightly: a tapped night shows its phases", rows >= 2, rows)
            await page.locator("#runs-0").scroll_into_view_if_needed()
            await page.screenshot(path=str(OUT / "mobile-app-3b-runs.png"))
            await shot(page, "mobile-app-3c-runs-full.png", full=True)
        ran = page.locator(".ng .cell.ok, .ng .cell.fail").first
        if await ran.count():
            await ran.click()
            await page.wait_for_selector(".sheet")
            check("nightly: a run's sheet opens", await page.locator(".sheet .kv").count() == 1)
            await page.screenshot(path=str(OUT / "mobile-app-4-log.png"))
            await page.locator(".sheet button[data-close]").first.click()

        # Release watch: the Nightly card opens it; every item's title is a
        # link to its source that opens in a new tab.
        if await page.locator("button[data-releases]").count():
            await page.locator("button[data-releases]").click()
            await page.wait_for_selector(".rwitem")
            await page.evaluate("document.querySelectorAll('details.rwmore').forEach(d => d.open = true)")
            items = await page.locator(".rwitem").count()
            links = await page.locator(".rwitem h3 a[target=_blank][href^='http']").count()
            check("releases: every item title links to its source", items > 0 and links == items, (items, links))
            await shot(page, "mobile-app-3e-releases.png", full=True)
            await page.locator("button[data-tab=nightly]").first.click()

        # Pushes: the real push history, newest first, with the per-day chart.
        await page.locator("button[data-tab=pushes]").click()
        await page.wait_for_selector("text=Pushes per day")
        n = await page.locator(".pitem").count()
        check("pushes: the list has the real pushes", n >= 1, n)
        await shot(page, "mobile-app-3d-pushes.png", full=True)

        # Stats: reached from the Machine tab, charts from the nightly rollup
        # and the errors panel.
        await page.locator("button[data-tab=machine]").click()
        await page.locator("button[data-stats]").click()
        await page.wait_for_selector("text=Sessions per day")
        check("stats: three day charts", await page.locator(".chartcard svg").count() == 3, await page.locator(".chartcard svg").count())
        check("stats: the errors panel", await page.locator("text=Errors, last 7 days").count() == 1)
        check("stats: the Machine tab stays marked", await page.locator("button.tab.on[data-tab=machine]").count() == 1)
        await shot(page, "mobile-app-8-stats.png", full=True)

        await page.locator("button[data-tab=board]").click()
        reply = page.locator("button[data-reply]").first
        if not await reply.count():
            await page.locator("button[data-new-session]").click()
        else:
            await reply.click()
        await page.wait_for_selector(".sheet textarea")
        check("reply: the sheet opens with a text box", await page.locator(".sheet textarea").count() == 1)
        await page.screenshot(path=str(OUT / "mobile-app-5-reply.png"))
        await page.locator(".sheet button[data-close]").first.click()

        await page.locator("button[data-tab=thread]").click()
        await page.wait_for_selector(".chathead")
        check("thread: the chat box to Head Jeeves", await page.locator("textarea#chat").count() == 1)
        await shot(page, "mobile-app-6-thread.png", full=True)

        # The tracker: page views went out, and an uncaught error is reported.
        await page.evaluate("setTimeout(function () { throw new Error('podbay mobile test error'); }, 0)")
        for _ in range(30):
            if any("e=error" in b for b in beacons):
                break
            await page.wait_for_timeout(200)
        check("tracker: page views leave the page", any("e=pageview" in b or "e=view" in b or "e=tab" in b for b in beacons), beacons[:3])
        check("tracker: an uncaught error is reported", any("e=error" in b for b in beacons), beacons[-3:])

        # A push link opens its line: the hash route a notification tap uses.
        await page.goto(f"{URL}/#line/machine", wait_until="networkidle")
        await page.wait_for_selector(".sheet textarea")
        check("push link: #line/<id> opens that line's reply sheet", "the Mac" in (await page.locator(".sheet .quote").text_content() or ""))
        check("the service worker is active", await page.evaluate("navigator.serviceWorker.ready.then(function (r) { return !!r.active; })"))

        if args.send:
            client = await ctx.new_cdp_session(page)
            await client.send("WebAuthn.enable")
            await client.send("WebAuthn.addVirtualAuthenticator", {"options": {
                "protocol": "ctap2", "transport": "internal", "hasResidentKey": True,
                "hasUserVerification": True, "isUserVerified": True}})
            # Start clean: a passkey record from an earlier run belongs to a
            # virtual authenticator that is gone.
            table = boto3.resource("dynamodb").Table(os.environ["MOBILE_TABLE"])
            sub = json.loads(base64.urlsafe_b64decode(auth["access"].split(".")[1] + "==")).get("sub")

            def forget_passkeys() -> None:
                for item in table.query(KeyConditionExpression=Key("pk").eq("PASSKEY"))["Items"]:
                    if item.get("sub") == sub:
                        table.delete_item(Key={"pk": "PASSKEY", "sk": item["sk"]})

            forget_passkeys()
            await page.goto(f"{URL}/#line/machine", wait_until="networkidle")
            await page.wait_for_selector(".sheet textarea")
            add = page.locator("button[data-add-passkey]")
            if await add.count():
                await add.click()
                await page.wait_for_selector("button[data-send]", timeout=15000)
            text = f"podbay mobile test {int(time.time())}"
            await page.fill(".sheet textarea", text)
            await page.locator("button[data-send]").click()
            try:
                await page.wait_for_selector(f".me >> text={text}", timeout=15000)
                check("send: the thread shows the message", True)
            except Exception:  # noqa: BLE001 -- report and go on to the table checks
                err = await page.locator("#sheet-err").text_content() if await page.locator("#sheet-err").count() else ""
                check("send: the thread shows the message", False, {"hash": await page.evaluate("location.hash"), "sheet error": err})
            await shot(page, "mobile-app-7-sent.png", full=True)
            items = table.query(KeyConditionExpression=Key("pk").eq("MSG"), ScanIndexForward=False, Limit=20)["Items"]
            sent = next((i for i in items if i.get("text") == text), None)
            check("send: the message is in the table, marked test", bool(sent and sent.get("test") is True), sent)
            check("send: queued with a 2 hour expiry", bool(sent and int(sent["expires"]) - int(sent["created"]) == 7200), sent)
            # The screen marks a test message delivered without typing it.
            row: dict = {}
            for _ in range(45):
                row = table.get_item(Key={"pk": "MSG", "sk": sent["sk"]}).get("Item", {}) if sent else {}
                if row.get("state") == "delivered":
                    break
                await page.wait_for_timeout(1000)
            check("send: the Mac takes it and does not type it", row.get("note") == "test user, not typed", row)

            # The chat: a message to Head Jeeves from the Thread tab's own
            # box. This script is the fake Head Jeeves tab: it takes the
            # test message before the screen does (mobile.TEST_GRACE), gets
            # the event line the screen would type, and answers it the way
            # Head Jeeves does, with podbay reply.
            from podbay import mobile as mobile_mod

            store = mobile_mod.Store(table=table)
            await page.goto(f"{URL}/#thread", wait_until="networkidle")
            await page.wait_for_selector("#chat")
            chat = f"podbay chat test {int(time.time())}"
            await page.fill("#chat", chat)
            await page.locator("button[data-chat-send]").click()
            typed: list[str] = []
            for _ in range(16):
                mobile_mod.poll(store, lambda line: typed.append(line) or True, fake=True)
                if typed:
                    break
                await page.wait_for_timeout(500)
            sent = next((i for i in table.query(KeyConditionExpression=Key("pk").eq("MSG"), ScanIndexForward=False, Limit=20)["Items"]
                         if i.get("text") == chat), None)
            check("chat: the fake Head Jeeves tab gets it as a message to him",
                  bool(sent) and typed == [f"/head-jeeves phone {sent['sk']} head-jeeves: {chat}"], typed)
            answer = f"Got it, chat test {int(time.time())}."
            if sent:
                mobile_mod.reply(store, sent["sk"], answer)
            try:
                await page.wait_for_selector(f".hj >> text={answer}", timeout=35000)
                check("chat: the reply shows in the thread", True)
            except Exception:  # noqa: BLE001
                check("chat: the reply shows in the thread", False, answer)
            await shot(page, "mobile-app-9-chat.png", full=True)
            # The virtual passkey goes with the browser; remove its record.
            forget_passkeys()

        check("no page errors other than the planted one", all("podbay mobile test error" in e for e in errors), errors)
        await browser.close()
    for name in sorted(OUT.glob("mobile-app-*.png")):
        print(f"  {name.relative_to(REPO)}")
    return 1 if failures else 0


if __name__ == "__main__":
    sys.exit(asyncio.run(main()))
