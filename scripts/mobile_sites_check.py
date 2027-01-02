"""The live Sites tab on an emulated iPhone 16 in WebKit, as the test user:
the tab shows with all six names in the bar, it fetches its file, and three
of its numbers equal the same numbers counted here, apart from the app's
code, from the sites file the Mac uploads.

    make mobile-sites-check SITES=<the Mac's sites.json>

The numbers: all sites' visitors and real errors over 28 days, and the
Google clicks of the host with most clicks over 3 calendar months (Search
Console's own totals, ending on its last day). Screenshots go to
.shots/mobile-sites-*.png (not committed).
"""

from __future__ import annotations

import argparse
import asyncio
import json
import sys
import time
from datetime import date
from pathlib import Path

from playwright.async_api import async_playwright

sys.path.insert(0, str(Path(__file__).resolve().parent))
from mobile_app_check import OUT, URL, test_tokens  # noqa: E402


def months_back(end: date, n: int) -> int:
    m = end.month - n
    y = end.year + (m - 1) // 12
    m = (m - 1) % 12 + 1
    day = min(end.day, [31, 29 if y % 4 == 0 else 28, 31, 30, 31, 30, 31, 31, 30, 31, 30, 31][m - 1])
    return (end - date(y, m, day)).days


def expected(raw: dict) -> dict:
    visitors = 0
    hosts: dict[str, set] = {}
    for s in raw["s"]:
        if s["d"] < 28:
            hosts.setdefault(s["n"], set()).update(s["u"] if isinstance(s["u"], list) else [s["u"]])
    visitors = sum(len(v) for v in hosts.values())
    recent = {s["k"] for s in raw["s"] if s["d"] < 28}
    errors = sum(e["n"] for e in raw["e"] if not e.get("x") and e["k"] in recent)
    # Search Console: the host with most clicks is first in the Search section.
    clicks: dict[str, int] = {}
    for r in raw["gp"]:
        clicks[r["h"]] = clicks.get(r["h"], 0) + r["c"]
    host = sorted(clicks, key=lambda h: (-clicks[h], h))[0]
    prop = next(r["p"] for r in raw["gp"] if r["h"] == host)
    lag = min(r["d"] for r in raw["gs"] + raw["gp"] if r["i"] > 0)
    n3 = months_back(date.fromisoformat(raw["end"]), 3)
    n6 = months_back(date.fromisoformat(raw["end"]), 6)
    whole = {r["h"] for r in raw["gp"] if r["p"] == prop} == {host}
    rows = raw["gs"] if whole else [r for r in raw["gp"] if r["h"] == host]
    g = sum(r["c"] for r in rows if (r.get("p") == prop if whole else True) and lag <= r["d"] < lag + n3)
    g6 = sum(r["c"] for r in rows if (r.get("p") == prop if whole else True) and lag <= r["d"] < lag + n6)
    return {"visitors": visitors, "errors": errors, "host": host, "clicks3m": g, "clicks6m": g6}


async def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--sites", required=True, help="the sites.json the Mac uploads")
    args = ap.parse_args()
    want = expected(json.loads(Path(args.sites).read_text()))
    OUT.mkdir(exist_ok=True)
    failures: list[str] = []

    def check(name: str, ok: bool, detail: object = "") -> None:
        print(f"{'ok  ' if ok else 'FAIL'} {name}" + ("" if ok else f"  {detail}"))
        if not ok:
            failures.append(name)

    async with async_playwright() as p:
        browser = await p.webkit.launch()
        device = dict(p.devices["iPhone 16"])
        device["user_agent"] += " podbay-check"
        ctx = await browser.new_context(**device)
        await ctx.add_init_script(f"localStorage.setItem('podbay.auth', {json.dumps(json.dumps(test_tokens()))});")
        page = await ctx.new_page()
        errors: list[str] = []
        page.on("pageerror", lambda e: errors.append(str(e)))
        fetched: list[int] = []
        page.on("response", lambda r: fetched.append(r.status) if r.url.endswith("/api/sites") else None)
        await page.goto(URL + "/#board", wait_until="networkidle")
        await page.wait_for_selector("#tabs .tab")
        names = await page.evaluate("""() => [...document.querySelectorAll('#tabs .tab')].map(t => {
            const r = document.createRange(); r.selectNodeContents(t); const b = r.getBoundingClientRect();
            return [t.innerText.trim(), b.left >= 0 && b.right <= innerWidth && b.bottom <= innerHeight]; })""")
        check("the bar shows all six names on screen", len(names) == 6 and all(n and inside for n, inside in names), names)
        check("the file is not fetched before the tab opens", not fetched, fetched)
        await page.screenshot(path=str(OUT / "mobile-sites-0-board.png"))
        await page.locator("#tabs [data-tab=sites]").click()
        await page.wait_for_selector("main .stiles", timeout=20000)
        check("the tab fetched its file once", fetched == [200], fetched)
        tile = lambda m: page.locator(f"[data-smetric={m}] .big").inner_text()
        check("visitors, 28 days, equal the file", await tile("v") == str(want["visitors"]), (await tile("v"), want["visitors"]))
        check("errors, 28 days, equal the file", await tile("err") == str(want["errors"]), (await tile("err"), want["errors"]))
        h = await page.evaluate("document.documentElement.scrollHeight")
        await page.set_viewport_size({"width": 393, "height": h})
        await page.screenshot(path=str(OUT / "mobile-sites-1-all.png"))
        await page.set_viewport_size({"width": 393, "height": 852})
        await page.locator("[data-ssec=search]").click()
        await page.locator("[data-speriod]").nth(2).click()
        await page.wait_for_timeout(300)
        host = await page.locator(".hchips .btn.on").inner_text()
        shown = await page.locator("[data-sgon=c] .big").inner_text()
        check(f"Google clicks of {host}, 3 months, equal the file", host == want["host"] and shown == str(want["clicks3m"]), (host, shown, want))
        await page.screenshot(path=str(OUT / "mobile-sites-2-search.png"))
        await page.locator("[data-speriod]", has_text="6 months").click()
        await page.wait_for_timeout(300)
        shown = await page.locator("[data-sgon=c] .big").inner_text()
        check(f"Google clicks of {host}, 6 months, equal the file", shown == str(want["clicks6m"]), (shown, want))
        await page.screenshot(path=str(OUT / "mobile-sites-3-search-6m.png"))
        check("no page errors", not errors, errors)
        await browser.close()
    print(f"→ {OUT}/mobile-sites-*.png")
    return 1 if failures else 0


if __name__ == "__main__":
    sys.exit(asyncio.run(main()))
