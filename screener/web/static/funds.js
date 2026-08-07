// One engine for all three fund screens, built for someone who has never heard
// of Sortino or drawdown. The page sets window.SCREEN; the schema (plain labels,
// data-derived bounds) drives the filters. Cards lead with a plain verdict and a
// rupee outcome; every technical number lives behind a "Details" toggle.
const SCREEN = window.SCREEN || "long";
const SIP_MONTHLY = 10000; // the "₹10k/month" story
const LUMPSUM = 10000;
let SCHEMA = [], SORTS = [], BACKTEST = null, DEBOUNCE = null;

const $ = (id) => document.getElementById(id);
async function j(url) { const r = await fetch(url); if (!r.ok) throw new Error(await r.text()); return r.json(); }
const pct = (v) => (v === null || v === undefined ? "–" : (+v).toFixed(1).replace(/\.0$/, "") + "%");
function inr(n) { // Indian digit grouping: 1234567 -> 12,34,567
  if (n === null || n === undefined) return "–";
  const s = Math.round(n).toString();
  if (s.length <= 3) return "₹" + s;
  const last3 = s.slice(-3), rest = s.slice(0, -3);
  return "₹" + rest.replace(/\B(?=(\d\d)+(?!\d))/g, ",") + "," + last3;
}
function pickSip(r) {
  for (const [k, y] of [["sip_5y_pct", 5], ["sip_3y_pct", 3], ["sip_1y_pct", 1]])
    if (r[k] !== null && r[k] !== undefined) return { v: r[k], y };
  return null;
}
function pickGrow(r) {
  for (const [k, y] of [["grow_5y", 5], ["grow_3y", 3], ["grow_1y", 1]])
    if (r[k] !== null && r[k] !== undefined) return { v: r[k], y };
  return null;
}

async function init() {
  try { BACKTEST = await j("/api/funds/backtest"); } catch (e) { BACKTEST = null; }
  const s = await j("/api/funds/schema?screen=" + SCREEN);
  SCHEMA = s.filters; SORTS = s.sort_options || [];
  $("summary").textContent =
    `${s.n_evaluated} funds` + (s.capped ? ` (of ${s.n_universe}, trimmed for speed)` : "") +
    " · click any fund for the full picture";
  renderControls();
  if (SCREEN === "sector") await loadSectors();
  else await runCards({});
}

// ---- controls: sort + plain filters --------------------------------------
function renderControls() {
  const host = $("filters"); host.innerHTML = "";
  if (SORTS.length) {
    const w = document.createElement("div"); w.className = "fctl";
    w.innerHTML = `<label>Sort by</label><select id="f-sort">` +
      SORTS.map((o, i) => `<option value="${o.field}" ${i === 0 ? "selected" : ""}>${o.label}</option>`).join("") +
      `</select>`;
    host.appendChild(w);
    $("f-sort").addEventListener("change", schedule);
  }
  for (const f of SCHEMA) {
    const w = document.createElement("div"); w.className = "fctl";
    const id = "f-" + f.id;
    let inner = `<label title="${f.help || ""}">${f.label || f.id}${f.help ? ` <span class="hint">ⓘ<span class="tip">${f.help}</span></span>` : ""}</label>`;
    if (f.type === "range")
      inner += `<input type="range" id="${id}" min="${f.min}" max="${f.max}" step="${f.step}" value="${f.default}"><span class="val" id="${id}-v">${f.default}</span>`;
    else if (f.type === "toggle")
      inner += `<label class="sw"><input type="checkbox" id="${id}" ${f.default ? "checked" : ""}><span></span></label>`;
    else if (f.type === "single-select")
      inner += `<select id="${id}">` + f.options.map((o) => `<option ${o === f.default ? "selected" : ""}>${o}</option>`).join("") + `</select>`;
    else if (f.type === "multiselect")
      inner += `<select id="${id}" multiple size="${Math.min(4, (f.options || []).length || 1)}">` + f.options.map((o) => `<option value="${o}">${o}</option>`).join("") + `</select>`;
    else inner += `<input type="text" id="${id}" placeholder="type a name…">`;
    w.innerHTML = inner; host.appendChild(w);
    const node = $(id);
    node.addEventListener(f.type === "search" ? "input" : "change", () => {
      if (f.type === "range") $(id + "-v").textContent = node.value;
      schedule();
    });
  }
}
function schedule() { clearTimeout(DEBOUNCE); DEBOUNCE = setTimeout(() => (SCREEN === "sector" ? loadSectors() : runCards({})), 250); }

