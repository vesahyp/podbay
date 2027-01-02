// The Sites tab of podbay mobile: every site's visits, Google search, speed
// and errors in one place, from the sites file the Mac uploads
// (GET /api/sites, fetched only when the tab opens). The file holds visits
// and Search Console rows, not totals, so the app counts everything here
// and a tap on any row can filter every number by it, as Plausible and
// Search Console do. Four sections, switched at the top of the tab:
//   Sites     every site, then one site: tiles that pick the chart and the
//             list (Search Console), the previous period dashed behind this
//             one, cards of rows that filter on tap (Plausible)
//   Insights  one finding per card, each a plain rule over every site
//   Search    Search Console's Performance report for any host
//   Health    speed of real visits in three groups (Vercel Speed
//             Insights), real errors, and the reports left out of counts
// Pure: render(ui) returns markup, click(button) changes ui. app.js owns
// the fetch, the redraw and applyWidths. Tested in Node by
// scripts/sites_check.mjs.
(function (root) {
  "use strict";

  // The file's days, counted back from its last one; set by prepare().
  var ND = 180, END = ND - 1;
  var MON = ["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"];
  var COL = { v: "#ffb000", s: "#ffb000", pv: "#ffb000", c: "#6aa8f0", i: "#9085e9", pos: "#d95926", err: "#e0201f" };

  function esc(s) {
    return String(s == null ? "" : s).replace(/[&<>"']/g, function (c) {
      return { "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c];
    });
  }
  function fmt(n) {
    if (n == null || isNaN(n)) return "–";
    return n >= 10000 ? Math.round(n / 1000) + "k" : n >= 1000 ? (n / 1000).toFixed(1).replace(".0", "") + "k" : String(Math.round(n));
  }
  function niceMax(m) {
    if (m <= 4) return 4;
    var e = Math.pow(10, Math.floor(Math.log10(m))), f = m / e;
    return (f <= 2 ? 2 : f <= 5 ? 5 : 10) * e;
  }
  function p75(a) {
    if (!a.length) return null;
    var s = a.slice().sort(function (x, y) { return x - y; }), p = (s.length - 1) * 0.75, lo = Math.floor(p);
    return s[lo] + (s[Math.min(lo + 1, s.length - 1)] - s[lo]) * (p - lo);
  }

  // ---- the data, made ready once per file -------------------------------------

  function prepare(raw) {
    ND = raw.days || 180; END = ND - 1;
    var D = { end: raw.end, generated_at: raw.generated_at, hosts: [], hostIdx: {}, S: [], err: {}, out: {}, last: {} };
    // 3 and 6 months are calendar months back from the last day, as in
    // Search Console (26 Sep to 25 Dec is 91 days).
    var e = new Date(raw.end + "T12:00:00");
    // From the 31st, a shorter month counts back to its last day.
    function months(n) { var m = new Date(e); m.setMonth(m.getMonth() - n); if (m.getDate() !== e.getDate()) m.setDate(0); return Math.round((e - m) / 86400000); }
    D.n3 = months(3);
    D.n6 = months(6);
    var start = new Date(raw.end + "T12:00:00");
    start.setDate(start.getDate() - END);
    D.start = start;
    function host(n) {
      if (!(n in D.hostIdx)) { D.hostIdx[n] = D.hosts.length; D.hosts.push(n); }
      return D.hostIdx[n];
    }
    // Visits in the order of k; place maps an error's k to its visit.
    var place = {};
    (raw.s || []).slice().sort(function (a, b) { return a.k - b.k; }).forEach(function (r) {
      place[r.k] = D.S.length;
      D.S.push({ h: host(r.n), i: END - r.d, u: [].concat(r.u), src: r.r || "Direct", loc: r.l || null, dev: r.v || null, pv: r.p || 0,
        pg: r.g || [], lc: r.lc || [], ip: r.ip || [], cl: r.cl || [], err: 0 });
    });
    D.E = (raw.e || []).map(function (r) { return { s: place[r.k], m: r.m, n: r.n || 0, x: r.x || "" }; }).filter(function (e) { return e.s != null; });
    D.E.forEach(function (e) { if (!e.x) D.S[e.s].err += e.n; });
    (raw.o || []).forEach(function (r) { (D.out[r.n] = D.out[r.n] || []).push({ u: r.u, i: END - r.d, w: r.w || "script" }); });
    // 1: the first day each site and Search Console host was measured, as
    // a day index (negative when before the file's first day).
    D.first = {}; D.gFirstProp = {}; D.gFirstHost = {};
    (raw.first || []).forEach(function (r) { D.first[r.n] = END - r.d; });
    (raw.gfirst || []).forEach(function (r) { D.gFirstProp[r.p] = END - r.d; });
    (raw.ghfirst || []).forEach(function (r) { D.gFirstHost[r.h] = END - r.d; });
    (raw.last || []).forEach(function (r) { D.last[r.n] = r.day; });
    function g(rows, keys) {
      return (rows || []).map(function (r) {
        var o = { i: END - r.d, c: r.c || 0, im: r.i || 0, ps: r.ps || 0, p: r.p };
        keys.forEach(function (k) { o[k] = r[k] == null ? null : r[k]; });
        return o;
      });
    }
    D.gs = g(raw.gs, []);
    D.gp = g(raw.gp, ["h", "k"]);
    D.gc = g(raw.gc, ["k"]);
    D.gd = g(raw.gd, ["k"]);
    D.gq = g(raw.gq, ["h", "q", "k", "co", "dv"]);
    // A host is the whole of its Search Console property when the page rows
    // name no other host in it: then the property's own totals, countries
    // and devices are the host's, exact as in Search Console. A host that
    // shares its property (a subdomain) is counted from its page rows, and
    // its countries and devices from its query rows.
    var propHosts = {}, hostProp = {}, gclicks = {};
    D.gp.forEach(function (r) {
      (propHosts[r.p] = propHosts[r.p] || {})[r.h] = 1;
      hostProp[r.h] = r.p;
      gclicks[r.h] = (gclicks[r.h] || 0) + r.c;
    });
    D.hostProp = hostProp;
    D.whole = {};
    Object.keys(hostProp).forEach(function (h) { D.whole[h] = Object.keys(propHosts[hostProp[h]]).length === 1; });
    // Search Console's data ends a day or more before the visits do; its
    // periods end on its own last day, as in Search Console.
    D.gEnd = D.gs.concat(D.gp).reduce(function (m, r) { return r.im > 0 && r.i > m ? r.i : m; }, -1);
    if (D.gEnd < 0) D.gEnd = END;
    D.gHosts = Object.keys(hostProp).sort(function (a, b) { return (gclicks[b] - gclicks[a]) || a.localeCompare(b); });
    D.siteHosts = D.hosts.slice();
    // 3: which sites record each dimension at all
    D.measures = { loc: {}, dev: {} };
    D.S.forEach(function (x) { if (x.loc) D.measures.loc[x.h] = 1; if (x.dev) D.measures.dev[x.h] = 1; });
    return D;
  }

  // ---- counting ------------------------------------------------------------------

  function range(N, prev, end) {
    var e = end == null ? END : end;
    return prev ? [e - 2 * N + 1, e - N] : [e - N + 1, e];
  }
  function dayLabel(D, i) { var d = new Date(D.start); d.setDate(d.getDate() + i); return MON[d.getMonth()] + " " + d.getDate(); }
  function matches(s, fs) {
    for (var k = 0; k < fs.length; k++) {
      var f = fs[k];
      if (f.dim === "page" ? s.pg.indexOf(f.v) < 0 : f.v === "" ? s[f.dim] != null : s[f.dim] !== f.v) return false;
    }
    return true;
  }
  function pick(D, h, N, prev, fs) {
    var r = range(N, prev), out = [];
    for (var j = 0; j < D.S.length; j++) {
      var s = D.S[j];
      if (s.i < r[0] || s.i > r[1] || (h != null && s.h !== h) || !matches(s, fs)) continue;
      out.push(j);
    }
    return out;
  }
  function stats(D, ix) {
    var u = {}, n = 0, pv = 0, err = 0;
    ix.forEach(function (j) {
      var s = D.S[j];
      s.u.forEach(function (b) { var key = s.h + "|" + b; if (!u[key]) { u[key] = 1; n++; } });
      pv += s.pv; err += s.err;
    });
    return { v: n, s: ix.length, pv: pv, err: err };
  }
  function daily(D, ix, N, prev, m) {
    var r = range(N, prev), out = [], seen = [];
    for (var k = 0; k < N; k++) { out.push(0); seen.push({}); }
    ix.forEach(function (j) {
      var s = D.S[j], k = s.i - r[0];
      if (k < 0 || k >= N) return;
      if (m === "v") s.u.forEach(function (b) { var key = s.h + "|" + b; if (!seen[k][key]) { seen[k][key] = 1; out[k]++; } });
      else out[k] += m === "s" ? 1 : m === "pv" ? s.pv : s.err;
    });
    return out;
  }
  // Rows of one dimension, by visitors. For location and device a visit
  // without one counts under "Not measured" (v ""), so no visitor goes
  // missing from the list.
  function breakdown(D, ix, dim, limit) {
    var m = {}, keys = [];
    ix.forEach(function (j) {
      var s = D.S[j], vals = dim === "page" ? s.pg : [s[dim] == null ? "" : s[dim]];
      vals.forEach(function (v) {
        if (v === "" && dim !== "loc" && dim !== "dev") return;
        if (!m[v]) { m[v] = {}; keys.push(v); }
        s.u.forEach(function (b) { m[v][s.h + "|" + b] = 1; });
      });
    });
    var rows = keys.map(function (v) { return { v: v, n: Object.keys(m[v]).length, label: v === "" ? "Not measured" : null }; })
      .sort(function (a, b) { return (a.v === "") - (b.v === "") || b.n - a.n || String(a.v).localeCompare(String(b.v)); });
    return { rows: rows.slice(0, limit || 8), total: rows.length };
  }
  function vitals(D, ix) {
    var L = [], I = [], C = [];
    ix.forEach(function (j) { var s = D.S[j]; L.push.apply(L, s.lc); I.push.apply(I, s.ip); C.push.apply(C, s.cl); });
    return { lcp: p75(L), inp: p75(I), cls: p75(C), n: L.length };
  }
  // 1: whether the period before was measured for a site (the file holds all
  // of its days, and the site's first day is on or before its first day),
  // and for a Search Console host.
  function measured(D, hn, N) { var f = D.first[hn], from = range(N, true)[0]; return from >= 0 && (f == null || f <= from); }
  function gFirst(D, hn) { return D.whole[hn] ? D.gFirstProp[D.hostProp[hn]] : D.gFirstHost[hn]; }
  function gMeasured(D, hn, N) {
    var f = gFirst(D, hn), from = range(N, true, D.gEnd)[0];
    return from >= 0 && (f == null || f <= from);
  }
  // Over 6 months a site's data can start inside the period. lateStart gives
  // that first day (a day index), or null when the period is full; the chart
  // then draws from it (since) and the page names it. The shorter periods
  // are drawn whole.
  function lateStart(D, N, first, end) { return N === D.n6 && first != null && first > range(N, false, end)[0] ? first : null; }
  function since(D, N, vals, from, end) { return from == null ? vals : vals.slice(Math.min(from - range(N, false, end)[0], N - 1)); }
  function earliest(days) { var a = days.filter(function (d) { return d != null; }); return a.length ? Math.min.apply(null, a) : null; }
  function note(text) { return '<p class="q sq">' + esc(text) + "</p>"; }
  var NOCHG = { t: "", cls: "" };
  function chg(c, p, bad) {
    if (!p) return { t: c ? "new" : "", cls: "" };
    if (p < 5) return { t: "was " + p, cls: c === p ? "" : (bad ? c < p : c > p) ? "up" : "down" };
    var pct = Math.round((c - p) / p * 100), up = pct >= 0;
    return { t: (up ? "↑ " : "↓ ") + Math.abs(pct) + "%", cls: pct === 0 ? "" : (bad ? !up : up) ? "up" : "down" };
  }

  // Search Console for one host. gf: filters {dim: q|k|co|dv, v}. Without a
  // filter the totals are Search Console's own (see prepare); with one they
  // come from the query rows, which leave rare queries out.
  function gsc(D, host, N, prev, gf) {
    var r = range(N, prev, D.gEnd), p = D.hostProp[host], whole = D.whole[host], days = [], c = 0, im = 0, ps = 0;
    for (var k = 0; k < N; k++) days.push({ c: 0, im: 0, ps: 0 });
    function add(row) { var k = row.i - r[0]; if (k < 0 || k >= N) return; days[k].c += row.c; days[k].im += row.im; days[k].ps += row.ps; c += row.c; im += row.im; ps += row.ps; }
    if (gf.length) D.gq.forEach(function (row) { if (row.h === host && qmatch(row, gf)) add(row); });
    else if (whole) D.gs.forEach(function (row) { if (row.p === p) add(row); });
    else D.gp.forEach(function (row) { if (row.h === host) add(row); });
    return { c: c, im: im, pos: im ? ps / im : null, days: days, filtered: gf.length > 0, whole: whole };
  }
  function qmatch(row, gf) {
    for (var k = 0; k < gf.length; k++) if (row[gf[k].dim] !== gf[k].v) return false;
    return true;
  }
  function gRows(D, host, N, dim, gf, sort, limit) {
    var r = range(N, false, D.gEnd), p = D.hostProp[host], m = {}, keys = [];
    function add(k, row) {
      if (k == null) return;
      if (!m[k]) { m[k] = { c: 0, im: 0, ps: 0 }; keys.push(k); }
      m[k].c += row.c; m[k].im += row.im; m[k].ps += row.ps;
    }
    function inR(row) { return row.i >= r[0] && row.i <= r[1]; }
    if (gf.length || dim === "q" || ((dim === "co" || dim === "dv") && !D.whole[host])) {
      D.gq.forEach(function (row) { if (row.h === host && inR(row) && qmatch(row, gf)) add(row[dim], row); });
    } else if (dim === "k") {
      D.gp.forEach(function (row) { if (row.h === host && inR(row)) add(row.k, row); });
    } else {
      (dim === "co" ? D.gc : D.gd).forEach(function (row) { if (row.p === p && inR(row)) add(row.k, row); });
    }
    var by = sort || "i";
    var rows = keys.map(function (k) { return { k: k, c: m[k].c, im: m[k].im, pos: m[k].im ? m[k].ps / m[k].im : null }; })
      .sort(function (a, b) {
        if (by === "pos") return (a.pos == null) - (b.pos == null) || a.pos - b.pos || b.im - a.im;
        if (by === "c") return b.c - a.c || b.im - a.im || String(a.k).localeCompare(String(b.k));
        return b.im - a.im || b.c - a.c || String(a.k).localeCompare(String(b.k));
      });
    return { rows: rows.slice(0, limit || 10), total: rows.length };
  }

  // ---- pieces of markup -----------------------------------------------------------

  var DIMS = { src: "Source", page: "Page", loc: "Location", dev: "Device" };
  var GDIMS = { q: "Query", k: "Page", co: "Country", dv: "Device" };
  function gLabel(dim, v) { return dim === "co" ? String(v || "").toUpperCase() : dim === "dv" ? String(v || "").charAt(0).toUpperCase() + String(v || "").slice(1) : v; }
  function seg(items, on, attr) {
    return '<div class="seg sseg">' + items.map(function (it) {
      return '<button class="btn' + (String(on) === String(it[0]) ? " on" : "") + '" type="button" data-' + attr + '="' + esc(it[0]) + '" aria-pressed="' + (String(on) === String(it[0])) + '">' + esc(it[1]) + "</button>";
    }).join("") + "</div>";
  }
  function chips(fs, kind, dims) {
    if (!fs.length) return "";
    return '<div class="fchips">' + fs.map(function (f, k) {
      var label = kind === "g" ? gLabel(f.dim, f.v) : f.v === "" ? "not measured" : f.v;
      return '<span class="fchip">' + esc(dims[f.dim]) + " is <b>" + esc(label) + '</b><button type="button" data-sun="' + kind + "|" + k + '" aria-label="Remove the filter ' + esc(dims[f.dim]) + '">×</button></span>';
    }).join("") + (fs.length > 1 ? '<button class="btn ghost" type="button" data-sun="' + kind + '|all">Clear all</button>' : "") + "</div>";
  }
  function tabsRow(items, on, attr) {
    return '<div class="stabs">' + items.map(function (it) {
      return '<button class="' + (on === it[0] ? "on" : "") + '" type="button" data-' + attr + '="' + it[0] + '" aria-pressed="' + (on === it[0]) + '">' + esc(it[1]) + "</button>";
    }).join("") + "</div>";
  }
  function lines(D, id, series, ui, label, unit, H, end) {
    // series: [{vals, color, dash, scale: "l"|"r"}]
    var w = 340, h = H || 150, pl = 30, pr = series.some(function (s) { return s.scale === "r"; }) ? 30 : 4, top = 8, pb = 16, iw = w - pl - pr, ih = h - top - pb;
    // Each series has its own scale, as in Search Console; the left axis
    // reads the first left series and the right axis the first right one.
    // invert draws 1 at the top (a position); a null value is a gap.
    var n = series[0].vals.length;
    // A dashed series (the period before) is drawn on its line's scale.
    var shared = series.some(function (s) { return s.dash; }) ? Math.max.apply(null, [].concat.apply([], series.map(function (s) { return s.vals.filter(function (v) { return v != null; }); })).concat([1])) : null;
    series.forEach(function (s) {
      var m = Math.max.apply(null, s.vals.filter(function (v) { return v != null; }).concat([s.invert ? 2 : 1]));
      s.max = s.invert ? Math.max(2, Math.ceil(m)) : niceMax(shared != null ? shared : m);
    });
    function yOf(s, v) { return s.invert ? top + (v - 1) / (s.max - 1) * ih : top + ih - v / s.max * ih; }
    function tick(s, f) { return s.invert ? 1 + (1 - f) * (s.max - 1) : s.max * f; }
    var leftS = series.filter(function (s) { return s.scale !== "r"; })[0], rightS = series.filter(function (s) { return s.scale === "r"; })[0];
    var out = "", x = function (k) { return pl + (n < 2 ? 0 : k * iw / (n - 1)); };
    [0, 0.5, 1].forEach(function (f) {
      var y = top + ih - f * ih;
      out += '<line x1="' + pl + '" x2="' + (w - pr) + '" y1="' + y + '" y2="' + y + '" stroke="#221c18"/>';
      if (leftS) out += '<text x="' + (pl - 4) + '" y="' + (y + 3) + '" text-anchor="end">' + fmt(tick(leftS, f)) + "</text>";
      if (rightS && pr > 4) out += '<text x="' + (w - pr + 4) + '" y="' + (y + 3) + '">' + fmt(tick(rightS, f)) + "</text>";
    });
    series.forEach(function (s) {
      var d = "", pen = false;
      s.vals.forEach(function (v, k) {
        if (v == null) { pen = false; return; }
        d += (pen ? "L" : "M") + x(k).toFixed(1) + " " + yOf(s, v).toFixed(1) + " ";
        pen = true;
      });
      // Half a year of days is thinner, so that single days stay apart.
      out += '<path d="' + d.trim() + '" fill="none" stroke="' + s.color + '" stroke-width="' + (s.dash || n > 120 ? 1.4 : 2) + '"' +(s.dash ? ' stroke-dasharray="4 3" opacity=".6"' : "") + "/>";
    });
    var r0 = range(n, false, end)[0], sel = ui.tip && ui.tip.id === id && ui.tip.k < n ? ui.tip.k : -1;
    if (sel >= 0) out += '<line x1="' + x(sel) + '" x2="' + x(sel) + '" y1="' + top + '" y2="' + (top + ih) + '" stroke="#9a917c" stroke-dasharray="2 2"/>';
    [0, n - 1].forEach(function (k, j) { out += '<text x="' + x(k) + '" y="' + (h - 2) + '" text-anchor="' + (j ? "end" : "start") + '">' + esc(dayLabel(D, r0 + k)) + "</text>"; });
    function val(s, k) { var v = s.vals[k]; return v == null ? "–" : s.invert ? v.toFixed(1) : fmt(v); }
    var read = sel >= 0 ? "<b>" + esc(dayLabel(D, r0 + sel)) + "</b>: " + series.filter(function (s) { return !s.dash; }).map(function (s) { return val(s, sel) + " " + s.name; }).join(" · ") +
      (series.some(function (s) { return s.dash; }) ? " · same day before: " + val(series.filter(function (s) { return s.dash; })[0], sel) : "") : "Tap or drag on the chart to read a day.";
    // data-sc*: where the days are, so a tap or a drag reads the nearest one.
    return '<p class="sread">' + read + '</p><svg class="schart" viewBox="0 0 ' + w + " " + h + '" data-sc="' + id + '" data-scx="' + pl + '" data-scw="' + iw + '" data-scn="' + n + '" data-scv="' + w + '" role="img" aria-label="' + esc(label) + '">' + out + "</svg>";
  }
  function more(shown, total, key) {
    return total > shown ? '<div class="row"><button class="btn ghost wide" type="button" data-smore="' + key + '">Show more (' + (total - shown) + " more)</button></div>" : "";
  }
  function barRows(bd, dim, fs, attr, key) {
    var rows = bd.rows;
    if (!rows.length) return '<p class="none">Nothing recorded for this.</p>';
    var max = Math.max.apply(null, rows.map(function (r) { return r.n; }).concat([1]));
    return rows.map(function (r) {
      var on = fs.some(function (f) { return f.dim === dim && f.v === r.v; });
      return '<button class="brow' + (on ? " on" : "") + (r.v === "" ? " nm" : "") + '" type="button" data-' + attr + '="' + esc(dim) + '" data-sv="' + esc(r.v) + '"><i data-w="' + Math.max(2, Math.round(r.n / max * 100)) + '"></i><span>' + esc(r.label || r.v) + "</span><b>" + fmt(r.n) + "</b></button>";
    }).join("") + more(rows.length, bd.total, key);
  }
  // Search Console's table: tap Clicks, Impr. or Pos. to sort by it, as in
  // Search Console; impressions first, so searches that show often and get
  // few clicks come up.
  function gTable(res, dim, attr, sort) {
    var by = sort || "i";
    function h(k, label) {
      return '<button type="button" class="gsort' + (by === k ? " on" : "") + '" data-sgsort="' + k + '" aria-pressed="' + (by === k) + '">' + label + (by === k ? (k === "pos" ? " ▲" : " ▼") : "") + "</button>";
    }
    var head = '<div class="grow ghead"><span>' + esc({ q: "Search", k: "Page", co: "Country", dv: "Device" }[dim]) + "</span>" + h("c", "Clicks") + h("i", "Impr.") + h("pos", "Pos.") + "</div>";
    if (!res.rows.length) return head + '<p class="none">No rows for this.</p>';
    return head + res.rows.map(function (r) {
      return '<button class="grow" type="button" data-' + attr + '="' + dim + '" data-sv="' + esc(r.k) + '"><span>' + esc(gLabel(dim, r.k)) + '</span><span class="c">' + fmt(r.c) + '</span><span class="i">' + fmt(r.im) + "</span><span>" + (r.pos == null ? "–" : r.pos.toFixed(1)) + "</span></button>";
    }).join("") + more(res.rows.length, res.total, "g");
  }
  function why(e) { return e.x === "ext" ? "From a browser extension, not the site." : e.x === "test" ? "Our own test throw, from a check script." : ""; }

  // ---- the four sections ------------------------------------------------------------

  function sitesList(D, ui) {
    var N = ui.N, fs = ui.filters, hm = ui.homeMetric;
    // A filter on location or device: a site that does not record it at all
    // stays in the list, marked, instead of dropping out.
    var dimF = fs.filter(function (f) { return (f.dim === "loc" || f.dim === "dev") && f.v !== ""; });
    var per = D.siteHosts.map(function (hn) {
      var h = D.hostIdx[hn], cx = pick(D, h, N, false, fs), c = stats(D, cx), p = stats(D, pick(D, h, N, true, fs));
      var g = D.hostProp[hn] && !fs.length ? gsc(D, hn, N, false, []) : null, gp = g ? gsc(D, hn, N, true, []) : null;
      var nm = dimF.filter(function (f) { return !D.measures[f.dim][h]; }).map(function (f) { return f.dim === "loc" ? "location" : "device"; });
      return { hn: hn, h: h, cx: cx, c: c, p: p, g: g, gp: gp, ok: measured(D, hn, N), gok: g ? gMeasured(D, hn, N) : false, nm: nm };
    });
    function total(f, only) { return per.reduce(function (t, r) { return only && !only(r) ? t : t + f(r); }, 0); }
    function okV(r) { return r.ok; }
    function okG(r) { return r.gok; }
    // Each total's change counts only the sites whose period before was
    // measured (finding 1).
    var T = [
      ["v", "Visitors", total(function (r) { return r.c.v; }), total(function (r) { return r.c.v; }, okV), total(function (r) { return r.p.v; }, okV), false],
      ["c", "Google clicks", fs.length ? null : total(function (r) { return r.g ? r.g.c : 0; }), total(function (r) { return r.g ? r.g.c : 0; }, okG), total(function (r) { return r.gp ? r.gp.c : 0; }, okG), false],
      ["i", "Impressions", fs.length ? null : total(function (r) { return r.g ? r.g.im : 0; }), total(function (r) { return r.g ? r.g.im : 0; }, okG), total(function (r) { return r.gp ? r.gp.im : 0; }, okG), false],
      ["err", "Errors", total(function (r) { return r.c.err; }), total(function (r) { return r.c.err; }, okV), total(function (r) { return r.p.err; }, okV), true]];
    var tiles = '<div class="stiles">' + T.map(function (t) {
      var ch = t[2] == null ? { t: "no split", cls: "" } : chg(t[3], t[4], t[5]), on = hm === t[0];
      return '<button class="stile m-' + t[0] + (on ? " on" : "") + '" type="button" data-smetric="' + t[0] + '" aria-pressed="' + on + '"><span class="label">' + t[1] + '</span><span class="big">' + fmt(t[2]) + '</span><span class="d ' + ch.cls + '">' + esc(ch.t) + "</span></button>";
    }).join("") + "</div>";
    var google = hm === "c" || hm === "i", chart;
    if (google && fs.length) chart = '<p class="none">Search Console has no split by our source, page, location or device. Remove the filter to see Google.</p>';
    else {
      var cur = [], prev = [];
      for (var k = 0; k < N; k++) { cur.push(0); prev.push(0); }
      per.forEach(function (r) {
        if (google) {
          if (r.g) r.g.days.forEach(function (d, k) { cur[k] += hm === "c" ? d.c : d.im; });
          if (r.gp && r.gok) r.gp.days.forEach(function (d, k) { prev[k] += hm === "c" ? d.c : d.im; });
        } else {
          daily(D, r.cx, N, false, hm).forEach(function (x, k) { cur[k] += x; });
          if (r.ok) daily(D, pick(D, r.h, N, true, fs), N, true, hm).forEach(function (x, k) { prev[k] += x; });
        }
      });
      var name = { v: "visitors", c: "clicks", i: "impressions", err: "errors" }[hm];
      var end = google ? D.gEnd : null;
      var from = lateStart(D, N, earliest(per.map(function (r) { return !google ? D.first[r.hn] : r.g ? gFirst(D, r.hn) : null; })), end);
      // The dashed line needs at least one site whose days before were measured.
      var before = per.some(function (r) { return google ? r.g && r.gok : r.ok; });
      chart = lines(D, "home", (before ? [{ vals: prev, color: COL[hm], dash: true, name: name }] : []).concat([{ vals: since(D, N, cur, from, end), color: COL[hm], name: name }]), ui, "Daily " + name + ", all sites", name, null, end) +
        (google ? '<p class="q sq">' + esc(gscNote(D, N)) + "</p>" : "") +
        (from == null ? "" : note((google ? "Search Console data" : "Visit data") + " starts on " + dayLabel(D, from) + ", and later for some sites: each row says from which day."));
    }
    var rows = per.map(function (r) {
      var a, b, spark;
      if (google) { a = r.g ? (hm === "c" ? r.g.c : r.g.im) : null; b = r.gp ? (hm === "c" ? r.gp.c : r.gp.im) : 0; spark = r.g ? r.g.days.map(function (d) { return hm === "c" ? d.c : d.im; }) : []; }
      else { a = r.c[hm]; b = r.p[hm]; spark = daily(D, r.cx, N, false, hm); }
      var cmp = google ? r.gok : r.ok;
      if (r.nm.length) { a = null; spark = []; }
      var ch = a == null || !cmp ? NOCHG : chg(a, b, hm === "err"), mx = Math.max.apply(null, spark.concat([0]));
      var note = r.nm.length ? r.nm.join(" and ") + " not measured" : hm === "v" ? fmt(r.c.s) + " visits · " + fmt(r.c.pv) + " pageviews" : google ? (r.g ? fmt(r.g.c) + " clicks · " + fmt(r.g.im) + " impressions" : "no Search Console data") : r.c.err ? "real errors only" : "no errors";
      var from = lateStart(D, N, google ? (r.g ? gFirst(D, r.hn) : null) : D.first[r.hn], google ? D.gEnd : null);
      if (from != null && !r.nm.length) note += " · from " + dayLabel(D, from);
      // A row's small chart has no dates, so a young site's line stays at the
      // right end of the period instead of stretching over all of it.
      spark = since(D, N, spark, from, google ? D.gEnd : null);
      var lead = from == null ? 0 : N - spark.length;
      var sp = mx > 0? '<svg class="spark" viewBox="0 0 70 24" aria-hidden="true"><path d="' + spark.map(function (v, k) { return (k ? "L" : "M") + (1 + (k + lead) * 68 / Math.max(1, spark.length + lead - 1)).toFixed(1) + " " + (22 - v / mx * 20).toFixed(1); }).join(" ") + '" fill="none" stroke="' + COL[hm] + '" stroke-width="1.6"/></svg>' : '<svg class="spark" viewBox="0 0 70 24" aria-hidden="true"></svg>';
      return { a: a == null ? -1 : a, nm: r.nm.length > 0, hn: r.hn, html: '<button class="siterow" type="button" data-ssite="' + esc(r.hn) + '"><span class="n"><b>' + esc(r.hn) + "</b><small>" + esc(note) + "</small></span>" + sp + '<span class="r"><b>' + fmt(a) + '</b><small class="d ' + ch.cls + '">' + esc(ch.t) + "</small></span></button>" };
    }).filter(function (r) { return !fs.length || r.a > 0 || r.nm; }).sort(function (x, y) { return (x.nm - y.nm) || y.a - x.a || x.hn.localeCompare(y.hn); });
    var all = pick(D, null, N, false, fs);
    var bd = breakdown(D, all, ui.homeTab, ui.more.b);
    return tiles + '<article class="card chartcard">' + chart + "</article>" +
      '<article class="card slist"><div class="mini"><span class="label">Site</span><span class="label">' + esc(T.filter(function (t) { return t[0] === hm; })[0][1]) + "</span></div>" + rows.map(function (r) { return r.html; }).join("") + "</article>" +
      '<article class="card">' + tabsRow([["src", "Sources"], ["loc", "Locations"], ["dev", "Devices"]], ui.homeTab, "shtab") +
      '<div class="mini"><span class="label">' + DIMS[ui.homeTab] + ", all sites</span><span class=\"label\">Visitors</span></div>" + barRows(bd, ui.homeTab, fs, "sfilter", "b") + "</article>" +
      '<p class="q sq">Tap a row to filter every number by it. Location is the country, from the CDN edge where a site has no country. Bots and scripted browsers are left out, and so are errors from browser extensions and our own test throws. A change shows only when the days before were measured.</p>';
  }

  function sitePage(D, ui) {
    var hn = ui.site, h = D.hostIdx[hn], N = ui.N, fs = ui.filters, m = ui.metric;
    var cx = pick(D, h, N, false, fs), px = pick(D, h, N, true, fs), c = stats(D, cx), p = stats(D, px);
    var T = [["v", "Visitors", c.v, p.v, false], ["s", "Visits", c.s, p.s, false], ["pv", "Pageviews", c.pv, p.pv, false], ["err", "Errors", c.err, p.err, true]];
    var ok = measured(D, hn, N);
    var tiles = '<div class="stiles two">' + T.map(function (t) {
      var ch = ok ? chg(t[2], t[3], t[4]) : NOCHG, on = m === t[0];
      return '<button class="stile line' + (on ? " on" : "") + (t[0] === "err" ? " m-err" : "") + '" type="button" data-sm="' + t[0] + '" aria-pressed="' + on + '"><span class="label">' + t[1] + '</span><span class="big">' + fmt(t[2]) + ' <small class="d ' + ch.cls + '">' + esc(ch.t) + "</small></span></button>";
    }).join("") + "</div>";
    var name = { v: "visitors", s: "visits", pv: "pageviews", err: "errors" }[m];
    var from = lateStart(D, N, D.first[hn], null);
    var why6 = ok ? "" : N === D.n6 ? (from == null ? "" : hn + "'s visit data starts on " + dayLabel(D, from) + ". ") + "The 6 months before are not all in the data, so no change is shown."
      : hn + " was first measured on " + dayLabel(D, D.first[hn]) + ", so this period has nothing to compare with.";
    var chart = lines(D, "site", (ok ? [{ vals: daily(D, px, N, true, m), color: COL[m], dash: true, name: name }] : []).concat([{ vals: since(D, N, daily(D, cx, N, false, m), from, null), color: COL[m], name: name }]), ui, "Daily " + name, name) +
      (why6 ? '<p class="q">' + esc(why6) + "</p>" : "");
    // Found on Google: Search Console for this host, its rows filter it.
    var google = "";
    if (D.hostProp[hn]) {
      var gf = ui.gFilters, g = gsc(D, hn, N, false, gf), gp = gsc(D, hn, N, true, gf);
      var gok = gMeasured(D, hn, N), cc = gok ? chg(g.c, gp.c) : NOCHG, ci = gok ? chg(g.im, gp.im) : NOCHG;
      var gfrom = lateStart(D, N, gFirst(D, hn), D.gEnd);
      google = '<h2>Found on Google</h2>' + chips(gf, "g", GDIMS) + '<article class="card chartcard"><p class="q">' + esc(gscNote(D, N) + gscFrom(D, gfrom)) + '</p><div class="grid3">' +
        '<div><span class="label">Clicks</span><span class="big c">' + fmt(g.c) + '</span><span class="d ' + cc.cls + '">' + esc(cc.t) + "</span></div>" +
        '<div><span class="label">Impressions</span><span class="big i">' + fmt(g.im) + '</span><span class="d ' + ci.cls + '">' + esc(ci.t) + "</span></div>" +
        '<div><span class="label">Position</span><span class="big">' + (g.pos == null ? "–" : g.pos.toFixed(1)) + "</span></div></div>" +
        lines(D, "sgoogle", [{ vals: since(D, N, g.days.map(function (d) { return d.im; }), gfrom, D.gEnd), color: COL.i, scale: "r", name: "impressions" }, { vals: since(D, N, g.days.map(function (d) { return d.c; }), gfrom, D.gEnd), color: COL.c, name: "clicks" }], ui, "Clicks and impressions per day", "", 130, D.gEnd) +
        tabsRow([["q", "Searches"], ["k", "Pages"], ["co", "Countries"], ["dv", "Devices"]], ui.gTab, "sgtab") +
        gTable(gRows(D, hn, N, ui.gTab, gf, ui.gSort, ui.more.g), ui.gTab, "sgfilter", ui.gSort) +
        '<p class="q sq">' + (gf.length || ui.gTab === "q" || ((ui.gTab === "co" || ui.gTab === "dv") && !D.whole[hn]) ? "From Search Console's query rows, which leave rare searches out, so they can add up to less than the totals." : "Tap a row to filter this card by it, as in Search Console.") + "</p>" +
        '<div class="row"><button class="btn wide" type="button" data-ssearch="' + esc(hn) + '">Open ' + esc(hn) + " in Search</button></div></article>";
    }
    var src = fs.filter(function (f) { return f.dim === "src"; })[0];
    var bd = breakdown(D, cx, ui.siteTab, ui.more.b);
    var body = (ui.siteTab === "dev" && !D.measures.dev[h] ? '<p class="none">This site\'s tracking does not record the device.</p>' : "") +
      '<div class="mini"><span class="label">' + { src: "Source", page: "Page", loc: "Country", dev: "Device" }[ui.siteTab] + '</span><span class="label">Visitors</span></div>' + barRows(bd, ui.siteTab, fs, "sfilter", "b");
    var srcNote = src && /(^|\.)google\./.test(src.v) && D.hostProp[hn] ? '<p class="q sq">Visitors from Google: what they searched for is in Found on Google above.</p>' : "";
    var vt = vitals(D, cx);
    function rate(v, g2, b2) { return v == null ? "" : v <= g2 ? "good" : v <= b2 ? "mid" : "bad"; }
    var V = [["Largest contentful paint", vt.lcp, 2500, 4000, function (v) { return (v / 1000).toFixed(1) + " s"; }, 6000],
      ["Interaction to next paint", vt.inp, 200, 500, function (v) { return Math.round(v) + " ms"; }, 800],
      ["Layout shift", vt.cls, 0.1, 0.25, function (v) { return v.toFixed(2); }, 0.4]];
    var vit = V.map(function (x) {
      var r = rate(x[1], x[2], x[3]);
      return '<div class="vit"><div class="mini"><span>' + x[0] + '</span><b class="' + r + '">' + (x[1] == null ? "no data" : x[4](x[1])) + '</b></div><div class="bar"><b class="' + (r === "bad" ? "hot" : r === "mid" ? "warn" : "") + '" data-w="' + (x[1] == null ? 0 : Math.min(100, Math.round(x[1] / x[5] * 100))) + '"></b></div></div>';
    }).join("");
    var set = {}, em = {}, keys = [];
    cx.forEach(function (j) { set[j] = 1; });
    D.E.forEach(function (e) {
      if (!set[e.s] || e.x) return;
      if (!em[e.m]) { em[e.m] = { n: 0, s: {}, last: 0 }; keys.push(e.m); }
      em[e.m].n += e.n; em[e.m].s[e.s] = 1; em[e.m].last = Math.max(em[e.m].last, D.S[e.s].i);
    });
    var errs = keys.sort(function (a, b) { return em[b].n - em[a].n; }).slice(0, 6).map(function (k) {
      var n = Object.keys(em[k].s).length;
      return '<div class="erow"><span>' + esc(k) + "<small>" + n + (n === 1 ? " visit" : " visits") + " · last " + esc(dayLabel(D, em[k].last)) + "</small></span><b>" + fmt(em[k].n) + "</b></div>";
    }).join("");
    return '<div class="row"><button class="btn ghost" type="button" data-sback="1">‹ All sites</button></div>' +
      "<h2>" + esc(hn) + "</h2>" + tiles + '<article class="card chartcard">' + chart + "</article>" + google +
      "<h2>Visits</h2>" + '<article class="card">' + tabsRow([["src", "Sources"], ["page", "Pages"], ["loc", "Locations"], ["dev", "Devices"]], ui.siteTab, "sstab") + body + srcNote + "</article>" +
      '<article class="card chartcard"><div class="mini"><h3>Speed on real visits</h3><span class="label">75th percentile · ' + vt.n + " measured</span></div>" + vit + "</article>" +
      '<article class="card"><h3 class="sh3">Errors in the browser</h3>' + (errs || '<p class="none">No errors in this period.</p>') + "</article>";
  }

  function insights(D, ui) {
    var N = ui.N, cards = [], r = range(N, false), when = periodLabel(D, N) + " vs the " + N + " days before";
    var gr = range(N, false, D.gEnd), gwhen = dayLabel(D, gr[0]) + " to " + dayLabel(D, gr[1]) + " vs the " + N + " days before";
    D.siteHosts.forEach(function (hn) {
      var h = D.hostIdx[hn], cx = pick(D, h, N, false, []), c = stats(D, cx), p = stats(D, pick(D, h, N, true, []));
      if (measured(D, hn, N) && Math.max(c.v, p.v) >= 10 && p.v > 0 && Math.abs(c.v - p.v) / p.v >= 0.3)
        cards.push({ sc: Math.abs(c.v - p.v), k: c.v > p.v ? "Visitors up" : "Visitors down", cls: c.v > p.v ? "green" : "red", t: "Visitors to " + hn + " went from " + p.v + " to " + c.v + ".", w: when, a: "ssite", v: hn, b: "Open " + hn });
      if (D.hostProp[hn] && gMeasured(D, hn, N)) {
        var g = gsc(D, hn, N, false, []), gp = gsc(D, hn, N, true, []);
        if (Math.max(g.c, gp.c) >= 10 && Math.abs(g.c - gp.c) >= 10)
          cards.push({ sc: Math.abs(g.c - gp.c) * 2, k: g.c > gp.c ? "Google clicks up" : "Google clicks down", cls: g.c > gp.c ? "green" : "red", t: "Clicks from Google search to " + hn + " went from " + gp.c + " to " + g.c + ", on " + fmt(g.im) + " impressions.", w: gwhen, a: "ssearch", v: hn, b: "Open in Search" });
        if (Math.max(g.im, gp.im) >= 500 && gp.im > 0 && Math.abs(g.im - gp.im) / gp.im >= 0.3)
          cards.push({ sc: Math.abs(g.im - gp.im) / 50, k: g.im > gp.im ? "Shown more on Google" : "Shown less on Google", cls: g.im > gp.im ? "green" : "red", t: hn + " was shown " + fmt(g.im) + " times in Google results, against " + fmt(gp.im) + " before.", w: gwhen, a: "ssearch", v: hn, b: "Open in Search" });
      }
      // Left-out browsers, each counted once in the period (finding 4).
      var scripts = {}, ops = {};
      (D.out[hn] || []).forEach(function (o) { if (o.i >= r[0] && o.i <= r[1]) (o.w === "operator" ? ops : scripts)[o.u] = 1; });
      var ns = Object.keys(scripts).length, no = Object.keys(ops).length;
      if (ns >= 10 || (no && ns)) cards.push({ sc: 28, k: "Left-out browsers", cls: "", t: ns + " browsers on " + hn + " behaved like scripts (a known script window, and one quick visit or a burst within a minute)" +
        (no ? ", and " + no + (no === 1 ? " browser opened" : " browsers opened") + " the admin screen (an operator)" : "") + ". They are left out, so " + hn + " counts " + c.v + " visitors.", w: periodLabel(D, N), a: "ssite", v: hn, b: "Open " + hn });
      var vt = vitals(D, cx);
      if (vt.n >= 20 && vt.lcp > 2500) cards.push({ sc: 30, k: "Slow pages", cls: "amber", t: "Real visits to " + hn + " wait " + (vt.lcp / 1000).toFixed(1) + " s for the main content (75th percentile, " + vt.n + " measured). Good is under 2.5 s.", w: periodLabel(D, N), a: "ssec", v: "health", b: "Open Health" });
      if (!c.v && D.last[hn]) cards.push({ sc: 5, k: "Quiet", cls: "", t: hn + " had no visitors in this period. The last one came on " + shortDay(D.last[hn]) + ".", w: periodLabel(D, N), a: "ssite", v: hn, b: "Open " + hn });
    });
    var em = {}, ext = 0, test = 0, real = 0;
    D.E.forEach(function (e) {
      var s = D.S[e.s];
      if (s.i < r[0] || s.i > r[1]) return;
      if (e.x === "ext") ext += e.n; else if (e.x === "test") test += e.n;
      else { real += e.n; (em[e.m] = em[e.m] || {})[D.hosts[s.h]] = 1; }
    });
    Object.keys(em).forEach(function (m) {
      var hs = Object.keys(em[m]);
      if (hs.length >= 2) cards.push({ sc: 20 + hs.length, k: "Same error, " + hs.length + " sites", cls: "red", t: "“" + m + "” came on " + hs.join(", ") + ".", w: periodLabel(D, N), a: "ssec", v: "health", b: "Open Health" });
    });
    if (ext + test >= 10) cards.push({ sc: 25, k: "Error noise left out", cls: "amber", t: (ext + test) + " error reports were not from the sites: " + ext + " from browser extensions and " + test + " from our own test throws. They are left out; " + real + " real errors are counted.", w: periodLabel(D, N), a: "ssec", v: "health", b: "Open Health" });
    cards.sort(function (a, b) { return b.sc - a.sc; });
    var from = lateStart(D, N, earliest(D.siteHosts.map(function (hn) { return D.first[hn]; })), null);
    var gfrom = lateStart(D, N, earliest(D.gHosts.map(function (hn) { return gFirst(D, hn); })), D.gEnd);
    var head = N !== D.n6 ? "" : note((from == null ? "" : "Visit data starts on " + dayLabel(D, from) + ", and later for some sites. ") +
      (gfrom == null ? "" : "Search Console data starts on " + dayLabel(D, gfrom) + ", and later for some sites. ") +
      "The 6 months before are not all in the data, so no card shows a rise or a fall.");
    return head + (cards.length ? cards.map(function (c) {
      return '<article class="card ins"><div class="mini"><span class="chip ' + c.cls + '">' + esc(c.k) + '</span></div><p class="line">' + esc(c.t) + '</p><p class="label">' + esc(c.w) + '</p><div class="row"><button class="btn" type="button" data-' + c.a + '="' + esc(c.v) + '">' + esc(c.b) + "</button></div></article>";
    }).join("") : '<p class="none">Nothing stands out in this period.</p>') +
      '<p class="q sq">Each card is a plain rule over every site: a big rise or fall in visitors, Google clicks or impressions, scripted browsers, the same error on several sites, slow pages, a site gone quiet.</p>';
  }

  function search(D, ui) {
    if (!D.gHosts.length) return '<p class="none">No Search Console data in the file.</p>';
    var host = D.gHosts.indexOf(ui.gHost) >= 0 ? ui.gHost : D.gHosts[0], N = ui.N, gf = ui.gFilters, on = ui.gOn;
    var g = gsc(D, host, N, false, gf), gp = gsc(D, host, N, true, gf), gok = gMeasured(D, host, N);
    var posCh = gok && g.pos != null && gp.pos != null ? Math.abs(g.pos - gp.pos).toFixed(1) + (g.pos <= gp.pos ? " places better" : " places worse") : "";
    var T = [["c", "Total clicks", fmt(g.c), gok ? chg(g.c, gp.c) : NOCHG], ["i", "Total impressions", fmt(g.im), gok ? chg(g.im, gp.im) : NOCHG], ["pos", "Average position", g.pos == null ? "–" : g.pos.toFixed(1), { t: posCh, cls: "" }]];
    var tiles = '<div class="stiles three">' + T.map(function (t) {
      return '<button class="stile g m-' + t[0] + (on[t[0]] ? " on" : "") + '" type="button" data-sgon="' + t[0] + '" aria-pressed="' + !!on[t[0]] + '"><span class="label"><span class="box">' + (on[t[0]] ? "✓" : "") + "</span>" + t[1] + '</span><span class="big">' + t[2] + '</span><span class="d">' + esc(t[3].t) + "</span></button>";
    }).join("") + "</div>";
    var series = [];
    var vals = { c: g.days.map(function (d) { return d.c; }), i: g.days.map(function (d) { return d.im; }), pos: g.days.map(function (d) { return d.im ? d.ps / d.im : null; }) };
    var left = on.c ? "c" : on.pos ? "pos" : null;
    ["i", "c", "pos"].forEach(function (k) {
      if (on[k]) series.push({ vals: vals[k], color: COL[k], scale: k === left ? "l" : "r", invert: k === "pos", name: { c: "clicks", i: "impressions", pos: "position" }[k] });
    });
    var from = lateStart(D, N, gFirst(D, host), D.gEnd);
    series.forEach(function (s) { s.vals = since(D, N, s.vals, from, D.gEnd); });
    var chart = series.length ? lines(D, "gsc", series, ui, "Search Console per day", "", 150, D.gEnd) : '<p class="none">Tick a tile to draw it.</p>';
    var pills = '<div class="hchips">' + D.gHosts.map(function (x) {
      return '<button class="btn' + (x === host ? " on" : "") + '" type="button" data-sghost="' + esc(x) + '" aria-pressed="' + (x === host) + '">' + esc(x) + "</button>";
    }).join("") + "</div>";
    return pills + chips(gf, "g", GDIMS) + note(gscNote(D, N) + gscFrom(D, from)) + tiles + '<article class="card chartcard">' + chart + "</article>" +
      '<article class="card">' + tabsRow([["q", "Queries"], ["k", "Pages"], ["co", "Countries"], ["dv", "Devices"]], ui.gTab, "sgtab") +
      gTable(gRows(D, host, N, ui.gTab, gf, ui.gSort, ui.more.g), ui.gTab, "sgfilter", ui.gSort) +
      '<p class="q sq">' + (g.filtered ? "Filtered numbers come from Search Console's query rows, which leave rare queries out, so they can be lower than the totals." :
        D.whole[host] ? "Tap a row to filter the report by it, as in Search Console. The query rows leave rare queries out." :
          host + " shares its Search Console property, so its totals come from its page rows (an impression per page shown), and its countries and devices from its query rows.") + "</p></article>";
  }

  function health(D, ui) {
    var N = ui.N, r = range(N, false);
    var from = lateStart(D, N, earliest(D.siteHosts.map(function (hn) { return D.first[hn]; })), null);
    var M = D.siteHosts.map(function (hn) { var v = vitals(D, pick(D, D.hostIdx[hn], N, false, [])); v.hn = hn; v.from = lateStart(D, N, D.first[hn], null); return v; })
      .filter(function (x) { return x.n >= 5; }).sort(function (a, b) { return b.lcp - a.lcp; });
    var G = [["Poor", "over 4 s", "bad", function (v) { return v > 4000; }], ["Needs improvement", "2.5 to 4 s", "mid", function (v) { return v > 2500 && v <= 4000; }], ["Good", "under 2.5 s", "good", function (v) { return v <= 2500; }]];
    var groups = G.map(function (gr) {
      var rows = M.filter(function (x) { return gr[3](x.lcp); });
      return '<div class="hgroup"><div class="mini"><b class="' + gr[2] + '">' + gr[0] + '</b><span class="label">' + gr[1] + "</span></div>" +
        (rows.length ? rows.map(function (x) {
          return '<button class="siterow" type="button" data-ssite="' + esc(x.hn) + '"><span class="n"><b>' + esc(x.hn) + "</b><small>" + x.n + " measured" + (x.from == null ? "" : " · from " + esc(dayLabel(D, x.from))) + '</small></span><span class="r"><b>' + (x.lcp / 1000).toFixed(1) + " s</b></span></button>";
        }).join("") : '<p class="none">No site here.</p>') + "</div>";
    }).join("");
    var em = {}, keys = [];
    D.E.forEach(function (e) {
      var s = D.S[e.s];
      if (s.i < r[0] || s.i > r[1]) return;
      if (!em[e.m]) { em[e.m] = { n: 0, hs: {}, last: 0, x: e.x }; keys.push(e.m); }
      em[e.m].n += e.n; em[e.m].hs[D.hosts[s.h]] = 1; em[e.m].last = Math.max(em[e.m].last, s.i);
    });
    function list(real) {
      return keys.filter(function (k) { return real ? !em[k].x : !!em[k].x; }).sort(function (a, b) { return em[b].n - em[a].n; }).slice(0, 10).map(function (k) {
        var e = em[k];
        return '<div class="erow' + (real ? "" : " noise") + '"><span>' + esc(k) + "<small>" + esc((real ? "" : why(e) + " ") + Object.keys(e.hs).join(", ") + " · last " + dayLabel(D, e.last)) + "</small></span><b>" + fmt(e.n) + "</b></div>";
      }).join("");
    }
    return '<article class="card chartcard"><h3>Largest contentful paint</h3><p class="q">75th percentile of real visits. Good is under 2.5 s, poor is over 4 s. Tap a site to open it.</p>' + (from == null ? "" : note("Visit data starts on " + dayLabel(D, from) + ", and later for some sites: each site says from which day.")) + groups + "</article>" +
      '<h2>Errors, all sites</h2><article class="card">' + (list(true) || '<p class="none">No errors in this period.</p>') + "</article>" +
      '<h2>Left out of the counts</h2><article class="card"><p class="q sq">Reports that are not errors of our sites: browser extensions and our own test throws.</p>' + (list(false) || '<p class="none">None in this period.</p>') + "</article>";
  }

  function gscNote(D, N) {
    var r = range(N, false, D.gEnd);
    return "Search Console: " + dayLabel(D, r[0]) + " to " + dayLabel(D, r[1]) + ", its last day so far.";
  }
  function gscFrom(D, from) { return from == null ? "" : " This host's data starts on " + dayLabel(D, from) + "."; }
  // Whether any change is shown at all: the sub line names the days before
  // only then.
  function compares(D, N) {
    return D.siteHosts.some(function (hn) { return measured(D, hn, N); }) || D.gHosts.some(function (hn) { return gMeasured(D, hn, N); });
  }
  function shortDay(iso) { var d = new Date(iso + "T12:00:00"); return MON[d.getMonth()] + " " + d.getDate(); }
  function periodLabel(D, N) { var r = range(N, false); return dayLabel(D, r[0]) + " to " + dayLabel(D, END); }

  // ---- the tab ------------------------------------------------------------------------

  function initialUi() {
    return { sec: "sites", site: null, N: 28, filters: [], gFilters: [], homeMetric: "v", homeTab: "src", metric: "v", siteTab: "src", gTab: "q", gHost: null,
      gOn: { c: true, i: true, pos: false }, gSort: "i", more: { b: 8, g: 10 }, tip: null };
  }
  function render(D, ui) {
    var sec = ui.sec, body;
    if (sec === "insights") body = insights(D, ui);
    else if (sec === "search") body = search(D, ui);
    else if (sec === "health") body = health(D, ui);
    else body = ui.site != null && D.hostIdx[ui.site] != null ? sitePage(D, ui) : sitesList(D, ui);
    var filt = sec === "sites" ? chips(ui.filters, "t", DIMS) : "";
    return "<h1>Sites</h1><p class=\"sub\">" + esc(D.siteHosts.length + " sites · " + periodLabel(D, ui.N) + (compares(D, ui.N) ? ", vs the " + ui.N + " days before" : "") + ". Counted nightly from each site's own tracking and Search Console.") + "</p>" +
      seg([["sites", "Sites"], ["insights", "Insights"], ["search", "Search"], ["health", "Health"]], sec, "ssec") +
      seg([[7, "7 days"], [28, "28 days"], [D.n3, "3 months"], [D.n6, "6 months"]], ui.N, "speriod") + filt + body;
  }

  // A tap in the tab. Returns true when it was ours (app.js then redraws).
  function click(t, ui) {
    var d = t.dataset;
    function setF(list, dim, v) { var out = list.filter(function (f) { return f.dim !== dim; }); out.push({ dim: dim, v: v }); return out; }
    if (!ui.more) ui.more = { b: 8, g: 10 };
    // Lists start short again after any tap but More, sorting and the chart.
    if (!d.smore && !d.sgsort && !d.stip) ui.more = { b: 8, g: 10 };
    if (d.smore) { ui.more[d.smore] += 25; return "keep"; }
    if (d.sgsort) { ui.gSort = d.sgsort; return "keep"; }
    if (d.stip) { var p = d.stip.split("|"); ui.tip = ui.tip && ui.tip.id === p[0] && ui.tip.k === Number(p[1]) ? null : { id: p[0], k: Number(p[1]) }; return "keep"; }
    if (d.ssec) { ui.sec = d.ssec; ui.site = null; ui.tip = null; return "top"; }
    if (d.speriod) { ui.N = Number(d.speriod); ui.tip = null; return "keep"; }
    if (d.smetric) { ui.homeMetric = d.smetric; ui.tip = null; return "keep"; }
    if (d.sm) { ui.metric = d.sm; ui.tip = null; return "keep"; }
    if (d.shtab) { ui.homeTab = d.shtab; return "keep"; }
    if (d.sstab) { ui.siteTab = d.sstab; return "keep"; }
    if (d.sgtab) { ui.gTab = d.sgtab; return "keep"; }
    if (d.ssite) { ui.sec = "sites"; ui.site = d.ssite; ui.metric = "v"; ui.gFilters = []; ui.tip = null; return "top"; }
    if (d.sback) { ui.site = null; ui.gFilters = []; ui.tip = null; return "top"; }
    if (d.sfilter) { ui.filters = setF(ui.filters, d.sfilter, d.sv); ui.tip = null; return "keep"; }
    if (d.sgfilter) { ui.gFilters = setF(ui.gFilters, d.sgfilter, d.sv); ui.tip = null; return "keep"; }
    if (d.ssearch) { ui.sec = "search"; ui.gHost = d.ssearch; ui.site = null; ui.tip = null; return "top"; }
    if (d.sghost) { ui.gHost = d.sghost; ui.gFilters = []; ui.tip = null; return "keep"; }
    if (d.sgon) { ui.gOn[d.sgon] = !ui.gOn[d.sgon]; return "keep"; }
    if (d.sun) {
      var q = d.sun.split("|"), key = q[0] === "g" ? "gFilters" : "filters";
      ui[key] = q[1] === "all" ? [] : ui[key].filter(function (_, k) { return k !== Number(q[1]); });
      ui.tip = null;
      return "keep";
    }
    return false;
  }

  var api = { prepare: prepare, render: render, click: click, initialUi: initialUi,
    _count: { pick: pick, stats: stats, gsc: gsc, gRows: gRows, breakdown: breakdown, vitals: vitals, chg: chg } };
  if (typeof module !== "undefined" && module.exports) module.exports = api;
  else root.PodbaySites = api;
})(typeof window !== "undefined" ? window : this);
