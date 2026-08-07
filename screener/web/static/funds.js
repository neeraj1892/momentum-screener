// One filter engine for all three fund screens. The page sets window.SCREEN
// ('short' | 'long' | 'sector'); everything else — which filters exist, their
// bounds, the columns — is driven by /api/funds/schema so the UI always
// matches live data. No per-screen hand-built forms.
const SCREEN = window.SCREEN || "long";
let SCHEMA = [];
let BACKTEST = null;
let DEBOUNCE = null;

const $ = (id) => document.getElementById(id);
async function j(url) {
  const r = await fetch(url);
  if (!r.ok) throw new Error(await r.text());
  return r.json();
}
const fmt = (v, d = 2) => (v === null || v === undefined ? "–" : (+v).toFixed(d).replace(/\.00$/, ""));

async function init() {
  try { BACKTEST = await j("/api/funds/backtest"); } catch (e) { BACKTEST = null; }
  const s = await j("/api/funds/schema?screen=" + SCREEN);
  SCHEMA = s.filters;
  $("summary").textContent =
    `${s.n_evaluated} Direct-Growth funds evaluated` +
    (s.capped ? ` — universe ${s.n_universe}, capped for speed` : "");
  renderFilters();
  if (SCREEN === "sector") await loadSectors();
  else await runTable({});
}

// ---- filter rendering (generic over the schema) --------------------------
function renderFilters() {
  const host = $("filters");
  host.innerHTML = "";
  for (const f of SCHEMA) {
    const wrap = document.createElement("div");
    wrap.className = "fctl";
    const id = "f-" + f.id;
    let inner = `<label title="${f.help || ""}">${f.label || f.id}</label>`;
    if (f.type === "range") {
      inner += `<input type="range" id="${id}" min="${f.min}" max="${f.max}" step="${f.step}" value="${f.default}">
                <span class="val" id="${id}-v">${f.default}</span>`;
    } else if (f.type === "toggle") {
      inner += `<input type="checkbox" id="${id}" ${f.default ? "checked" : ""}>`;
    } else if (f.type === "single-select") {
      inner += `<select id="${id}">` +
        f.options.map((o) => `<option ${o === f.default ? "selected" : ""}>${o}</option>`).join("") +
        `</select>`;
    } else if (f.type === "multiselect") {
      inner += `<select id="${id}" multiple size="${Math.min(4, f.options.length || 1)}">` +
        f.options.map((o) => `<option value="${o}">${o}</option>`).join("") + `</select>`;
    } else { // search
      inner += `<input type="text" id="${id}" placeholder="type to search…">`;
    }
    wrap.innerHTML = inner;
    host.appendChild(wrap);
    const node = $(id);
    const ev = f.type === "search" ? "input" : "change";
    node.addEventListener(ev, () => {
      if (f.type === "range") $(id + "-v").textContent = node.value;
      schedule();
    });
  }
}

function schedule() {
  clearTimeout(DEBOUNCE);
  DEBOUNCE = setTimeout(() => (SCREEN === "sector" ? loadSectors() : runTable({})), 250);
}

// collect current filter values into query params
function collectParams() {
  const p = new URLSearchParams();
  for (const f of SCHEMA) {
    const node = $("f-" + f.id);
    if (!node) continue;
    if (f.type === "toggle") { if (node.checked) p.set(f.id, "1"); }
    else if (f.type === "multiselect") {
      const vals = [...node.selectedOptions].map((o) => o.value);
      if (vals.length) p.set(f.id, vals.join(","));
    } else if (f.type === "range") {
      // omit at the permissive extreme (no-op), send otherwise
      if (+node.value !== +f.default || f.id === "min_track_record") p.set(f.id, node.value);
    } else if (node.value) p.set(f.id, node.value);
  }
  return p;
}