function collectParams() {
  const p = new URLSearchParams();
  const sort = $("f-sort"); if (sort) p.set("sort", sort.value);
  for (const f of SCHEMA) {
    const node = $("f-" + f.id); if (!node) continue;
    if (f.type === "toggle") { if (node.checked) p.set(f.id, "1"); }
    else if (f.type === "multiselect") { const v = [...node.selectedOptions].map((o) => o.value); if (v.length) p.set(f.id, v.join(",")); }
    else if (f.type === "range") { if (+node.value !== +f.default || f.id === "min_track_record") p.set(f.id, node.value); }
    else if (node.value) p.set(f.id, node.value);
  }
  return p;
}

// ---- fund cards ----------------------------------------------------------
function heroHtml(r) {
  if (SCREEN === "short") {
    const g = pickGrow(r);
    return `<div class="hero">${pct(r.ret_3m_pct)} <span class="herol">in the last 3 months</span></div>` +
      (g ? `<div class="heros">${inr(LUMPSUM)} → <b>${inr(g.v)}</b> over ${g.y}y</div>` : "");
  }
  const sip = pickSip(r);
  return (sip ? `<div class="hero">${pct(sip.v)}<span class="herol">a year on a ${inr(SIP_MONTHLY)}/mo SIP (${sip.y}y)</span></div>` : `<div class="hero">–</div>`) +
    (pickGrow(r) ? `<div class="heros">${inr(LUMPSUM)} → <b>${inr(pickGrow(r).v)}</b> over ${pickGrow(r).y}y</div>` : "");
}
function calBars(cal) {
  if (!cal) return "";
  const yrs = Object.keys(cal).sort();
  if (!yrs.length) return "";
  const max = Math.max(...yrs.map((y) => Math.abs(cal[y]))) || 1;
  return `<div class="cal">` + yrs.map((y) => {
    const v = cal[y], h = Math.max(3, Math.abs(v) / max * 34);
    return `<div class="calc"><span class="calv">${v > 0 ? "+" : ""}${Math.round(v)}</span>
      <div class="calbar ${v >= 0 ? "up" : "dn"}" style="height:${h}px"></div><span class="caly">'${y.slice(2)}</span></div>`;
  }).join("") + `</div>`;
}
function details(r) {
  return `<div class="tech">
    <div>Annual growth: 3y ${pct(r.cagr_3y_pct)} · 5y ${pct(r.cagr_5y_pct)}</div>
    <div>SIP return: 1y ${pct(r.sip_1y_pct)} · 3y ${pct(r.sip_3y_pct)} · 5y ${pct(r.sip_5y_pct)}</div>
    <div>Consistency ${pct(r.rolling_1y_consistency_pct)} · worst 1y ${pct(r.rolling_1y_worst_pct)}</div>
    <div>Deepest fall ${pct(r.max_drawdown_pct)} · ups-and-downs ${pct(r.vol_pct)} · running ${r.track_record_years}y</div>
    <div class="calh">Year by year</div>${calBars(r.calendar_returns)}
  </div>`;
}
function card(r) {
  const pl = r.plain || {};
  return `<div class="card" data-code="${r.scheme_code}">
    <div class="cname">${r.scheme_name}</div>
    <div class="csub">${r.fund_house || ""}${r.sector ? " · " + r.sector : (r.sub_category ? " · " + r.sub_category : "")}</div>
    <div class="verdict">${pl.sentence || ""}</div>
    ${heroHtml(r)}
    <button class="disc" onclick="toggleDetails(this)">Details ▾</button>
    <div class="dwrap" hidden>${details(r)}</div>
  </div>`;
}
function toggleDetails(btn) {
  const d = btn.nextElementSibling; const open = !d.hidden;
  d.hidden = open; btn.textContent = open ? "Details ▾" : "Details ▴";
}
window.toggleDetails = toggleDetails;

async function runCards(extra, heading) {
  const p = collectParams(); p.set("screen", SCREEN);
  for (const [k, v] of Object.entries(extra || {})) p.set(k, v);
  const data = await j("/api/funds?" + p.toString());
  let h = heading ? `<h3>${heading}</h3>` : "";
  h += `<div class="count">${data.shown} of ${data.total} funds</div>`;
  h += `<div class="cards">` + (data.rows.length ? data.rows.map(card).join("") : `<div class="empty">No funds match — loosen a filter.</div>`) + `</div>`;
  $("results").innerHTML = h;
  $("results").querySelectorAll(".card").forEach((c) =>
    c.addEventListener("click", (e) => { if (!e.target.classList.contains("disc")) openDetail(c.dataset.code); }));
}

