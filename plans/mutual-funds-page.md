# Plan: Mutual Funds page (full parity with stocks, NAV-backed)

**Goal:** A `/funds` web page + `screener funds` CLI that rates Indian mutual funds for
**short-term**, **long-term**, and **sector-rotation** users, backed by historical NAV data,
with returns and filters. Ratings are backtest-validated, mirroring the equity pipeline.

**Decisions locked (2026-08-07):**
- **Data source:** AMFI + mfapi.in (free, no key). NAV history for all schemes + AMFI scheme-category classification.
- **Scope:** Full parity with stocks — ratings are validated by a point-in-time backtest, not a static screen.
- **Holdings:** dropped for v1 (later phase). Free sources don't provide reliable holdings.
- **Sector rotation without holdings:** done at the **fund-category level** (AMFI sectoral/thematic categories: Pharma, Banking & Financial Services, Technology, Infra, FMCG/Consumption, Energy, PSU…). Ranking those categories by relative NAV momentum *is* sector rotation.

**Reuse (do NOT rebuild):** FastAPI+static-HTML tab pattern (`screener/web/app.py`, `static/index.html`/`reco.html`, `plain.js`); provider abstraction (`screener/data/provider.py`, `providers.py`, copy shape of `yfinance_provider.py`); horizon-rating scaffolding (`screener/narrative/trend.py:53 trend_status`, `screener/narrative/rating.py:26 build_rating`, `:160 build_action`); sector logic (`screener/sector_intelligence.py`); point-in-time backtest (`screener/narrative/backtest.py` — `purge_and_split:453`, Fama-MacBeth `fm_stage_separation:541`, Newey-West, block-bootstrap); return math (`screener/core/portfolio.py` CAGR/annualization); CLI subcommand shape (`screener/cli.py:1096 cmd_microcaps`, `:1008 cmd_compounders`); config overlay (`config.yaml`, `screener/web/settings.py`).

**Global anti-pattern guards (apply in every phase):**
- ❌ No holdings/portfolio-composition endpoint on free sources — do not invent one.
- ❌ No API key, no AUM, no expense-ratio assumed from mfapi.in — only fields Phase 0 confirms exist.
- ❌ NAV is single-column daily — do NOT copy volume/ADTV/OHLC/liquidity filters from equities.
- ❌ Do not double-count dividends: rate **Direct-Growth** plans only (NAV already total-return).
- ❌ No lookahead: reuse the equity `as_of` gating discipline in the backtest.
- Use `uv run …` for all Python (repo rule).

---

## Screens & investor-driven filters (the product spec)

**Three separate screens**, each for a distinct investor. Not one page with a toggle.
Top-nav gets a **Funds** group with three tabs: **Short-term**, **Long-term**, **Sector rotation**.

**Dynamic-filter model (shared across all three):** the server returns a per-screen
**filter schema** and the UI renders itself from it — so filters always match live data and
each screen shows only the filters that make sense for it.
- `GET /api/funds/schema?screen={short|long|sector}` → `[{id, label, type, ...}]` where
  `type ∈ {range, multiselect, toggle, single-select, search}`; `range` carries data-derived
  `min`/`max`/`step`, `multiselect`/`single-select` carry data-derived `options`, each has a
  `default` and a one-line `help`. Result-count updates live as filters change.
- One filter engine in `funds.js` renders any schema; three thin HTML shells load it with a
  different `screen` id. **No per-screen hand-built forms.**

### Short-term screen — *tactical momentum investor*
Question they're answering: "What's moving now that I can ride for weeks–months, without buying a top?"
Default sort: 3-month return (desc). Rating shown: **short-term rating**.
Filters:
- **Category** (multiselect; equity-biased options).
- **Short-term rating** (multiselect buckets: Strong / Improving / Neutral / Weak).
- **3-month return ≥** (range, data-derived bounds).
- **6-month return ≥** (range).
- **Uptrend only** (toggle — NAV above its short MA / positive slope).
- **Max recent volatility** (range — cap the wild ones).
- **Max drawdown from recent peak** (range — exclude funds already rolling over).
- **Min track record** (range, default ≥ 1y — momentum needs history).
- **Fund house** (multiselect). **Search by name.**

### Long-term screen — *core / wealth investor*
Question: "What can I hold for years — good compounding, consistent, survives drawdowns?"
Default sort: 5-year CAGR (desc). Rating shown: **long-term rating**.
Filters:
- **Category** (multiselect; core-biased: large/flexi/index/ELSS + mid/small for aggressive).
- **Long-term rating** (multiselect buckets).
- **5-year CAGR ≥** (range) and **3-year CAGR ≥** (range).
- **Rolling-return consistency ≥** (range — % of 1y rolling windows that were positive).
- **Max drawdown ≤** (range — downside protection).
- **Sortino ≥** (range — risk-adjusted return).
- **Min track record** (range, default ≥ 3y — higher than short-term).
- **Fund house** (multiselect). **Search by name.**