// ---- results table -------------------------------------------------------
const COLS = [
  ["Rating", (r) => `${r[SCREEN + "_label"] ?? "–"} <span class="score">${fmt(r[SCREEN + "_score"], 0)}</span>`],
  ["Scheme", (r) => r.scheme_name],
  ["3m%", (r) => fmt(r.ret_3m_pct)], ["6m%", (r) => fmt(r.ret_6m_pct)],
  ["1y%", (r) => fmt(r.ret_1y_pct)], ["3yCAGR", (r) => fmt(r.cagr_3y_pct)],
  ["5yCAGR", (r) => fmt(r.cagr_5y_pct)], ["MDD%", (r) => fmt(r.max_drawdown_pct)],
  ["Sortino", (r) => fmt(r.sortino)], ["Yrs", (r) => fmt(r.track_record_years, 1)],
];
const SORT_FIELD = {
  "3m%": "ret_3m_pct", "6m%": "ret_6m_pct", "1y%": "ret_1y_pct",
  "3yCAGR": "cagr_3y_pct", "5yCAGR": "cagr_5y_pct", "MDD%": "max_drawdown_pct",
  "Sortino": "sortino", "Rating": SCREEN + "_score", "Yrs": "track_record_years",
};

async function runTable(extra, heading) {
  const p = collectParams();
  p.set("screen", SCREEN);
  for (const [k, v] of Object.entries(extra || {})) p.set(k, v);
  const data = await j("/api/funds?" + p.toString());
  const rows = data.rows;
  let h = heading ? `<h3>${heading}</h3>` : "";
  h += `<div class="count">${data.shown} shown / ${data.total} match</div>`;
  h += "<table><thead><tr>" +
    COLS.map(([label]) =>
      `<th class="${SORT_FIELD[label] ? "sortable" : ""}" data-f="${SORT_FIELD[label] || ""}">${label}</th>`).join("") +
    "</tr></thead><tbody>" +
    rows.map((r) => `<tr class="frow" data-code="${r.scheme_code}">` +
      COLS.map(([, g]) => `<td>${g(r)}</td>`).join("") + "</tr>").join("") +
    "</tbody></table>";
  $("results").innerHTML = h;
  $("results").querySelectorAll("th.sortable").forEach((th) =>
    th.addEventListener("click", () => runTable({ sort: th.dataset.f, ...(extra || {}) }, heading)));
  $("results").querySelectorAll("tr.frow").forEach((tr) =>
    tr.addEventListener("click", () => openDetail(tr.dataset.code)));
}

// ---- sector leaderboard (level 1) + drill-down (level 2) -----------------
async function loadSectors() {
  const lookback = $("f-lookback") ? $("f-lookback").value : "3m";
  const topN = $("f-top_sectors") ? +$("f-top_sectors").value : 5;
  const outperf = $("f-outperforming_only") && $("f-outperforming_only").checked;
  const accel = $("f-accelerating_only") && $("f-accelerating_only").checked;
  const data = await j("/api/funds/sectors?lookback=" + lookback);
  let board = data.sectors;
  if (outperf) board = board.filter((b) => b.rel_strength > 0);
  if (accel) board = board.filter((b) => b.accelerating);
  board = board.slice(0, topN);
  let h = `<h3>Sector leaderboard — momentum lookback ${lookback}</h3>`;
  h += `<table><thead><tr><th>#</th><th>Sector</th><th>Mom%</th><th>Rel str</th>` +
    `<th>Trend</th><th>Funds</th></tr></thead><tbody>` +
    board.map((b) => `<tr class="secrow" data-sec="${encodeURIComponent(b.sector)}">` +
      `<td>${b.rank}</td><td>${b.sector}</td><td>${fmt(b.momentum)}</td>` +
      `<td>${fmt(b.rel_strength)}</td><td>${b.accelerating ? "▲ accelerating" : "▼ decelerating"}</td>` +
      `<td>${b.n_funds}</td></tr>`).join("") + `</tbody></table>`;
  $("leaderboard").innerHTML = h;
  $("leaderboard").querySelectorAll("tr.secrow").forEach((tr) =>
    tr.addEventListener("click", () => runTable({ sector: decodeURIComponent(tr.dataset.sec) },
      "Funds in " + decodeURIComponent(tr.dataset.sec))));
  if (board.length) $("leaderboard").querySelector("tr.secrow").click();
}

