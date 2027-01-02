// The Sites tab's counting (mobile/app/sites.js), in Node, over the made-up
// tests/fixtures/mobile/sites.json: filters, errors left out, Search Console
// totals per host, periods that compare only measured days, and the lists.
// Run by tests/test_mobile_sites.py.
import { readFileSync } from "node:fs";
import vm from "node:vm";
import assert from "node:assert/strict";

const source = readFileSync(new URL("../mobile/app/sites.js", import.meta.url), "utf8");
const ctx = {};
vm.runInNewContext(source, ctx);
const P = ctx.PodbaySites, C = P._count;
const raw = JSON.parse(readFileSync(new URL("../tests/fixtures/mobile/sites.json", import.meta.url), "utf8"));
const D = P.prepare(raw);
const btn = (data) => ({ dataset: data });
const sum = (rows, f) => rows.reduce((t, r) => t + f(r), 0);
const browsers = (rows) => new Set(rows.flatMap((r) => r.u)).size;
const failures = [];
function check(ok, name) {
  if (!ok) failures.push(name);
}

// Visitors are the distinct browsers of a site; a visit that changed its id
// counts both, as the raw events do.
const host = "atlas.example", h = D.hostIdx[host];
const win = raw.s.filter((r) => r.n === host && r.d < 28);
check(C.stats(D, C.pick(D, h, 28, false, [])).v === browsers(win), "visitors of a site over 28 days");
const two = raw.s.find((r) => r.u.length > 1);
check(two && C.stats(D, C.pick(D, D.hostIdx[two.n], 180, false, [])).v === browsers(raw.s.filter((r) => r.n === two.n)), "9: a visit with two browser ids counts both");
check(C.stats(D, C.pick(D, h, 28, false, [{ dim: "src", v: "google.com" }])).v === browsers(win.filter((r) => r.r === "google.com")), "a source filter");
check(C.stats(D, C.pick(D, h, 28, false, [{ dim: "page", v: "/maps" }])).s === win.filter((r) => r.g.includes("/maps")).length, "a page filter keeps the visits that viewed it");

// Extension errors and test throws are never counted.
check(D.S.reduce((t, s) => t + s.err, 0) === sum(raw.e.filter((e) => !e.x), (e) => e.n), "only real errors are counted");

// Search Console: a whole property gets its own totals; a shared host its
// page rows; periods end on Search Console's last day.
const gEndBack = Math.min(...raw.gs.map((r) => r.d));
const a = C.gsc(D, host, 90, false, []);
check(a.whole && a.c === sum(raw.gs.filter((r) => r.p === host && r.d >= gEndBack && r.d < gEndBack + 90), (r) => r.c), "whole-property clicks");
const shop = C.gsc(D, "shop.harbor.example", 28, false, []);
check(!shop.whole && shop.im === sum(raw.gp.filter((r) => r.h === "shop.harbor.example" && r.d >= gEndBack && r.d < gEndBack + 28), (r) => r.i), "a shared host from its page rows");
const fq = C.gsc(D, host, 28, false, [{ dim: "q", v: "atlas maps" }]);
check(fq.c === sum(raw.gq.filter((r) => r.h === host && r.q === "atlas maps" && r.d >= gEndBack && r.d < gEndBack + 28), (r) => r.c), "a query filter");
check(D.n3 === 90, "3 months back from 31 Mar is 90 days");

function safe(f, name) {
  try { f(); } catch (e) { failures.push(name + ": " + e.message); }
}

// Finding 1: a period is compared only with days that were measured.
safe(() => {
  const ui = P.initialUi();
  ui.N = D.n3;
  const row = P.render(D, ui).match(/data-ssite="new.example">[\s\S]*?<\/button>/)[0];
  check(!/class="d (up|down)?">[^<]+</.test(row.replace(/class="d (up|down)?"><\/small>/, "")) || /class="d[^"]*"><\/small>/.test(row), "1: a site measured for 40 days shows no change over 3 months");
  check(!/class="d [^"]*">[↑↓w]/.test(row) && !/>new</.test(row), "1: no change text on the new site's row");
  ui.sec = "insights";
  check(!P.render(D, ui).includes("Visitors to new.example"), "1: and no card");
  ui.sec = "sites"; ui.site = "shop.harbor.example";
  const g = P.render(D, ui).match(/Found on Google[\s\S]*?<div class="stabs">/)[0];
  check(!/class="d (up|down)">/.test(g) && !/>was /.test(g), "1: Search Console measured for 100 days shows no 3 month change");
}, "1");

