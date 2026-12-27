// The Sites tab's counting (mobile/app/sites.js), in Node, over the made-up
// tests/fixtures/mobile/sites.json: filters, errors left out, and Search
// Console totals per host. Run by tests/test_mobile_sites.py.
import { readFileSync } from "node:fs";
import vm from "node:vm";
import assert from "node:assert/strict";

const source = readFileSync(new URL("../mobile/app/sites.js", import.meta.url), "utf8");
const ctx = {};
vm.runInNewContext(source, ctx);
const P = ctx.PodbaySites, C = P._count;
const raw = JSON.parse(readFileSync(new URL("../tests/fixtures/mobile/sites.json", import.meta.url), "utf8"));
const D = P.prepare(raw);
const END = 179;

// Visitors are distinct browsers of a site; a filter keeps the visits that match.
const host = "atlas.example", h = D.hostIdx[host];
const inWin = (r, n) => r.d < n;
const want = new Set(raw.s.filter((r) => r.n === host && inWin(r, 28)).map((r) => r.u)).size;
assert.equal(C.stats(D, C.pick(D, h, 28, false, [])).v, want, "visitors of a site over 28 days");
const viaGoogle = new Set(raw.s.filter((r) => r.n === host && inWin(r, 28) && r.r === "google.com").map((r) => r.u)).size;
assert.equal(C.stats(D, C.pick(D, h, 28, false, [{ dim: "src", v: "google.com" }])).v, viaGoogle, "a source filter");
const onPage = raw.s.filter((r) => r.n === host && inWin(r, 28) && r.g.includes("/maps")).length;
assert.equal(C.stats(D, C.pick(D, h, 28, false, [{ dim: "page", v: "/maps" }])).s, onPage, "a page filter keeps the visits that viewed it");

// Extension errors and test throws are never counted.
const real = raw.e.filter((e) => !e.x).reduce((t, e) => t + e.n, 0);
const counted = D.S.reduce((t, s) => t + s.err, 0);
assert.equal(counted, real, "only real errors are counted");
assert.ok(raw.e.some((e) => e.x), "the fixture has errors to leave out");

// Search Console: a host that is its whole property gets the property's
// totals; a host that shares one is counted from its own page rows.
const sum = (rows, f) => rows.reduce((t, r) => t + f(r), 0);
const a = C.gsc(D, "atlas.example", 90, false, []);
assert.equal(a.whole, true);
assert.equal(a.c, sum(raw.gs.filter((r) => r.p === "atlas.example" && r.d < 90), (r) => r.c), "whole-property clicks");
assert.equal(a.im, sum(raw.gs.filter((r) => r.p === "atlas.example" && r.d < 90), (r) => r.i), "whole-property impressions");
const shop = C.gsc(D, "shop.harbor.example", 90, false, []);
assert.equal(shop.whole, false);
assert.equal(shop.im, sum(raw.gp.filter((r) => r.h === "shop.harbor.example" && r.d < 90), (r) => r.i), "a shared host from its page rows");
// A query filter counts that query's rows.
const q = "atlas maps";
const fq = C.gsc(D, host, 28, false, [{ dim: "q", v: q }]);
assert.equal(fq.c, sum(raw.gq.filter((r) => r.h === host && r.q === q && r.d < 28), (r) => r.c), "a query filter");
assert.equal(fq.filtered, true);
// 3 months is three calendar months back from the last day.
assert.equal(D.n3, 90, "31 Dec back to 31 Dec - 3 months is 90 days in the fixture's year");
// The previous period is the same length just before.
const prev = C.gsc(D, host, 7, true, []);
assert.equal(prev.c, sum(raw.gs.filter((r) => r.p === host && r.d >= 7 && r.d < 14), (r) => r.c), "previous 7 days");

// Every section draws, for every period, and a tap changes the view.
const ui = P.initialUi();
for (const N of [7, 28, D.n3]) for (const sec of ["sites", "insights", "search", "health"]) {
  ui.N = N; ui.sec = sec;
  const html = P.render(D, ui);
  assert.ok(html.includes("<h1>Sites</h1>") && !html.includes("undefined") && !html.includes("NaN"), `${sec} over ${N} days draws cleanly`);
}
const btn = (data) => ({ dataset: data });
ui.sec = "sites"; ui.N = 28;
assert.equal(P.click(btn({ ssite: "harbor.example" }), ui), "top");
assert.ok(P.render(D, ui).includes("Found on Google"), "a site with Search Console data shows how it is found");
P.click(btn({ sgfilter: "q", sv: "sail boat" }), ui);
assert.ok(P.render(D, ui).includes("Query is <b>sail boat</b>"), "the filter shows as a chip");
P.click(btn({ sun: "g|0" }), ui);
assert.equal(ui.gFilters.length, 0, "the chip's × removes it");
P.click(btn({ ssite: "notes.example" }), ui);
assert.ok(!P.render(D, ui).includes("Found on Google"), "a site without Search Console data has no Google card");
console.log("sites_check: ok");