### Sector-rotation screen — *rotator* (two-level)
Question: "Which themes are leading now, and what's the best fund to express that?"
- **Level 1 — sector leaderboard:** AMFI sectoral/thematic categories ranked by relative
  momentum; columns: sector, 1m/3m/6m momentum, relative strength vs Nifty benchmark,
  trend (accelerating/decelerating), rank change.
  Filters: **Momentum lookback** (single-select 1m/3m/6m — drives the ranking),
  **Leaders only / Top-N sectors** (range, default 5), **Outperforming market only** (toggle,
  relative strength vs benchmark > 0), **Accelerating only** (toggle).
- **Level 2 — drill into a sector:** funds within it ranked by short-term rating; inherits
  **Min track record**, **Fund house**, **Search**.

**Anti-pattern guard (filters):** filter bounds/options are **data-derived server-side**, never
hardcoded; do not expose AUM/expense/volume/ADTV filters (not available / not applicable).

---

## Phase 0 — Data-source contract (documentation discovery)

**What to do:** Confirm, by actually fetching, the exact shape of the two free sources and write a one-page contract. Do NOT code the provider yet.

1. `AMFI NAVAll.txt` — `https://www.amfiindia.com/spages/NAVAll.txt`. Pipe-delimited, grouped by AMC then **Scheme Category** header lines. Columns: `Scheme Code;ISIN Div Payout/Growth;ISIN Div Reinvest;Scheme Name;NAV;Date`. This is the authoritative source of **all schemes + their AMFI category** (needed for sector rotation and filters).
2. `mfapi.in`:
   - List: `GET https://api.mfapi.in/mf` → `[{schemeCode, schemeName}]`.
   - History: `GET https://api.mfapi.in/mf/{schemeCode}` → `{meta:{fund_house, scheme_type, scheme_category, scheme_name}, data:[{date:"dd-mm-yyyy", nav:"..."}]}` (full history, newest-first).

**Verification checklist:**
- [ ] `uv run python -c` fetch of NAVAll.txt: parse ≥1 category header + ≥1 fund row; print category set (confirm sectoral/thematic categories exist).
- [ ] Fetch one known Direct-Growth scheme from mfapi.in: assert `data` length > 1000, `meta.scheme_category` present, dates parseable.
- [ ] Confirm **no** holdings/AUM/expense field appears in either payload (documents the drop).
- [ ] Write `plans/mf-data-contract.md`: Allowed fields per source + the exact category strings for equity/sectoral/thematic.

**Anti-pattern guard:** cite only fields observed in the live payloads — no "should-exist" fields.

---

## Phase 1 — AMFI/mfapi provider

**What to implement (copy the shape of `screener/data/yfinance_provider.py` + protocol in `provider.py`):** new `screener/data/amfi_provider.py`.
- `list_schemes()` → DataFrame of `{scheme_code, scheme_name, fund_house, asset_class, category, sub_category, plan(Direct/Regular), option(Growth/IDCW)}`. Source: AMFI NAVAll.txt for categories; filter to **Direct-Growth** for ratings.
- `get_nav_history(scheme_code)` → date-indexed `Series` of NAV (single column; analogous to `get_ohlcv` but 1-D). Source: mfapi.in `/mf/{code}`, parse `dd-mm-yyyy`, sort ascending.
- `classify_category(scheme_name, amfi_category)` → `(asset_class, category, sector_or_none)`; sector derived from category + name keywords (Pharma/Banking/Technology/Infra/FMCG/Energy/PSU/Consumption).
- Caching mirroring `data.cache_ttl_hours` (NAV updates once EOD → 12h TTL is fine); disk cache under the same cache dir convention as existing providers; `--refresh` respected.

**Doc references:** `screener/data/provider.py` (protocol), `screener/data/yfinance_provider.py` (cache + fetch pattern to copy), `plans/mf-data-contract.md`.

**Verification checklist:**
- [ ] `test_amfi_provider.py`: fetch one scheme → NAV series is monotonic-date, ascending, len>1000, dtype float.
- [ ] `list_schemes()` returns >5000 rows, includes ≥1 sectoral/thematic category.
- [ ] Second call within TTL hits cache (no network).

**Anti-pattern guard:** don't reuse the OHLCV column names; NAV series has one value column.

---

## Phase 2 — MF returns & metrics engine