// 6 months: drawn from the first day with data, named in words, and never
// compared: the 6 months before are not in the file, however long a site has
// been measured.
safe(() => {
  check(D.n6 === 182, "6 months back from 31 Mar is 182 days");
  const ui = P.initialUi();
  ui.N = D.n6;
  const all = P.render(D, ui);
  check(/data-speriod="182"[^>]*>6 months</.test(all), "6m: the button");
  check(!all.includes("days before.") && !all.includes("stroke-dasharray=\"4 3\"") && !/class="d (up|down)">/.test(all) && !/>(new|was \d+)</.test(all), "6m: no change anywhere on the list");
  check(!/Visit data starts on /.test(all) && /data-ssite="new.example">(?:(?!<\/button>)[\s\S])*· from Feb 20/.test(all), "6m: a young site's row names its first day");
  ui.site = "new.example";
  const page = P.render(D, ui);
  check(page.includes("new.example&#39;s visit data starts on Feb 20."), "6m: a site page names its first day");
  check(/data-scn="40"/.test(page), "6m: the chart draws only the days that exist");
  ui.site = "atlas.example";
  const full = P.render(D, ui);
  check(/data-scn="182"/.test(full)&& !/class="d (up|down)">/.test(full), "6m: a site as old as the data shows no change");
  ui.site = "shop.harbor.example";
  check(/This host&#39;s data starts on /.test(P.render(D, ui)), "6m: Search Console's first day is named");
  // Every site and host measured from 60 days back.
  const back = (rows) => rows.map((r) => ({ ...r, d: 60 }));
  const young = P.prepare({ ...raw, first: back(raw.first), gfirst: back(raw.gfirst), ghfirst: back(raw.ghfirst) });
  ui.site = null;
  for (const sec of ["sites", "insights", "search", "health"]) {
    ui.sec = sec;
    const html = P.render(young, ui);
    check(/starts on /.test(html) && !/class="d (up|down)">/.test(html) && !/NaN|Infinity/.test(html), "6m: " + sec);
    if (sec === "insights") check(!/Visitors (up|down)|Google clicks (up|down)|Shown (more|less)/.test(html), "6m: no rise or fall card");
  }
  ui.sec = "sites";
  ui.homeMetric = "c";
  check(/Search Console data starts on /.test(P.render(young, ui)), "6m: the clicks chart names its first day");
}, "6m");

// No dashed line of zeros when no site's days before were measured.
safe(() => {
  const ui = P.initialUi();
  ui.N = D.n3;
  const young = P.prepare({ ...raw, first: raw.first.map((r) => ({ n: r.n, d: 30 })) });
  check(!P.render(young, ui).includes("stroke-dasharray=\"4 3\""), "no dashed line without a measured period before");
}, "dashed");

// Finding 3: a site that does not record the device stays, marked.
safe(() => {
  const ui = P.initialUi();
  ui.homeTab = "dev";
  check(P.render(D, ui).includes("Not measured"), "3: devices list the visitors whose site does not record the device");
  P.click(btn({ sfilter: "dev", sv: "mobile" }), ui);
  check(/data-ssite="notes.example"[\s\S]*?device not measured/.test(P.render(D, ui)), "3: a filter keeps a site that does not measure it, marked");
}, "3");

// Finding 4: scripted browsers are counted once each, apart from operators.
safe(() => {
  const ui = P.initialUi();
  ui.sec = "insights"; ui.N = D.n3;
  const html = P.render(D, ui);
  const n = new Set(raw.o.filter((o) => o.n === "harbor.example" && o.w === "script" && o.d < D.n3).map((o) => o.u)).size;
  check(html.includes(n + " browsers on harbor.example behaved like scripts"), "4: scripted browsers counted once each (" + n + ")");
  check(/operator/.test(html), "4: the operator's browser is named as such");
}, "4");

// Finding 6: Google cards carry Search Console's dates.
safe(() => {
  const ui = P.initialUi();
  ui.sec = "insights"; ui.N = D.n3;
  const html = P.render(D, ui);
  const cards = [...html.matchAll(/<span class="chip[^"]*">(Google clicks[^<]*|Shown [^<]*)<\/span>[\s\S]*?<p class="label">([^<]*)<\/p>/g)];
  check(cards.length > 0, "6: the fixture makes a Google card");
  check(cards.every((m) => m[2].includes("Mar 30")), "6: a Google card ends on Search Console's last day");
}, "6");

// Finding 5: best position on top, and no false zeros.
safe(() => {
  const ui = P.initialUi();
  ui.sec = "search"; ui.gHost = "shop.harbor.example"; ui.gOn = { c: false, i: false, pos: true };
  const path = P.render(D, ui).match(/<path d="([^"]+)" fill="none" stroke="#d95926"/)[1];
  const days = C.gsc(D, "shop.harbor.example", 28, false, []).days;
  const ys = {};
  let k = -1;
  path.split(/(?=[ML])/).forEach((seg) => { const m = seg.match(/[ML]([\d.]+) ([\d.]+)/); if (m) ys[++k] = Number(m[2]); });
  const shown = days.map((d, i) => d.im ? i : -1).filter((i) => i >= 0);
  const posOf = (i) => days[i].ps / days[i].im;
  const best = shown.reduce((x, i) => posOf(i) < posOf(x) ? i : x, shown[0]);
  const worst = shown.reduce((x, i) => posOf(i) > posOf(x) ? i : x, shown[0]);
  const yAt = (i) => Number(path.match(new RegExp("[ML]" + "([\\d.]+) ([\\d.]+)", "g"))[shown.indexOf(i)].split(" ")[1]);
  check(yAt(best) < yAt(worst), "5: a better position is drawn higher");
  check(days.some((d) => !d.im) ? (path.match(/M/g) || []).length > 1 : true, "5: a day without impressions breaks the line");
}, "5");

// With all three tiles on, impressions keep their own scale, the right way up.
safe(() => {
  const ui = P.initialUi();
  ui.sec = "search"; ui.gHost = "atlas.example"; ui.gOn = { c: true, i: true, pos: true };
  const path = P.render(D, ui).match(/<path d="([^"]+)" fill="none" stroke="#9085e9"/)[1];
  const ys = [...path.matchAll(/[ML]([\d.]+) ([\d.]+)/g)].map((m) => Number(m[2]));
  const ims = C.gsc(D, "atlas.example", 28, false, []).days.map((d) => d.im);
  const top = ims.indexOf(Math.max(...ims)), low = ims.indexOf(Math.min(...ims));
  check(ys[top] < ys[low], "5: impressions are not drawn upside down beside the position");
}, "5b");