// ---- fund detail: NAV chart + factor breakdown + backtest badge ----------
function sparkline(series) {
  if (!series || series.length < 2) return "";
  const ys = series.map((p) => p[1]);
  const lo = Math.min(...ys), hi = Math.max(...ys), W = 560, H = 120;
  const pts = series.map((p, i) =>
    `${(i / (series.length - 1) * W).toFixed(1)},${(H - (p[1] - lo) / (hi - lo || 1) * H).toFixed(1)}`).join(" ");
  return `<svg viewBox="0 0 ${W} ${H}" class="spark" preserveAspectRatio="none">
            <polyline fill="none" stroke="var(--accent)" stroke-width="2" points="${pts}"/></svg>
          <div class="sparkax"><span>${series[0][0]} · ${fmt(lo)}</span><span>${series[series.length-1][0]} · ${fmt(hi)}</span></div>`;
}
function factorTable(factors) {
  if (!factors) return "";
  return "<table class='mini'>" + Object.entries(factors)
    .map(([k, v]) => `<tr><td>${k}</td><td>${typeof v === "number" ? fmt(v) : (Array.isArray(v) ? v.join(", ") : v)}</td></tr>`)
    .join("") + "</table>";
}
function backtestBadge(ratingKey) {
  if (!BACKTEST || !BACKTEST.ratings || !BACKTEST.ratings[ratingKey]) return "";
  const r = BACKTEST.ratings[ratingKey];
  const sig = r.fdr_significant ? "validated" : "not significant";
  return `<span class="badge ${r.fdr_significant ? "ok" : "warn"}" title="point-in-time backtest">
            backtest: IC ${fmt(r.mean_ic, 3)}, p ${fmt(r.p_value, 3)} — ${sig}</span>`;
}
async function openDetail(code) {
  const d = await j("/api/funds/" + code);
  const r = d.row || {};
  const ratingKey = SCREEN;
  let h = `<div class="modal-inner"><button class="x" onclick="closeDetail()">✕</button>
    <h2>${r.scheme_name || code}</h2>
    <div class="sub">${r.fund_house || ""} · ${r.category || ""}${r.sector ? " · " + r.sector : ""} ${backtestBadge(ratingKey)}</div>
    ${sparkline(d.nav)}
    <div class="ratings">
      <div><b>Short</b> ${r.short_label ?? "–"} (${fmt(r.short_score,0)})${factorTable(r.short_factors)}</div>
      <div><b>Long</b> ${r.long_label ?? "–"} (${fmt(r.long_score,0)})${factorTable(r.long_factors)}</div>
      ${r.sector_label ? `<div><b>Sector</b> ${r.sector_label} (${fmt(r.sector_score,0)})${factorTable(r.sector_factors)}</div>` : ""}
    </div>
    <div class="trailing">3m ${fmt(r.ret_3m_pct)}% · 6m ${fmt(r.ret_6m_pct)}% · 1y ${fmt(r.ret_1y_pct)}% ·
      3yCAGR ${fmt(r.cagr_3y_pct)}% · 5yCAGR ${fmt(r.cagr_5y_pct)}% · MDD ${fmt(r.max_drawdown_pct)}% ·
      vol ${fmt(r.vol_pct)}% · Sortino ${fmt(r.sortino)} · consistency ${fmt(r.rolling_1y_consistency_pct)}%</div>
  </div>`;
  const m = $("detail");
  m.innerHTML = h;
  m.style.display = "flex";
}
function closeDetail() { $("detail").style.display = "none"; }
window.closeDetail = closeDetail;

init().catch((e) => { $("summary").innerHTML = `<span class="err">Failed to load: ${e.message}</span>`; });