**What to implement:** `screener/mf/metrics.py` — pure functions on a NAV `Series`.
- Trailing returns: 1m, 3m, 6m, 1y, 3y-CAGR, 5y-CAGR (reuse annualization/CAGR logic style from `screener/core/portfolio.py`).
- Rolling returns (e.g. 1y rolling window) → consistency stats (% positive, worst).
- Risk: annualized volatility, max drawdown, Sortino, Sharpe (rf from config, default 0).

**Doc references:** `screener/core/portfolio.py:34 xirr`/CAGR patterns; existing metric naming in `screener/backtest/engine.py` (CAGR, Sharpe, Sortino, Calmar, max drawdown) to keep labels consistent for parity.

**Verification checklist:**
- [ ] `test_mf_metrics.py`: synthetic NAV growing at fixed 12%/yr → assert 1y return ≈ 12%, 3y-CAGR ≈ 12%, max drawdown ≈ 0.
- [ ] Synthetic NAV with a known 20% dip → assert max drawdown ≈ 20%.

---

## Phase 3 — Three horizon ratings

**What to implement:** `screener/mf/rating.py`, mirroring the label scheme of `screener/narrative/rating.py:26 build_rating` and the `{short_term, long_term}` structure of `screener/narrative/trend.py:53 trend_status`.
- `short_term_rating(nav)` → momentum-weighted (3m/6m return + short trend of NAV). Analogue of momentum strategy (20–30 session horizon).
- `long_term_rating(nav)` → risk-adjusted multi-year (3y/5y CAGR, rolling-return consistency, Sortino, drawdown). Analogue of compounder "multi-year".
- `sector_rotation_rating(fund, panel)` → cross-sectional rank of the fund's **category** by relative momentum across all sectoral/thematic categories (mirror `screener/sector_intelligence.py`). Emits which sectors are leading + the fund's rank within its category.
- Each returns: labelled rating (reuse `build_rating` label vocabulary), numeric score, and a **factor breakdown** dict (parity with equity factor breakdowns).

**Doc references:** `screener/narrative/rating.py:26,160`; `screener/narrative/trend.py:53`; `screener/sector_intelligence.py`; `screener/mf/metrics.py` (Phase 2).

**Verification checklist:**
- [ ] `test_mf_rating.py`: monotonicity — higher momentum → not-worse short-term label; higher risk-adj → not-worse long-term label.
- [ ] Sector rotation: given a synthetic panel where category A dominates, A ranks top.
- [ ] Factor breakdown keys present and sum-consistent with the numeric score.

---

## Phase 4 — Backtest validation (the "full parity" gate)

**What to implement:** `screener/mf/backtest.py`, mirroring the point-in-time method of `screener/narrative/backtest.py`. Validates that each of the 3 ratings predicts **forward NAV return** cross-sectionally.
- Build a point-in-time panel: at each rebalance date, compute each rating from data **as of that date only** (reuse the equity `as_of` discipline; no lookahead).
- Compute Information Coefficient (rank corr of rating vs forward h-period return) per date; aggregate via Fama-MacBeth / Newey-West t-stat (reuse helpers in `narrative/backtest.py`).
- Block-bootstrap / FDR p-values (reuse `purge_and_split:453` and bootstrap helpers).
- Horizons: short rating validated on ~1–3m forward, long on ~1y forward, sector on category-level forward.
- Writes `mf_backtest.json` (parity with `narrative_backtest.json`).

**Doc references:** `screener/narrative/backtest.py` (`build_dataset:104`, `purge_and_split:453`, `fm_stage_separation:541`, Newey-West, block-bootstrap); equity `as_of` resolution pattern (`screener/pipeline.py::_resolve_as_of`).

**Verification checklist:**
- [ ] `uv run python -m screener funds-backtest` (or module entry) runs end-to-end on real NAV panel, writes `mf_backtest.json` with IC, t-stat, p-value per rating.
- [ ] Leakage assert: shifting labels forward by one period destroys IC (proves no lookahead).
- [ ] `test_mf_backtest.py`: on synthetic data where rating == forward return, IC ≈ 1.

**Anti-pattern guard:** every rating in the backtest must be computed from an as-of slice; no full-history stats leaking into a historical rating.

---

## Phase 5 — CLI command `screener funds`

**What to implement:** add `cmd_funds` in `screener/cli.py`, copying the subcommand wiring of `:1096 cmd_microcaps` / `:1008 cmd_compounders`. CLI mirrors the three screens.
- Flags: `--screen short|long|sector` (default long), plus the screen's filters as flags (`--category`, `--fund-house`, `--min-age-years`, `--min-3y-cagr`, `--max-drawdown`, `--min-3m-return`, `--uptrend-only`, `--lookback`, `--top-sectors`, …), `--top N`, `--refresh`.
- Output: ranked table of Direct-Growth funds → rating label + score + trailing returns + factor breakdown, filtered/sorted per screen. `--screen sector` prints the sector leaderboard, then top funds per leading sector.

