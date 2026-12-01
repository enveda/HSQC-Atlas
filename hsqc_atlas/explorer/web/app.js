(function () {
"use strict";

/* ---------- helpers ---------- */
const $ = (s, el = document) => el.querySelector(s);
const esc = s => String(s ?? "").replace(/[&<>"']/g, c => ({"&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;"}[c]));
const fmt = (x, d = 2) => (x === null || x === undefined || x === "" || isNaN(+x)) ? "" : (+x).toFixed(d);
const app = document.getElementById("app");
let toastTimer;
function toast(msg) {
  const t = $("#toast"); t.textContent = msg; t.style.display = "block";
  clearTimeout(toastTimer); toastTimer = setTimeout(() => { t.style.display = "none"; }, 1800);
}
function copyText(text, what) {
  const done = () => toast("Copied " + what);
  const fallback = () => {
    const ta = document.createElement("textarea"); ta.value = text; document.body.appendChild(ta); ta.select();
    try { document.execCommand("copy"); done(); } catch (e) { toast("Copy failed"); } ta.remove();
  };
  if (navigator.clipboard && window.isSecureContext) navigator.clipboard.writeText(text).then(done, fallback); else fallback();
}
function download(name, text) {
  const a = document.createElement("a");
  a.href = URL.createObjectURL(new Blob([text], {type: "text/csv;charset=utf-8"})); a.download = name;
  document.body.appendChild(a); a.click(); a.remove(); setTimeout(() => URL.revokeObjectURL(a.href), 1000);
}
const csvCell = v => { v = String(v ?? ""); return /[",\n]/.test(v) ? '"' + v.replace(/"/g, '""') + '"' : v; };
const csv = rows => rows.map(r => r.map(csvCell).join(",")).join("\n") + "\n";

/* ---------- data ---------- */
async function loadData() {
  if (typeof DecompressionStream === "undefined")
    throw new Error("This browser cannot unpack the data (no DecompressionStream). Use a current Chrome, Edge, Firefox or Safari.");
  const el = document.getElementById("atlas-data");
  const bin = atob(el.textContent.trim()); el.remove();
  const u8 = new Uint8Array(bin.length);
  for (let i = 0; i < bin.length; i++) u8[i] = bin.charCodeAt(i);
  const stream = new Blob([u8]).stream().pipeThrough(new DecompressionStream("gzip"));
  return JSON.parse(await new Response(stream).text());
}

const NS = "not stated";
let D, META, R, N, MOL, FAC, byIK14 = null;

function decode(data) {
  D = data; META = D.meta;
  const cat = c => (c && c.v) ? c.i.map(k => c.v[k]) : c;
  const P = D.papers, papers = [];
  const pc = {journal: cat(P.journal), year: cat(P.year), publisher: cat(P.publisher)};
  for (let i = 0; i < P.id.length; i++)
    papers.push({id: P.id[i], doi: P.doi[i], title: P.title[i], journal: pc.journal[i], year: pc.year[i],
                 publisher: pc.publisher[i]});
  const M = D.mols; MOL = M.smiles.map((s, i) => ({smiles: s, formula: M.formula[i], mw: M.mw[i], exact: M.exact[i], dep: M.dep[i]}));
  const rc = D.rec, col = {};
  for (const k of Object.keys(rc)) col[k] = cat(rc[k]);
  N = col.key.length; R = new Array(N);
  const blank = {id: "", doi: "", title: "", journal: "", year: "", publisher: ""};
  for (let i = 0; i < N; i++) {
    const p = col.paper[i] >= 0 ? papers[col.paper[i]] : blank, m = col.mol[i] >= 0 ? MOL[col.mol[i]] : null;
    R[i] = {id: i, route: col.route[i], key: col.key[i], name: col.name[i], mol: m, ik: col.ik[i], cid: col.cid[i],
            formulaPrinted: col.formula_printed[i], p, organism: col.organism[i], oclass: col.oclass[i], order: col.order[i],
            family: col.family[i], genus: col.genus[i], species: col.species[i], part: col.plant_part[i], pathway: col.pathway[i],
            superclass: col.superclass[i], npclass: col.npclass[i], solvent: col.solvent[i], f1h: col.field_1H[i], f13c: col.field_13C[i],
            reference: col.reference[i], vendor: col.vendor[i], confidence: col.confidence[i], evidence: col.evidence[i],
            hsqcEvidence: col.hsqc_evidence[i], sconf: col.sconf[i], hsqcType: col.hsqc_type[i], sstatus: col.sstatus[i],
            npairs: col.n_pairs[i], pairs: col.pairs[i]};
  }
}

/* ---------- structure drawing (RDKit coordinates -> SVG) ---------- */
const f1 = x => Math.round(x * 10) / 10;
function elColor(label) {
  const e = /^[A-Z][a-z]?/.exec(label); const s = e ? e[0] : "";
  return {O: "var(--el-O)", N: "var(--el-N)", S: "var(--el-S)", P: "var(--el-P)", F: "var(--el-X)", Cl: "var(--el-X)",
          Br: "var(--el-X)", I: "var(--el-X)"}[s] || "var(--fg)";
}
function structSvg(dep) {
  const [w, h, xy, lab, bd] = dep, L = lab.split("|"), pad = 24;
  const X = i => xy[2 * i], Y = i => xy[2 * i + 1], cut = i => L[i] ? 11 : 0;
  const ln = (a, b, c, d, extra = "") => `<line x1="${f1(a)}" y1="${f1(b)}" x2="${f1(c)}" y2="${f1(d)}"${extra}/>`;
  let g = "";
  for (let k = 0; k < bd.length; k += 3) {
    const i = bd[k], j = bd[k + 1], t = bd[k + 2];
    const x1 = X(i), y1 = Y(i), x2 = X(j), y2 = Y(j), dx = x2 - x1, dy = y2 - y1, len = Math.hypot(dx, dy) || 1;
    const ux = dx / len, uy = dy / len, nx = -uy, ny = ux, a = cut(i), b = cut(j);
    const sx = x1 + ux * a, sy = y1 + uy * a, ex = x2 - ux * b, ey = y2 - uy * b;
    if (t === 1) g += ln(sx, sy, ex, ey);
    else if (t === 2 || t === 3) {
      const o = (t === 2 ? 1 : -1) * 8, ta = Math.max(a, 0.16 * len), tb = Math.max(b, 0.16 * len);
      g += ln(sx, sy, ex, ey) + ln(x1 + ux * ta + nx * o, y1 + uy * ta + ny * o, x2 - ux * tb + nx * o, y2 - uy * tb + ny * o);
    } else if (t === 4) g += ln(sx + nx * 4, sy + ny * 4, ex + nx * 4, ey + ny * 4) + ln(sx - nx * 4, sy - ny * 4, ex - nx * 4, ey - ny * 4);
    else if (t === 5) g += ln(sx, sy, ex, ey) + ln(sx + nx * 7, sy + ny * 7, ex + nx * 7, ey + ny * 7) + ln(sx - nx * 7, sy - ny * 7, ex - nx * 7, ey - ny * 7);
    else if (t === 6) g += `<polygon class="st-wedge" points="${f1(sx)},${f1(sy)} ${f1(ex + nx * 5)},${f1(ey + ny * 5)} ${f1(ex - nx * 5)},${f1(ey - ny * 5)}"/>`;
    else if (t === 7) for (let s = 1; s <= 6; s++) {
      const f = s / 6.5, px = sx + (ex - sx) * f, py = sy + (ey - sy) * f, hw = 0.8 + 4.2 * f;
      g += ln(px + nx * hw, py + ny * hw, px - nx * hw, py - ny * hw);
    }
  }
  let txt = "";
  for (let i = 0; i < L.length; i++) if (L[i])
    txt += `<text class="st-label" x="${X(i)}" y="${Y(i)}" font-size="19" style="fill:${elColor(L[i])}">${esc(L[i])}</text>`;
  const vw = Math.max(w + 2 * pad, 200), vh = Math.max(h + 2 * pad, 140);
  const vx = -pad - (vw - (w + 2 * pad)) / 2, vy = -pad - (vh - (h + 2 * pad)) / 2;
  return `<svg xmlns="http://www.w3.org/2000/svg" viewBox="${f1(vx)} ${f1(vy)} ${f1(vw)} ${f1(vh)}" role="img" aria-label="structure">` +
         `<g class="st-bond" stroke-width="3.2">${g}</g>${txt}</svg>`;
}
const structOrNone = r => r.mol && r.mol.dep ? structSvg(r.mol.dep)
  : `<div class="nostruct">${r.mol ? "structure too large to draw" : esc(r.sstatus || "no structure")}</div>`;

/* ---------- facets, ranges, search ---------- */
const split = s => s ? s.split(";").map(x => x.trim()).filter(Boolean) : [];
const FACETS = [
  {key: "route", label: "Extraction route", get: r => r.route},
  {key: "confidence", label: "Extraction confidence", get: r => r.confidence},
  {key: "evidence", label: "Evidence tier", get: r => r.evidence},
  {key: "hsqcType", label: "HSQC type (Image route)", get: r => r.hsqcType},
  {key: "sstatus", label: "Structure", get: r => r.sstatus},
  {key: "sconf", label: "Structure confidence", get: r => r.sconf},
  {key: "pathway", label: "NPClassifier pathway", get: r => r.pathway, multi: true, blank: "not classified"},
  {key: "superclass", label: "NPClassifier superclass", get: r => r.superclass, multi: true, blank: "not classified"},
  {key: "npclass", label: "NPClassifier class", get: r => r.npclass, multi: true, blank: "not classified"},
  {key: "order", label: "Plant order", get: r => r.order, multi: true},
  {key: "family", label: "Plant family", get: r => r.family, multi: true},
  {key: "genus", label: "Genus", get: r => r.genus, multi: true},
  {key: "solvent", label: "NMR solvent", get: r => r.solvent},
  {key: "vendor", label: "Spectrometer vendor", get: r => r.vendor},
  {key: "journal", label: "Journal", get: r => r.p.journal},
  {key: "year", label: "Year", get: r => r.p.year, order: "year"},
  {key: "publisher", label: "Publisher", get: r => r.p.publisher},
];
const RANGES = [
  {key: "mw", label: "Molecular weight (g/mol)", get: r => r.mol ? r.mol.mw : null},
  {key: "npairs", label: "HSQC peaks", get: r => r.npairs},
  {key: "f1h", label: "1H field (MHz)", get: r => r.f1h},
];
const BIT_RANGE = FACETS.length, BIT_SEARCH = FACETS.length + RANGES.length;

function buildFacets() {
  FAC = FACETS.map(f => {
    const map = new Map(), vals = [], off = new Int32Array(N + 1), flat = [];
    for (let i = 0; i < N; i++) {
      let v = f.get(R[i]);
      v = f.multi ? split(v) : [(v === "" || v == null) ? null : String(v)];
      if (!v.length || v[0] === null) v = [f.blank || NS];
      for (const s of v) { let id = map.get(s); if (id === undefined) { id = vals.length; map.set(s, id); vals.push(s); } flat.push(id); }
      off[i + 1] = flat.length;
    }
    return Object.assign({}, f, {vals, off, flat: Int32Array.from(flat)});
  });
}

const state = {q: "", sort: "name", sel: [], rng: {}, openF: {}, showAll: {}, limit: 60, scroll: 0, peaks: null,
               fail: null, cnt: null, result: [], rendered: 0};
let hay = null;
function haystack() {
  if (!hay) hay = R.map(r => [r.name, r.key, r.ik, r.mol ? r.mol.formula : "", r.formulaPrinted, r.organism, r.family, r.genus,
    r.species, r.pathway, r.superclass, r.npclass, r.p.doi, r.p.title, r.p.journal, r.p.id].join("\u0001").toLowerCase());
  return hay;
}
const reIK = /^[A-Z]{14}(-[A-Z]{8}[SN][A-Z]-[A-Z])?$/i;
const reDOI = /^10\.\d{4,9}\//;
const reSMILES = /^[A-Za-z0-9@+\-\[\]()\\\/%=#$.:]+$/;
function searchKind(q) {
  q = q.trim(); if (!q) return "";
  if (reIK.test(q)) return "InChIKey (prefix match on the connectivity block)";
  if (reDOI.test(q)) return "DOI (exact)";
  if (reSMILES.test(q) && /[=\[\]()@#]/.test(q) && !/\s/.test(q)) return "SMILES (exact match on RDKit canonical SMILES, then text); substructure search is not in this file";
  return "text over name, formula, organism, class, journal, author, title";
}
function makeMatcher(q) {
  q = q.trim(); if (!q) return null;
  const lq = q.toLowerCase().replace(/[–—]/g, "-");
  if (reIK.test(q)) return (r) => r.ik.toUpperCase().startsWith(q.toUpperCase());
  if (reDOI.test(q)) return (r) => r.p.doi.toLowerCase() === lq;
  if (reSMILES.test(q) && /[=\[\]()@#]/.test(q) && !/\s/.test(q)) {
    const h = haystack();
    return (r) => (r.mol && r.mol.smiles === q) || h[r.id].includes(lq);
  }
  const terms = lq.split(/\s+/), h = haystack();
  return (r) => terms.every(t => h[r.id].includes(t));
}

function compute() {
  const fail = new Uint32Array(N), match = makeMatcher(state.q);
  FAC.forEach((f, fi) => {
    const sel = state.sel[fi]; if (!sel.size) return;
    const bit = 1 << fi;
    for (let i = 0; i < N; i++) {
      let ok = false;
      for (let k = f.off[i]; k < f.off[i + 1]; k++) if (sel.has(f.flat[k])) { ok = true; break; }
      if (!ok) fail[i] |= bit;
    }
  });
  RANGES.forEach((g, gi) => {
    const [lo, hi] = state.rng[g.key] || [null, null];
    if ((lo === null || lo === "") && (hi === null || hi === "")) return;
    const bit = 1 << (BIT_RANGE + gi);
    for (let i = 0; i < N; i++) {
      const v = g.get(R[i]);
      if (v === null || v === undefined || (lo !== null && lo !== "" && v < +lo) || (hi !== null && hi !== "" && v > +hi)) fail[i] |= bit;
    }
  });
  if (match) for (let i = 0; i < N; i++) if (!match(R[i])) fail[i] |= 1 << BIT_SEARCH;
  state.fail = fail;
  state.cnt = FAC.map((f, fi) => {
    const c = new Int32Array(f.vals.length), bit = 1 << fi;
    for (let i = 0; i < N; i++) {
      const x = fail[i]; if (x !== 0 && x !== bit) continue;
      for (let k = f.off[i]; k < f.off[i + 1]; k++) c[f.flat[k]]++;
    }
    return c;
  });
  const res = []; for (let i = 0; i < N; i++) if (fail[i] === 0) res.push(i);
  const cmp = {
    name: (a, b) => (R[a].name || "~").localeCompare(R[b].name || "~", undefined, {sensitivity: "base"}),
    mw: (a, b) => (R[a].mol ? R[a].mol.mw : 1e9) - (R[b].mol ? R[b].mol.mw : 1e9),
    mwd: (a, b) => (R[b].mol ? R[b].mol.mw : -1) - (R[a].mol ? R[a].mol.mw : -1),
    pairs: (a, b) => R[b].npairs - R[a].npairs,
    newest: (a, b) => (+R[b].p.year || 0) - (+R[a].p.year || 0),
    oldest: (a, b) => (+R[a].p.year || 1e9) - (+R[b].p.year || 1e9),
    dist: (a, b) => { const x = state.peaks.dist[a], y = state.peaks.dist[b]; return x === y ? 0 : x < y ? -1 : 1; },
  }[state.sort === "dist" && !state.peaks ? "name" : state.sort];
  res.sort(cmp);
  state.result = res;
}

/* ---------- HSQC peak-list search: NMR-Networking modified Hungarian distance, default options, 'zero' matching ---------- */
const SIG_H = 0.01, SIG_C = 0.2, TH = Math.hypot(0.5 / SIG_H, 2.5 / SIG_C);
let hbuf = null;
function hungarian(cost, n) {            // minimal total cost of an n x n assignment (e-maxx, O(n^3))
  if (!hbuf || hbuf.n < n) hbuf = {n: n + 8, u: new Float64Array(n + 9), v: new Float64Array(n + 9), p: new Int32Array(n + 9),
    way: new Int32Array(n + 9), minv: new Float64Array(n + 9), used: new Uint8Array(n + 9)};
  const {u, v, p, way, minv, used} = hbuf, INF = 1e18;
  u.fill(0); v.fill(0); p.fill(0); way.fill(0);
  for (let i = 1; i <= n; i++) {
    p[0] = i; let j0 = 0; minv.fill(INF); used.fill(0);
    do {
      used[j0] = 1; const i0 = p[j0]; let delta = INF, j1 = 0;
      for (let j = 1; j <= n; j++) if (!used[j]) {
        const cur = cost[(i0 - 1) * n + (j - 1)] - u[i0] - v[j];
        if (cur < minv[j]) { minv[j] = cur; way[j] = j0; }
        if (minv[j] < delta) { delta = minv[j]; j1 = j; }
      }
      for (let j = 0; j <= n; j++) if (used[j]) { u[p[j]] += delta; v[j] -= delta; } else minv[j] -= delta;
      j0 = j1;
    } while (p[j0] !== 0);
    do { const j1 = way[j0]; p[j0] = p[j1]; j0 = j1; } while (j0);
  }
  let total = 0; for (let j = 1; j <= n; j++) total += cost[(p[j] - 1) * n + (j - 1)];
  return total;
}
let cbuf = new Float64Array(64 * 64);
function peakDistance(q, r) {            // q, r: flat [h/sigmaH, c/sigmaC, ...]
  const n1 = q.length / 2, n2 = r.length / 2, n = Math.max(n1, n2);
  if (!n1 || !n2) return TH;
  if (cbuf.length < n * n) cbuf = new Float64Array(n * n);
  for (let i = 0; i < n; i++) for (let j = 0; j < n; j++) {
    if (i < n1 && j < n2) { const d = Math.hypot(q[2 * i] - r[2 * j], q[2 * i + 1] - r[2 * j + 1]); cbuf[i * n + j] = d <= TH ? d : d + 1; }
    else cbuf[i * n + j] = TH;
  }
  return hungarian(cbuf, n) / n;
}
function parsePeaks(text) {              // '13C:1H' pairs ('19.5:1.07|75.5:4.67', or one 'dC dH' pair per line)
  const out = [];
  for (const part of text.split(/[|;\n]+/)) {
    const nums = part.trim().split(/[\s:,\t]+/).filter(Boolean).map(Number);
    if (nums.length < 2 || nums.some(isNaN)) { if (part.trim()) return {error: "Cannot read “" + part.trim() + "” (use 13C:1H pairs in ppm)"}; continue; }
    let [c, h] = nums; if (c <= 15 && h > 20) [c, h] = [h, c];
    out.push([c, h]);
  }
  return out.length ? {peaks: out} : {error: "No peaks found"};
}
const RANK_KEEP = 200, RANK_BUDGET_MS = 20000;
async function rankPeaks(peaks, status) {
  // Records are tried in order of a lower bound of the distance (|n1-n2| unmatched peaks cost TH each, over max(n1,n2)),
  // so the ranking stops as soon as no untried record can enter the best RANK_KEEP; a time budget bounds very long queries.
  const q = []; for (const [c, h] of peaks) q.push(h / SIG_H, c / SIG_C);
  const n1 = peaks.length, lb = new Float32Array(N), dist = new Float32Array(N).fill(Infinity);
  for (let k = 0; k < N; k++) { const n2 = R[k].pairs.length; lb[k] = n2 ? Math.abs(n1 - n2) * TH / Math.max(n1, n2) : Infinity; }
  const order = Array.from({length: N}, (_, k) => k).sort((a, b) => lb[a] - lb[b]);
  const best = []; let kth = Infinity, done = 0, stopped = "", t0 = Date.now();
  for (let i = 0; i < N; i++) {
    const k = order[i]; if (lb[k] > kth) break;
    const r = []; for (const p of R[k].pairs) r.push(p[2] / SIG_H, p[1] / SIG_C);
    const d = peakDistance(q, r); dist[k] = d; done++;
    if (best.length < RANK_KEEP || d < kth) {
      let lo = 0, hi = best.length; while (lo < hi) { const m = (lo + hi) >> 1; if (best[m] < d) lo = m + 1; else hi = m; }
      best.splice(lo, 0, d); if (best.length > RANK_KEEP) best.pop();
      kth = best.length === RANK_KEEP ? best[RANK_KEEP - 1] : Infinity;
    }
    if (done % 200 === 0) {
      status.textContent = `Ranking… ${done.toLocaleString()} records`;
      await new Promise(res => setTimeout(res));
      if (Date.now() - t0 > RANK_BUDGET_MS) { stopped = "time"; break; }
    }
  }
  return {dist, ranked: done, stopped};
}

/* ---------- browse view ---------- */
const NSHOW = 60;
function activeChips() {
  const chips = [];
  FAC.forEach((f, fi) => state.sel[fi].forEach(v => chips.push(`<button class="chip" data-f="${fi}" data-v="${v}">${esc(f.label)}: ${esc(f.vals[v])} ×</button>`)));
  RANGES.forEach(g => { const [lo, hi] = state.rng[g.key] || []; if ((lo ?? "") !== "" || (hi ?? "") !== "")
    chips.push(`<button class="chip" data-r="${g.key}">${esc(g.label)}: ${lo || "…"}–${hi || "…"} ×</button>`); });
  if (state.q.trim()) chips.push(`<button class="chip" data-q="1">search: ${esc(state.q.trim())} ×</button>`);
  if (state.peaks) chips.push(`<button class="chip" data-p="1">peak-list ranking (${state.peaks.peaks.length} peaks, ${state.peaks.ranked.toLocaleString()} records ranked${state.peaks.stopped ? ", time limit" : ""}) ×</button>`);
  return chips;
}
function facetHtml(fi) {
  const f = FAC[fi], c = state.cnt[fi], sel = state.sel[fi], ids = [];
  for (let v = 0; v < f.vals.length; v++) if (c[v] > 0 || sel.has(v)) ids.push(v);
  ids.sort((a, b) => (sel.has(b) - sel.has(a)) || (f.order === "year" ? f.vals[b].localeCompare(f.vals[a]) : (c[b] - c[a]) || f.vals[a].localeCompare(f.vals[b])));
  const lim = state.showAll[fi] ? 500 : 8, rows = ids.slice(0, lim).map(v =>
    `<label class="val"><input type="checkbox" data-f="${fi}" data-v="${v}"${sel.has(v) ? " checked" : ""}><span class="t">${esc(f.vals[v])}</span><span class="n">${c[v].toLocaleString()}</span></label>`).join("");
  const more = ids.length > 8 ? `<button class="more" data-more="${fi}">${state.showAll[fi] ? "show fewer" : `show all ${ids.length.toLocaleString()}`}</button>` : "";
  if (!ids.length || (f.vals.length < 2 && !sel.size)) return "";  // one value for every record says nothing
  return `<details class="f" data-fi="${fi}"${state.openF[fi] ?? (fi < 3) ? " open" : ""}><summary>${esc(f.label)}${sel.size ? ` <span class="muted">(${sel.size})</span>` : ""}</summary><div class="vals">${rows}</div>${more}</details>`;
}
function rangeHtml() {
  return RANGES.map(g => { const [lo, hi] = state.rng[g.key] || ["", ""];
    return `<h3>${esc(g.label)}</h3><div class="range"><div><label>min</label><input type="number" data-r="${g.key}" data-end="0" value="${lo ?? ""}"></div><div><label>max</label><input type="number" data-r="${g.key}" data-end="1" value="${hi ?? ""}"></div></div>`; }).join("");
}
function cardHtml(k) {
  const r = R[k];
  const d = state.peaks && isFinite(state.peaks.dist[k]) ? `<span class="tag">d = ${state.peaks.dist[k].toFixed(2)}</span>` : "";
  return `<button class="card rec" data-id="${k}"><div class="st">${structOrNone(r)}</div>
    <div class="nm">${esc(r.name || r.key)}</div>
    <div class="sub">${esc(r.mol ? r.mol.formula : r.formulaPrinted)}${r.mol ? " · " + fmt(r.mol.mw, 1) : ""} · ${r.npairs} peaks</div>
    <div class="sub">${esc(r.organism || "organism not stated")}</div>
    <div class="tags"><span class="tag ${r.route}">${r.route}</span>${d}</div></button>`;
}
function renderList(reset) {
  const box = $("#list"); if (!box) return;
  if (reset) { box.innerHTML = ""; state.rendered = 0; }
  const end = Math.min(state.result.length, Math.max(state.limit, state.rendered));
  let html = ""; for (let k = state.rendered; k < end; k++) html += cardHtml(state.result[k]);
  box.insertAdjacentHTML("beforeend", html); state.rendered = end;
  const s = $("#sentinel"); s.textContent = end < state.result.length ? "Loading more…" : (state.result.length ? "End of results" : "No record matches");
}
function update() {
  compute();
  $("#count").textContent = `${state.result.length.toLocaleString()} of ${N.toLocaleString()} records`;
  $("#facets").innerHTML = FAC.map((_, fi) => facetHtml(fi)).join("");
  const chips = activeChips();
  $("#chips").innerHTML = chips.join("") + (chips.length ? `<button class="chip" data-clear="1">Clear all</button>` : "");
  $("#qhint").textContent = searchKind(state.q);
  $("#sort").querySelector("option[value=dist]").hidden = !state.peaks;
  state.limit = NSHOW; state.scroll = 0; renderList(true);
}

function showBrowse() {
  app.innerHTML = `<div class="layout"><aside class="card side">
      <details class="f" id="peakbox"${state.peaks ? " open" : ""}><summary>Peak-list search</summary>
        <p class="hint">Paste <b>13C:1H</b> pairs in ppm, e.g. <span class="mono">19.5:1.07|75.5:4.67|120.2:5.35</span>. Records are ranked by the distance of the NMR-Networking retrieval benchmark.</p>
        <textarea id="peaks" spellcheck="false" placeholder="19.5:1.07|75.5:4.67|120.2:5.35">${esc(state.peaks ? state.peaks.text : "")}</textarea>
        <div class="row" style="margin-top:6px"><button class="btn primary small" id="rank">Rank records</button><button class="btn small" id="unrank">Clear</button><span class="hint" id="rankstatus"></span></div>
      </details>
      <div id="ranges"></div><h3>Filters</h3><div id="facets"></div></aside>
    <section><div class="bar"><input type="text" id="q" class="grow" placeholder="Search name, formula, organism, class, journal, DOI, InChIKey, SMILES" value="${esc(state.q)}" aria-label="Search">
        <select id="sort" aria-label="Sort"><option value="name">Sort: name A–Z</option><option value="mw">MW ascending</option><option value="mwd">MW descending</option>
          <option value="pairs">Most peaks</option><option value="newest">Newest paper</option><option value="oldest">Oldest paper</option><option value="dist" hidden>Peak distance</option></select></div>
      <div class="hint" id="qhint"></div><div class="chips" id="chips"></div>
      <div class="bar"><span class="count" id="count"></span><span style="margin-left:auto" class="row">
        <button class="btn small" id="dlrec">Download results (CSV)</button><button class="btn small" id="dlpairs">Download their peaks (CSV)</button></span></div>
      <div class="grid" id="list"></div><div class="sentinel" id="sentinel"></div></section></div>`;
  $("#sort").value = state.sort;
  $("#ranges").innerHTML = rangeHtml();
  const keepScroll = state.scroll; update(); state.scroll = keepScroll;
  if (state.scroll) { state.limit = Math.max(state.limit, state.savedRendered || 0); renderList(false); window.scrollTo(0, state.scroll); }
  const io = new IntersectionObserver(es => { if (es[0].isIntersecting && state.rendered < state.result.length) { state.limit += NSHOW; renderList(false); } }, {rootMargin: "600px"});
  io.observe($("#sentinel"));
  bindBrowse();
}
function clearAll() { state.sel = FAC.map(() => new Set()); state.rng = {}; state.q = ""; state.peaks = null; if (state.sort === "dist") state.sort = "name"; }
function bindBrowse() {
  let t;
  $("#q").addEventListener("input", e => { clearTimeout(t); t = setTimeout(() => { state.q = e.target.value; update(); }, 180); });
  $("#sort").addEventListener("change", e => { state.sort = e.target.value; update(); });
  $("#list").addEventListener("click", e => { const c = e.target.closest(".rec"); if (c) { state.scroll = window.scrollY; state.savedRendered = state.rendered; location.hash = "#/r/" + c.dataset.id; } });
  $("#chips").addEventListener("click", e => {
    const c = e.target.closest(".chip"); if (!c) return;
    if (c.dataset.clear) clearAll();
    else if (c.dataset.f !== undefined) state.sel[+c.dataset.f].delete(+c.dataset.v);
    else if (c.dataset.r) delete state.rng[c.dataset.r];
    else if (c.dataset.q) { state.q = ""; $("#q").value = ""; }
    else if (c.dataset.p) { state.peaks = null; if (state.sort === "dist") { state.sort = "name"; $("#sort").value = "name"; } }
    update();
  });
  const side = $(".side");
  side.addEventListener("change", e => {
    const el = e.target;
    if (el.dataset.f !== undefined && el.type === "checkbox") { const s = state.sel[+el.dataset.f], v = +el.dataset.v; el.checked ? s.add(v) : s.delete(v); update(); }
  });
  side.addEventListener("input", e => {
    const el = e.target; if (!el.dataset.r) return;
    const cur = state.rng[el.dataset.r] || [null, null]; cur[+el.dataset.end] = el.value === "" ? null : el.value; state.rng[el.dataset.r] = cur;
    clearTimeout(t); t = setTimeout(update, 350);
  });
  side.addEventListener("click", e => { const m = e.target.closest(".more"); if (m) { e.preventDefault(); state.showAll[m.dataset.more] = !state.showAll[m.dataset.more]; update(); } });
  side.addEventListener("toggle", e => { const d = e.target; if (d.dataset && d.dataset.fi !== undefined) state.openF[d.dataset.fi] = d.open; }, true);
  $("#rank").addEventListener("click", async () => {
    const st = $("#rankstatus"), p = parsePeaks($("#peaks").value);
    if (p.error) { st.textContent = p.error; return; }
    $("#rank").disabled = true;
    const res = await rankPeaks(p.peaks, st);
    state.peaks = {peaks: p.peaks, text: $("#peaks").value, dist: res.dist, ranked: res.ranked, stopped: res.stopped}; state.sort = "dist"; $("#sort").value = "dist";
    $("#rank").disabled = false; st.textContent = ""; update();
  });
  $("#unrank").addEventListener("click", () => { state.peaks = null; if (state.sort === "dist") { state.sort = "name"; $("#sort").value = "name"; } $("#peaks").value = ""; update(); });
  $("#dlrec").addEventListener("click", () => download("hsqc_atlas_records.csv", csv([["route", "peak_list", "name", "smiles", "inchikey", "formula", "mw", "doi", "journal", "year", "organism", "family", "genus", "solvent", "field_1H_MHz", "extraction_confidence", "evidence_tier", "peaks"]]
    .concat(state.result.map(i => { const r = R[i]; return [r.route, r.key, r.name, r.mol ? r.mol.smiles : "", r.ik, r.mol ? r.mol.formula : r.formulaPrinted, r.mol ? r.mol.mw : "", r.p.doi, r.p.journal, r.p.year, r.organism, r.family, r.genus, r.solvent, r.f1h ?? "", r.confidence, r.evidence, r.npairs]; })))));
  $("#dlpairs").addEventListener("click", () => download("hsqc_atlas_peaks.csv", csv([["route", "peak_list", "inchikey", "position", "dC_ppm", "dH_ppm", "carbon_type", "dH_multiplicity", "J_Hz"]]
    .concat(state.result.flatMap(i => R[i].pairs.map(p => [R[i].route, R[i].key, R[i].ik, p[0], p[1], p[2], p[3], p[4], p[5]]))))));
}

/* ---------- detail view ---------- */
function niceTicks(lo, hi, n) {
  const raw = (hi - lo) / n, mag = Math.pow(10, Math.floor(Math.log10(raw))), f = raw / mag;
  const step = (f < 1.5 ? 1 : f < 3.5 ? 2 : f < 7.5 ? 5 : 10) * mag, out = [];
  for (let v = Math.ceil(lo / step) * step; v <= hi + 1e-9; v += step) out.push(+v.toFixed(6));
  return out;
}
function plotSvg(pairs) {
  const W = 560, H = 420, ml = 48, mr = 14, mt = 12, mb = 40;
  if (!pairs.length) return `<p class="muted">No peaks.</p>`;
  const hs = pairs.map(p => p[2]), cs = pairs.map(p => p[1]);
  let h0 = Math.min(...hs) - 0.3, h1 = Math.max(...hs) + 0.3, c0 = Math.min(...cs) - 6, c1 = Math.max(...cs) + 6;
  if (h1 - h0 < 1.5) { const m = (h0 + h1) / 2; h0 = m - 0.75; h1 = m + 0.75; }
  if (c1 - c0 < 20) { const m = (c0 + c1) / 2; c0 = m - 10; c1 = m + 10; }
  const X = h => ml + (h1 - h) / (h1 - h0) * (W - ml - mr), Y = c => mt + (c1 - c) / (c1 - c0) * (H - mt - mb);
  let g = "";
  for (const t of niceTicks(h0, h1, 7)) g += `<line x1="${X(t)}" y1="${mt}" x2="${X(t)}" y2="${H - mb}"/><text x="${X(t)}" y="${H - mb + 15}" text-anchor="middle">${t}</text>`;
  for (const t of niceTicks(c0, c1, 7)) g += `<line x1="${ml}" y1="${Y(t)}" x2="${W - mr}" y2="${Y(t)}"/><text x="${ml - 6}" y="${Y(t) + 4}" text-anchor="end">${t}</text>`;
  const pts = pairs.map((p, i) => `<circle data-i="${i}" cx="${f1(X(p[2]))}" cy="${f1(Y(p[1]))}" r="4.5"/>`).join("");
  return `<svg class="plot" id="plot" viewBox="0 0 ${W} ${H}" role="img" aria-label="HSQC plot"><g class="grid">${g}</g>
    <text x="${(ml + W - mr) / 2}" y="${H - 6}" text-anchor="middle">δH (ppm)</text>
    <text transform="translate(12 ${(mt + H - mb) / 2}) rotate(-90)" text-anchor="middle">δC (ppm)</text>${pts}</svg>`;
}
function relatedIds(r) {
  if (!byIK14) { byIK14 = new Map(); R.forEach(x => { const k = x.ik.slice(0, 14); if (k.length === 14) { if (!byIK14.has(k)) byIK14.set(k, []); byIK14.get(k).push(x.id); } }); }
  return (byIK14.get(r.ik.slice(0, 14)) || []).filter(i => i !== r.id);
}
const kv = rows => `<dl class="kv">${rows.filter(x => x[1] !== "" && x[1] != null).map(([k, v, raw]) => `<dt>${esc(k)}</dt><dd>${raw ? v : esc(v)}</dd>`).join("")}</dl>`;
function showDetail(id) {
  const r = R[id]; if (!r) { location.hash = "#/"; return; }
  const pairs = r.pairs.slice().sort((a, b) => b[1] - a[1]);
  const tip = $("#tip") || document.body.appendChild(Object.assign(document.createElement("div"), {id: "tip", className: "tip"}));
  const doi = r.p.doi ? `<a href="https://doi.org/${encodeURI(r.p.doi)}" target="_blank" rel="noopener">${esc(r.p.doi)}</a>` : "";
  const rel = relatedIds(r);
  const copy = (txt, what) => txt ? `<button class="btn small" data-copy="${esc(txt)}" data-what="${what}">copy</button>` : "";
  app.innerHTML = `<p><a href="#/" id="back">← Back to results</a></p><div class="detail">
    <div class="card pane"><h2>${esc(r.name || r.key)}</h2>
      <div class="row"><span class="tag ${r.route}">${r.route} route</span>
        ${r.sstatus && r.sstatus !== "structure" ? `<span class="tag warn">${esc(r.sstatus)}</span>` : ""}</div>
      <div class="big" style="margin-top:10px">${structOrNone(r)}</div>
      <h3>Structure</h3>${kv([["Formula", r.mol ? r.mol.formula : ""], ["MW", r.mol ? fmt(r.mol.mw, 2) : ""],
        ["Exact mass", r.mol ? fmt(r.mol.exact, 4) : ""],
        ["InChIKey", r.ik ? `<span class="mono">${esc(r.ik)}</span> ${copy(r.ik, "InChIKey")}` : "", true],
        ["SMILES", r.mol ? `<span class="mono">${esc(r.mol.smiles)}</span> ${copy(r.mol.smiles, "SMILES")}` : "", true],
        ["PubChem", r.cid ? r.cid.split(";").map(c => `<a href="https://pubchem.ncbi.nlm.nih.gov/compound/${encodeURIComponent(c)}" target="_blank" rel="noopener">${esc(c)}</a>`).join(", ") : "", true],
        ["Structure confidence", r.sconf], ["Peak list", r.key]])}
      ${rel.length ? `<h3>Same structure, other records (${rel.length})</h3><div class="row">${rel.slice(0, 12).map(i => `<a href="#/r/${i}" class="tag ${R[i].route}">${R[i].route} · ${esc(R[i].p.year || R[i].key.slice(0, 18))}</a>`).join("")}</div>` : ""}
    </div>
    <div class="card pane"><div class="row"><h3 style="margin:0">HSQC correlations (${r.npairs} peaks)</h3>
        <span style="margin-left:auto" class="row"><button class="btn small" id="tsv">Copy TSV</button><button class="btn small" id="dl">Download CSV</button><button class="btn small" id="asq">Search by these peaks</button></span></div>
      <div style="margin-top:8px">${plotSvg(pairs)}</div>
      <h3>Peaks</h3><div class="tblwrap"><table class="tbl"><thead><tr><th>Position</th><th>δC</th><th>δH</th><th>Carbon</th><th>Mult.</th><th>J (Hz)</th></tr></thead><tbody>
        ${pairs.map((p, i) => `<tr data-i="${i}"><td>${esc(p[0])}</td><td class="num">${fmt(p[1], 2)}</td><td class="num">${fmt(p[2], 3)}</td><td>${esc(p[3])}</td><td>${esc(p[4])}</td><td>${esc(p[5])}</td></tr>`).join("")}</tbody></table></div>
      <h3>Plant source</h3>${kv([["As printed", r.organism], ["Class", r.oclass.replace(/;/g, "; ")], ["Order", r.order.replace(/;/g, "; ")], ["Family", r.family.replace(/;/g, "; ")], ["Genus", r.genus.replace(/;/g, "; ")], ["Species", r.species.replace(/;/g, "; ")], ["Plant part", r.part.replace(/;/g, "; ")]])}
      <h3>Acquisition</h3>${kv([["Solvent", r.solvent], ["1H field (MHz)", r.f1h ?? ""], ["13C field (MHz)", r.f13c ?? ""], ["Reference standard", r.reference], ["Vendor", r.vendor]])}
      <h3>Article</h3>${kv([["Title", r.p.title], ["Journal", r.p.journal], ["Year", r.p.year], ["Publisher", r.p.publisher], ["DOI", doi, true]])}
      <h3>Extraction</h3>${kv([["Route", r.route], ["HSQC type", r.hsqcType], ["Confidence", r.confidence], ["Evidence tier", r.evidence], ["HSQC evidence", r.hsqcEvidence]])}
      <h3>Classification</h3>${kv([["NPClassifier pathway", r.pathway.replace(/;/g, "; ")], ["Superclass", r.superclass.replace(/;/g, "; ")], ["Class", r.npclass.replace(/;/g, "; ")]])}
    </div></div>`;
  window.scrollTo(0, 0);
  app.onclick = e => { const c = e.target.closest("[data-copy]"); if (c) copyText(c.dataset.copy, c.dataset.what); };
  $("#back").addEventListener("click", e => { if (history.length > 1) { e.preventDefault(); history.back(); } });
  $("#tsv").addEventListener("click", () => copyText("position\tdC_ppm\tdH_ppm\tcarbon_type\tdH_multiplicity\tJ_Hz\n" + pairs.map(p => p.join("\t")).join("\n"), "peaks as TSV"));
  $("#dl").addEventListener("click", () => download((r.ik || r.key).replace(/[^A-Za-z0-9_-]/g, "_") + "_hsqc.csv", csv([["position", "dC_ppm", "dH_ppm", "carbon_type", "dH_multiplicity", "J_Hz"]].concat(pairs))));
  $("#asq").addEventListener("click", () => {
    if (!pairs.length) { toast("No peaks"); return; }
    state.peaks = null; state.scroll = 0; state.pendingPeaks = pairs.map(p => p[1].toFixed(2) + ":" + p[2].toFixed(3)).join("|"); location.hash = "#/";
  });
  const hl = (i, on) => { for (const el of app.querySelectorAll(`[data-i="${i}"]`)) el.classList.toggle("hl", on); };
  app.onmouseover = e => {
    const el = e.target.closest("[data-i]"); if (!el) return; hl(el.dataset.i, true);
    const p = pairs[+el.dataset.i]; tip.textContent = `${p[0] ? p[0] + "  " : ""}δC ${fmt(p[1], 2)}  δH ${fmt(p[2], 3)}`; tip.style.display = "block";
  };
  app.onmousemove = e => { tip.style.left = e.clientX + 12 + "px"; tip.style.top = e.clientY + 12 + "px"; };
  app.onmouseout = e => { const el = e.target.closest("[data-i]"); if (el) { hl(el.dataset.i, false); tip.style.display = "none"; } };
}

/* ---------- about ---------- */
function showAbout() {
  const rep = META.report, miss = Object.entries(rep.missing_columns || {});
  app.innerHTML = `<div class="about card pane"><h2 style="margin-top:0">About this file</h2>
    <p>One self-contained page: the database is inside it, nothing is fetched, and it works offline. ${META.release ? `Release <b>${esc(META.release)}</b>. ` : ""}Built ${esc(META.built_utc)}${META.sample ? " (a <b>sample</b> of the peak lists, not the full database)" : ""}.</p>
    <div class="note"><b>Nothing was filtered.</b> Every row of the release tables is here; confidence, evidence tier and whether there is a structure are facets, not exclusions.</div>
    <h2>Contents</h2><table><tr><th>Peak lists (records)</th><td>${META.n_records.toLocaleString()}</td></tr>
      <tr><th>Peak lists with a structure</th><td>${META.n_with_structure.toLocaleString()}</td></tr><tr><th>Distinct structures</th><td>${META.n_structures.toLocaleString()}</td></tr>
      <tr><th>HSQC peaks</th><td>${META.n_peaks.toLocaleString()}</td></tr><tr><th>Articles</th><td>${META.n_papers.toLocaleString()}</td></tr>
      ${Object.entries(META.routes).map(([k, v]) => `<tr><th>${esc(k)} route peak lists</th><td>${v.toLocaleString()}</td></tr>`).join("")}</table>
    <h2>How to read a record</h2><ul>
      <li><b>Record</b>: one peak list, a row of <span class="mono">spectra.csv</span>: one compound of one article (Table and Text routes) or one HSQC figure (Image route). The same structure read from several articles appears once per peak list; the record page links them.</li>
      <li><b>Structure</b>: from <span class="mono">structures.csv</span> by InChIKey, drawn from RDKit 2D coordinates. A peak list of a compound without a usable structure is kept and flagged “no structure”.</li>
      <li><b>Plant source</b>: the organism named for the peak list; when none is named, every plant source of the article (GBIF classification).</li>
      <li><b>Peak-list search</b>: the modified Hungarian distance of NMR-Networking with the defaults of the retrieval benchmark (σH 0.01, σC 0.2, zero padding), against the peaks of each record.</li></ul>
    <h2>Build report</h2>
    <p class="muted">Rows read: ${esc(JSON.stringify(rep.rows))}</p>
    ${(rep.missing_files || []).length ? `<p class="err">Tables not found: ${esc(rep.missing_files.join(", "))}</p>` : ""}
    ${miss.length ? `<p>Columns a table lacks (blank in the page):</p><ul>${miss.map(([k, v]) => `<li><span class="mono">${esc(k)}</span>: ${esc(v.join(", "))}</li>`).join("")}</ul>` : `<p class="muted">Every expected column was found.</p>`}
    <h2>Rebuild</h2><p class="mono">uv run hsqc-explorer build</p><p class="muted">Reads the release tables in <span class="mono">data/</span>; see the README.</p></div>`;
}

/* ---------- routing ---------- */
function route() {
  const h = location.hash || "#/";
  document.querySelectorAll(".topnav a").forEach(a => a.classList.toggle("active", (a.dataset.view === "about") === (h === "#/about")));
  const tip = $("#tip"); if (tip) tip.style.display = "none";
  app.onclick = app.onmouseover = app.onmousemove = app.onmouseout = null;
  if (h.startsWith("#/r/")) showDetail(+h.slice(4));
  else if (h === "#/about") showAbout();
  else {
    showBrowse();
    if (state.pendingPeaks) { const t = state.pendingPeaks; state.pendingPeaks = null; $("#peaks").value = t; $("#peakbox").open = true; $("#rank").click(); }
  }
}
window.addEventListener("hashchange", route);

(async function main() {
  try {
    decode(await loadData());
    $("#badge").textContent = `${N.toLocaleString()} peak lists · ${META.n_structures.toLocaleString()} structures${META.sample ? " · sample" : ""}`;
    buildFacets(); state.sel = FAC.map(() => new Set());
    route();
  } catch (e) {
    app.innerHTML = `<p class="err">Could not open the data: ${esc(e.message || e)}</p>`;
    console.error(e);
  }
})();
})();
