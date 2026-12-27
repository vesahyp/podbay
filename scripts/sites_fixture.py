"""Writes tests/fixtures/mobile/sites.json: a made-up sites file in the shape
the home repo's nightly sites run writes (see mobile/app/sites.js), for
make mobile-fixture and scripts/sites_check.mjs. Invented sites and numbers
only, the same on every run.

    uv run --project . python scripts/sites_fixture.py
"""

from __future__ import annotations

import json
import random
from datetime import date, timedelta
from pathlib import Path

OUT = Path(__file__).resolve().parent.parent / "tests" / "fixtures" / "mobile" / "sites.json"
END = date(2026, 3, 31)

# host, visits a day now and 180 days ago, Search Console property or None
SITES = [
    ("atlas.example", 14, 9, "atlas.example"),
    ("harbor.example", 6, 7, "harbor.example"),
    ("shop.harbor.example", 5, 1, "harbor.example"),
    ("notes.example", 2, 3, None),
    ("quiet.example", 0, 1, None),
    ("new.example", 8, 8, None),  # measured only for its last 40 days
]
FIRST = {"new.example": 39}  # days back of a site's first visit
G_FIRST = {"shop.harbor.example": 100}  # days back of a host's first Search Console day
SOURCES = ["Direct", "google.com", "bing.com", "duckduckgo.com", "news.example"]
LOCS = ["FI", "SE", "DE", "US", "NL"]
DEVICES = ["mobile", "desktop", "tablet"]
PAGES = {"atlas.example": ["/", "/maps", "/maps/north", "/about"], "harbor.example": ["/", "/boats", "/boats/sail", "/contact"],
         "shop.harbor.example": ["/", "/cart", "/item/rope"], "notes.example": ["/", "/notes/1"], "quiet.example": ["/"],
         "new.example": ["/", "/start"]}
QUERIES = {"atlas.example": ["atlas maps", "north map", "free maps", "atlas", "south map", "old maps", "map of lakes", "hill map",
                             "city map", "coast map", "atlas online", "printable map", "map shop", "trail map"], "harbor.example": ["harbor boats", "sail boat", "harbor"],
           "shop.harbor.example": ["boat rope", "harbor shop"]}
COUNTRIES = ["fin", "swe", "deu", "usa"]


def main() -> None:
    rnd = random.Random(7)
    s, e, o, last = [], [], [], []
    gs, gp, gc, gd, gq = [], [], [], [], []
    k = 0
    for host, now, then, prop in SITES:
        uids = 0
        seen_last = None
        for d in range(180):
            rate = then + (now - then) * (179 - d) / 179
            if host == "quiet.example" and d < 60:
                rate = 0
            if d > FIRST.get(host, 999):
                rate = 0
            for _ in range(rnd.randint(0, max(0, round(rate * 0.5)))):
                uids += 1 if rnd.random() < 0.7 or uids == 0 else 0
                pages = rnd.sample(PAGES[host], rnd.randint(1, min(3, len(PAGES[host]))))
                u = [rnd.randint(1, max(1, uids))]
                if k == 3:
                    u.append(u[0] + 1000)  # a visit that changed browser id
                s.append({"k": k, "n": host, "d": d, "u": u, "r": rnd.choice(SOURCES), "l": rnd.choice(LOCS),
                          "v": rnd.choice(DEVICES) if host != "notes.example" else None, "p": len(pages) + rnd.randint(0, 2), "g": pages,
                          "lc": [rnd.randint(600, 5200 if host == "shop.harbor.example" else 2600)], "ip": [rnd.randint(40, 300)], "cl": [round(rnd.random() * 0.05, 3)]})
                if rnd.random() < 0.04:
                    e.append({"k": k, "m": "TypeError: cart.total is not a function" if host != "atlas.example" else "Failed to fetch", "n": 1})
                if rnd.random() < 0.03:
                    e.append({"k": k, "m": "Invalid call to runtime.sendMessage(). Tab not found.", "n": 2, "x": "ext"})
                k += 1
                seen_last = seen_last if seen_last is not None else d
        if seen_last is not None:
            last.append({"n": host, "day": str(END - timedelta(days=seen_last))})
        # Left-out browsers, by browser and day: one script seen on many
        # days, a few seen once, and an operator.
        for d in range(0, 180, 2):
            o.append({"n": host, "u": 1, "d": d, "w": "script"})
        for b in range(2, 14):
            o.append({"n": host, "u": b, "d": b * 3, "w": "script"})
        if host == "harbor.example":
            for d in range(0, 60, 5):
                o.append({"n": host, "u": 99, "d": d, "w": "operator"})
        if prop:
            # Search Console ends a day before the visits, as it does.
            for d in range(1, min(180, G_FIRST.get(host, 180))):
                for page in PAGES[host]:
                    im = rnd.randint(0, round((24 if host == "atlas.example" else 6) * (1 + (179 - d) / 90)))
                    if not im:
                        continue
                    c = sum(rnd.random() < 0.04 for _ in range(im))
                    gp.append({"p": prop, "h": host, "d": d, "k": page, "c": c, "i": im, "ps": round(im * rnd.uniform(3, 30))})
                for q in QUERIES[host]:
                    if rnd.random() < 0.6:
                        continue
                    im = rnd.randint(0, 12)
                    if im:
                        c = sum(rnd.random() < 0.05 for _ in range(im))
                        gq.append({"p": prop, "h": host, "d": d, "q": q, "k": rnd.choice(PAGES[host]), "co": rnd.choice(COUNTRIES),
                                   "dv": rnd.choice(DEVICES), "c": c, "i": im, "ps": round(im * rnd.uniform(2, 25))})
    # The property's own totals, countries and devices, from its page rows.
    for prop in sorted({p for _, _, _, p in SITES if p}):
        for d in range(1, 180):
            rows = [r for r in gp if r["p"] == prop and r["d"] == d]
            c, im, ps = sum(r["c"] for r in rows), sum(r["i"] for r in rows), sum(r["ps"] for r in rows)
            gs.append({"p": prop, "d": d, "c": c, "i": im, "ps": ps})
            split = [0.6, 0.2, 0.15, 0.05]
            for co, f in zip(COUNTRIES, split):
                if round(im * f):
                    gc.append({"p": prop, "d": d, "k": co, "c": round(c * f), "i": round(im * f), "ps": round(ps * f)})
            for dv, f in zip(DEVICES, [0.55, 0.4, 0.05]):
                if round(im * f):
                    gd.append({"p": prop, "d": d, "k": dv, "c": round(c * f), "i": round(im * f), "ps": round(ps * f)})
    first = [{"n": h, "d": FIRST.get(h, 300)} for h, _, _, _ in SITES]
    gfirst = [{"p": p, "d": 300} for p in sorted({p for _, _, _, p in SITES if p})]
    ghfirst = [{"h": h, "d": G_FIRST.get(h, 300)} for h, _, _, p in SITES if p]
    OUT.write_text(json.dumps({"end": str(END), "days": 180, "generated_at": f"{END + timedelta(days=1)}T07:12:00+00:00", "s": s, "e": e, "o": o, "last": last,
                               "first": first, "gfirst": gfirst, "ghfirst": ghfirst,
                               "gs": gs, "gp": gp, "gc": gc, "gd": gd, "gq": gq}, separators=(",", ":")))
    print(f"{OUT}: {len(s)} visits, {len(gq)} query rows, {OUT.stat().st_size // 1024} KB")


if __name__ == "__main__":
    main()