**Verification checklist:**
- [ ] `uv run python -m screener funds --screen long --min-3y-cagr 12 --top 20` prints a ranked table.
- [ ] `uv run python -m screener funds --screen short --uptrend-only` filters correctly.
- [ ] `uv run python -m screener funds --screen sector --lookback 3m` prints leading sectors + top funds within them.

---

## Phase 6 — Web: three screens + shared filter engine

**What to implement:** three screens driven by one schema-based filter engine (see "Screens & investor-driven filters" above). Copy the `/reco` tab + `/api/*` handler pattern.

**Routes + API in `screener/web/app.py`** (mirror the `/reco` route + `:694`/`:765` handlers):
- `GET /funds/short`, `GET /funds/long`, `GET /funds/sector` → serve the three thin HTML shells.
- `GET /api/funds/schema?screen={short|long|sector}` → the **filter schema** (filter list with data-derived bounds/options/defaults + sort options). This is what makes filters dynamic.
- `GET /api/funds?screen=...&<filter params>` → filtered+ranked list (ratings + trailing returns + factor breakdown) + a total-count for live result counts.
- `GET /api/funds/sectors?lookback=...&...` → sector leaderboard for the rotation screen (level 1).
- `GET /api/funds/{scheme_code}` → detail (NAV time-series for chart, trailing returns, rating breakdown, sector context).
- `GET /api/funds/backtest` → serve `mf_backtest.json`.

**Static shells** (`screener/web/static/funds_short.html`, `funds_long.html`, `funds_sector.html`) — thin: copy structure/nav from `index.html`/`reco.html`, each sets a `screen` id and loads `funds.js`. Add the **Funds** group (Short-term / Long-term / Sector rotation) to the top-nav (`index.html:97-99`).

**One filter engine** (`screener/web/static/funds.js`, served like `plain.js` at `app.py:617`):
- On load: `GET /api/funds/schema?screen=<id>` → render filter controls generically (range sliders, multiselects, toggles, single-select, search) from the schema; wire live result-count.
- On filter change: `GET /api/funds?...` → re-render a sortable ratings table (reuse `th.sortable` from `index.html:60`).
- Sector screen additionally renders the **leaderboard** (from `/api/funds/sectors`) with drill-down to the fund list for a clicked sector.
- Fund detail view: NAV chart + trailing returns + rating factor breakdown + a **"backtest-validated (IC / p-value)"** badge sourced from `/api/funds/backtest`.

**Doc references:** `screener/web/app.py:202 create_app`, `:617` static serving, `:694`/`:765` handler patterns; `screener/web/static/index.html` (sortable tables `:60`, nav `:97-99`), `reco.html` (second-page pattern), `plain.js`.

**Verification checklist:**
- [ ] Top-nav shows Screener / Reco / **Funds → Short-term / Long-term / Sector rotation**.
- [ ] Each screen fetches its schema and renders **different** filters (short shows momentum/uptrend; long shows CAGR/drawdown/consistency; sector shows lookback/top-N/RS).
- [ ] Range-slider bounds match live data (dynamic); changing a filter updates the list and the result count.
- [ ] Sector screen: leaderboard renders; clicking a sector drills into its funds.
- [ ] Click any fund → NAV chart + trailing returns + rating breakdown + validation badge.

---

## Phase 7 — Final verification (parity + anti-pattern sweep)

- [ ] `uv run pytest` — full suite green (new `test_amfi_provider / test_mf_metrics / test_mf_rating / test_mf_backtest` included).
- [ ] Anti-pattern grep: no `volume`/`adtv`/`ohlc`/holdings/AUM/expense assumptions in `screener/mf/` or `amfi_provider.py`; ratings use Direct-Growth only.
- [ ] `mf_backtest.json` present with IC + p-values for all 3 ratings; leakage test passes.
- [ ] All three screens load; each renders its own investor-appropriate filters from the schema; filters change results and counts live.
- [ ] Sector leaderboard + drill-down works; any fund detail shows returns + validated rating.
- [ ] Parity checklist vs stocks: **3 separate screens** (short/long/sector) ✅, historical data ✅, 3 horizon ratings ✅, returns ✅, **dynamic investor-driven filters** ✅, backtest-validated ✅, holdings ⛔ (deferred — documented).

---

## Deferred (explicitly out of v1)
- **Holdings & portfolio composition** — needs a monthly-disclosure or paid source; own future phase.
- **MF positions tracking** in `positions.yaml` (buy/track owned funds + XIRR) — natural follow-on reusing `core/portfolio.py`.
- AUM / expense-ratio filters — not in free sources.