// Sorting and More: rows start by impressions; headers sort; More shows more.
safe(() => {
  const ui = P.initialUi();
  ui.sec = "search"; ui.gHost = "atlas.example";
  const num = (s) => Number(s.replace("k", "e3"));
  const col = (html, cls) => [...html.matchAll(new RegExp('<span class="' + cls + '">([\\d.k]+)</span>', "g"))].map((m) => num(m[1]));
  const impr = col(P.render(D, ui), "i");
  check(impr.length >= 2 && impr.every((v, i) => !i || impr[i - 1] >= v), "a: rows start sorted by impressions");
  P.click(btn({ sgsort: "c" }), ui);
  const clicks = col(P.render(D, ui), "c");
  check(clicks.length >= 2 && clicks.every((v, i) => !i || clicks[i - 1] >= v), "a: Clicks sorts by clicks");
  ui.gTab = "q";
  const before = (P.render(D, ui).match(/<button class="grow"/g) || []).length;
  P.click(btn({ smore: "g" }), ui);
  const after = (P.render(D, ui).match(/<button class="grow"/g) || []).length;
  check(after > before, `a: More shows more rows (${before} then ${after})`);
}, "a");

// Every section draws, for every period, and the basic taps work.
for (const N of [7, 28, D.n3]) for (const sec of ["sites", "insights", "search", "health"]) {
  const u = P.initialUi(); u.N = N; u.sec = sec;
  const out = P.render(D, u);
  check(out.includes("<h1>Sites</h1>") && !out.includes("undefined") && !out.includes("NaN"), `${sec} over ${N} days draws cleanly`);
}
const u2 = P.initialUi();
P.click(btn({ ssite: "harbor.example" }), u2);
check(P.render(D, u2).includes("Found on Google"), "a site with Search Console data shows how it is found");
P.click(btn({ sgfilter: "q", sv: "sail boat" }), u2);
check(P.render(D, u2).includes("Query is <b>sail boat</b>"), "the filter shows as a chip");
P.click(btn({ sun: "g|0" }), u2);
check(u2.gFilters.length === 0, "the chip's × removes it");
P.click(btn({ ssite: "notes.example" }), u2);
check(!P.render(D, u2).includes("Found on Google"), "a site without Search Console data has no Google card");

if (failures.length) {
  console.log("sites_check: " + failures.length + " failed\n  " + failures.join("\n  "));
  process.exit(1);
}
console.log("sites_check: ok");