// ---- sector: leading themes + a top pick, in plain words -----------------
async function loadSectors() {
  const lb = $("f-lookback") ? $("f-lookback").value : "3m";
  const topN = $("f-top_sectors") ? +$("f-top_sectors").value : 5;
  const outperf = $("f-outperforming_only") && $("f-outperforming_only").checked;
  const accel = $("f-accelerating_only") && $("f-accelerating_only").checked;
  const data = await j("/api/funds/sectors?lookback=" + lb);
  let board = data.sectors;
  if (outperf) board = board.filter((b) => b.rel_strength > 0);
  if (accel) board = board.filter((b) => b.accelerating);
  board = board.slice(0, topN);
  let h = `<h3>Themes leading now <span class="sub2">(momentum over ${lb})</span></h3><div class="secgrid">`;
  h += board.map((b) => `<div class="seccard" data-sec="${encodeURIComponent(b.sector)}">
      <div class="secrank">#${b.rank}</div>
      <div class="secname">${b.sector}</div>
      <div class="secguide ${b.rel_strength > 0 ? "good" : "bad"}">${b.guide}</div>
      <div class="secmeta">${pct(b.momentum)} · ${b.n_funds} funds${b.accelerating ? " · ▲ speeding up" : " · ▼ cooling"}</div>
      ${b.top_pick ? `<div class="secpick">Best fund: <b>${b.top_pick.scheme_name}</b><br><span>${b.top_pick.verdict || ""}</span></div>` : ""}
    </div>`).join("") + `</div>`;
  $("leaderboard").innerHTML = h;
  $("leaderboard").querySelectorAll(".seccard").forEach((tr) =>
    tr.addEventListener("click", () => { const s = decodeURIComponent(tr.dataset.sec); runCards({ sector: s }, "Funds in " + s); }));
  if (board.length) $("leaderboard").querySelector(".seccard").click();
}

// ---- detail: chart + rupee outcomes + honest track-record note -----------
function sparkline(series) {
  if (!series || series.length < 2) return "";
  const ys = series.map((p) => p[1]), lo = Math.min(...ys), hi = Math.max(...ys), W = 560, H = 120;
  const pts = series.map((p, i) => `${(i / (series.length - 1) * W).toFixed(1)},${(H - (p[1] - lo) / (hi - lo || 1) * H).toFixed(1)}`).join(" ");
  return `<svg viewBox="0 0 ${W} ${H}" class="spark" preserveAspectRatio="none"><polyline fill="none" stroke="var(--accent)" stroke-width="2" points="${pts}"/></svg>
    <div class="sparkax"><span>${series[0][0]}</span><span>${series[series.length - 1][0]}</span></div>`;
}
function trackNote(r) {
  // honest: only claim predictiveness where the backtest actually validated it
  if (!BACKTEST || !BACKTEST.ratings) return "";
  const short = BACKTEST.ratings.short;
  if (SCREEN === "short" && short && short.fdr_significant)
    return `<div class="note ok">✓ In back-testing, this short-term ranking has tended to predict the next few months (modestly).</div>`;
  if (SCREEN === "long")
    return `<div class="note warn">A quality snapshot, not a forecast — past long-term returns did not reliably predict future ones in testing.</div>`;
  return "";
}
async function openDetail(code) {
  const d = await j("/api/funds/" + code); const r = d.row || {};
  const sip = pickSip(r), grow = pickGrow(r);
  let h = `<div class="modal-inner"><button class="x" onclick="closeDetail()">✕</button>
    <h2>${r.scheme_name || code}</h2>
    <div class="sub">${r.fund_house || ""} · ${r.category || ""}${r.sector ? " · " + r.sector : ""}</div>
    <div class="verdict big">${(r.plain || {}).sentence || ""}</div>
    ${sparkline(d.nav)}
    <div class="outcomes">
      ${sip ? `<div class="oc"><div class="ocv">${pct(sip.v)}</div><div class="ocl">a year on a ${inr(SIP_MONTHLY)}/mo SIP (${sip.y}y)</div></div>` : ""}
      ${grow ? `<div class="oc"><div class="ocv">${inr(grow.v)}</div><div class="ocl">${inr(LUMPSUM)} invested ${grow.y}y ago</div></div>` : ""}
      <div class="oc"><div class="ocv">${pct(r.max_drawdown_pct)}</div><div class="ocl">deepest fall it has seen</div></div>
    </div>
    <div class="calh">Year by year</div>${calBars(r.calendar_returns)}
    ${trackNote(r)}
    <button class="disc" onclick="toggleDetails(this)">Technical details ▾</button>
    <div class="dwrap" hidden>${details(r)}</div>
  </div>`;
  const m = $("detail"); m.innerHTML = h; m.style.display = "flex";
}
function closeDetail() { $("detail").style.display = "none"; }
window.closeDetail = closeDetail;

init().catch((e) => { $("summary").innerHTML = `<span class="err">Failed to load: ${e.message}</span>`; });
