# Plan 12 — Micro-Cap Screen with Dual-Horizon Investor Lenses

Feature: a micro-cap analysis surface that evaluates NSE micro-cap stocks from a
**short-term (trading)** and a **long-term (investing)** perspective, through twelve
lenses: capital, liquidity, market trend, index performance, stage investing,
technical fundamentals, and six investor personas — Rakesh Jhunjhunwala,
Warren Buffett, Ashish Kacholia, **Sanjay Bakshi (given specific depth)**,
Joel Greenblatt, Ian Cassel.

Each phase below is self-contained and executable in a fresh chat context.
Every task is framed as **copy an existing, cited pattern** — never "migrate" or
"invent". File:line references were verified by documentation-discovery agents
on 2026-08-06 and **re-verified 2026-08-06 against commit `05cca26`** (the Nifty
Total Market universe switch). Section 0.1 was rewritten in that re-validation;
drifted line numbers throughout were corrected. See §0.5 for the delta log.

---

## Phase 0 — Consolidated Documentation Discovery (DONE — findings below)

### 0.1 Architectural decision (binding for all phases) — REVISED 2026-08-06

Micro-caps remain an **out-of-band screen**, not a `Strategy` in `run_scan`. The
decision is unchanged; the *reasoning* changed materially at commit `05cca26`.

**What changed.** The scan universe is no longer Nifty 500. `screener/data/universe.py:18`
now holds `NSE_UNIVERSE_URL` → `ind_niftytotalmarket_list.csv`, bundled snapshot
`data/niftytotalmarket_snapshot.csv`, labelled `universe.index_name: "NIFTY TOTAL MARKET"`
(`config.yaml:246`). NIFTY Total Market = NIFTY 500 + NIFTY Microcap 250. Verified
by set-diff of the two committed snapshots: 752 rows vs 499, **255 symbols present in
Total Market and absent from the old Nifty 500 list** (`AARTIDRUGS`, `AEQUS`, `ALKYLAMINE`, …).

**So the old premise "true micro-caps are not in the symbol list at all" is now false.**
Three consequences, all verified in the tree:

1. **Micro-caps are already inside the RS percentile cohort.** `run_scan` builds
   `features_by_symbol` from every symbol surviving data-quality + staleness
   (`pipeline.py:203-246, 460-462`), and the RS cohort is `len(features_by_symbol)`
   (`pipeline.py:487-498`). The tradability gate runs *later*, inside the strategy
   (`strategies/momentum.py:38-45`). Net: micro-caps now **set the RS percentile
   curve for every large cap** but can never be picked themselves.
2. **They still cannot be picked.** `config.yaml:245-251` floors (`min_price: 100.0`,
   `min_adtv_crore: 20.0`, `max_circuit_days: 3`) reject most of the Microcap 250 at
   `momentum.py:38-45`. A micro-cap screen inside `run_scan` would have to bypass the
   universe floors that every other strategy shares — a cross-cutting change, not an
   additive one.
3. **A micro-cap score needs its own cohort anyway.** Ranking a micro-cap's RS or
   valuation against a 750-name mixed-cap cohort is the exact corruption the original
   argument named; it has simply moved from "impossible" to "already happening for RS".
   The out-of-band screen keeps the micro-cap cohort separate by construction.

**Free win from the switch.** Cap tier no longer has to rest on yfinance's `market_cap`
(one raw field, unit unverified). **Index membership is now available offline**: a symbol
in the Microcap 250 list is a micro-cap by NSE's own semi-annual ranking. Phase 1 makes
membership the primary basis and `market_cap` the secondary/corroborating one.

**Not in scope of this plan (flagged, not fixed).** Consequence (1) is a pre-existing
behaviour change introduced by `05cca26`, not by this feature: the main scan's RS
percentiles shifted when the cohort grew from ~500 to ~750 including micro-caps.
`_warn_on_cohort_change` (`pipeline.py:117-140`) will have logged it once. Whether the
main scan *should* exclude sub-floor names from the RS cohort is a separate decision —
raise it, do not fix it here (CLAUDE.md §3).

**Precedent to copy** (unchanged): "own universe + shared CLI/web function + deep
fetches on a shortlist only" is the compounder screen:
`screener/strategies/compounder.py:141-149` `screen_compounders(provider, cfg, symbols=None, years=5.0)`,
CLI `screener/cli.py:860-871` + parser `:1283-1290`,
endpoints `screener/web/app.py:617-631`, background worker `:343-361`,
`StateOut` field `:126`.

### 0.2 Allowed APIs (the ONLY building blocks; all verified to exist)

**Data / universe**
- `load_constituents(refresh)` — `screener/data/universe.py:54` (pattern to copy for a micro-cap loader;
  URL const `:18`, snapshot const `:21`, enrichment `:28-51`, filters `:87-89`)
- `load_constituents_asof(date, refresh) -> (df, survivorship_biased)` — `universe.py:101`;
  CLI wrapper `_universe_asof(cfg, years)` — `screener/cli.py:22` (this, not `load_constituents`,
  is what `screen_compounders` actually calls — see `compounder.py:151`)
- `passes_tradability(ohlcv, min_price, min_adtv_crore, max_circuit_days) -> (bool, reason)` — `universe.py:124`
- `MarketDataProvider.get_ohlcv/get_benchmark_ohlcv/get_fundamentals` — `screener/data/provider.py:32-43`;
  base `get_index_ohlcv(ticker, lookback_days) -> DataFrame | None` — `provider.py:134`
- `get_index_ohlcv(ticker, lookback_days)` — `screener/data/yfinance_provider.py:122-150`
- `_FUNDAMENTAL_FIELDS` src→dst map — `yfinance_provider.py:24-39`; `market_cap` already
  fetched at `:35`, lands in `features["fundamentals_raw"]` (`screener/core/features.py:240`,
  empty-dict fallback `:256`) — consumed by nothing yet
- `build_provider_stack(cfg)` — `screener/data/providers.py:103`; capability sets `providers.py:23-70`
- Delivery %: `NSEProvider.get_delivery_data(symbol)` — `screener/data/nse_provider.py:58`
- Promoter/pledge (manual CSV, dormant until provided): `load_shareholding` — `screener/shareholding.py:38`; `pledge_veto(row, threshold_pct=20.0)` — `:58`
  (already wired into `run_scan` — see `tests/test_pledge_veto_wiring.py`; the micro-cap
  screen must not duplicate that wiring, only reuse the helper)

**Fundamentals / valuation**
- `fundamental_score(fund, industry, cfg)` — `screener/fundamentals/engine.py:33`
- `quarterly_earnings_summary` `:136`, `earnings_surprise` `:240`, `corrected_eps_growth` `:326`
- `compute_derived_fundamentals(provider, symbol, qf=None)` — `screener/fundamentals/derived.py:211`
  (third param added since first discovery — pass the already-fetched quarterly frame to
  avoid a second fetch) → keys `revenue_margin_trend, ocf_pat_ratio, roce, net_debt_trend,
  interest_coverage, coverage_pct`; components `revenue_margin_trend:86`, `ocf_pat_ratio:114`,
  `roce:135`, `net_debt_trend:160`, `interest_coverage:179`, `fundamental_coverage_pct:198`
- `pe_percentile` — `screener/fundamentals/valuation.py:33`; `peg_ratio` `:67`; `implied_exit_pe` `:58`; `pe_vs_sector_median` `:77`
- `quality_durability_score` — `screener/strategies/compounder.py:31`; `durability_score` `:127`; `ocf_pat_check` `:232`

**Technicals / stage / regime**
- `compute_snapshot(df, benchmark, cfg)` — `screener/indicators/engine.py:225` (incl. `adtv_crore` `:262`, `rs_{p}d`, `rel_volume` `:252`)
- `classify_stage(df, snapshot, cfg)` — `screener/stage.py:158`; `classify_maturity` `:98`; `STAGE_PLAYBOOK` `:37-89`
- `stage_health(stage, snapshot, leg, history, cfg)` — `screener/narrative/stage_health.py:29`
- `assess_regime(benchmark, cfg, breadth_pct=None)` — `screener/regime.py:29` (7-class engine behind it: `screener/core/regime_engine.py:40` `class MarketRegimeEngine`)
- `composite_score(df, snapshot, fund, industry, cfg, ...)` — `screener/scoring/scorer.py:227`

**Decision / sizing / honesty**
- Pure decision-module pattern: `screener/recoanalyzer/decision.py` in full —
  `_decision_cfg` `:84`, `_redistribute(weights, present)` `:114` (missing components lose
  their vote; NEVER neutral-50 fill), score fns returning `(score, basis, reasons)` `:202`
  (`conviction_score`) and `:286` (`timing_score`), flat ordered call ladder `resolve_call`
  `:363-509` closing with `assert out["call_headline"]`; blocking-veto split `_blocking_vetoes` `:342`
- `horizon_class(rec_type, effective_horizon_days, cfg)` — `decision.py:88`;
  `_horizon_weights` `:108`; horizon weight flip `config.yaml:153-158`
  (`long_weights` `:153`, `short_weights` `:156`)
- `size_for_call(call, hclass, current_price, stop, cfg)` — `decision.py:528`; `capital_for_call` `:510`;
  underlying `screener/core/risk.py::size_position` / `_capital_for_book`
- Named-check tables with weights/labels + largest-remainder share apportionment:
  `screener/narrative/evidence.py` — `BULLISH_CHECKS` `:27`, `BEARISH_CHECKS` `:50`,
  `CHECK_WEIGHTS` `:73`, `_CHECK_LABELS` `:90`, `_effective_check_weights` `:156`,
  `_run_checks` `:174`, `_attach_shares` `:213`
- `honest_scale(fraction, lo=5.0, hi=95.0)` — `screener/core/utils.py:9`; `clamp` `:5`; `grade` `:28`

**Surfaces**
- CLI command idiom: handler + `sub.add_parser` + `set_defaults(func=...)` — `screener/cli.py:860-871`, `:1283-1290`, dispatch `:1336`
- Fire-and-forget endpoint (lock + `threading.Event` + daemon thread): `screener/web/app.py:617-631` + worker `:343-361`
- `StateOut` — `app.py:102-126` (`compounders: dict | None = None` is the last field, `:126`);
  state writer pattern `screener/web/state.py:257` `set_compounders`
- UI panel: CSS-in-`<style>` + empty div + `render*()` template strings —
  `screener/web/static/index.html:891` (`renderStage`), its mount div `#stage` `:235`,
  nav `:85`, thesis card `:1009-1027`, `UNVALIDATED` badge `:806`;
  glossary `plain.js` — `GLOSSARY` `:6`, `call` verb block `:14-25`
- New index ticker slot: `screener/sector_intelligence.py:56` `SECTOR_INDEX_TICKERS`
  (a **dict**, not a tuple; `WINDOWS: tuple[int, ...] = (21, 63, 126)` `:68`;
  docstring `:32-38` mandates live verification + never-fatal fetch)

### 0.3 Anti-patterns (verified NOT to exist — do not invent)

- **No `Lens`/`Persona` abstraction exists.** The "Jhunjhunwala lens" is inline heuristics
  (`decision.py:88`, `:342`, `:202`). New lenses are named pure functions + weight tables,
  not a class hierarchy.
- **No cap-tier CODE exists** — but cap-tier DATA now partly does (revised 2026-08-06):
  there is still no micro/small/mid/large classifier and no NIFTY MIDCAP/SMALLCAP/MICROCAP
  *index price* fetch, and no shares outstanding / free float / book value / P/B fields
  (zero grep hits). Market cap remains one raw yfinance field, unit unverified.
  **However** `data/niftytotalmarket_snapshot.csv` (752 rows) now bundles the Microcap 250
  as a subset, so index *membership* is derivable offline. Use membership as the primary
  cap-tier basis (Phase 1), `market_cap` as corroboration only.
- **No EV/EBIT**: `enterpriseValue` is not fetched. A literal Greenblatt Magic Formula
  (EBIT/EV) is impossible without adding fields; use the sanctioned proxies (Phase 2).
- **No impact-cost / bid-ask / depth data.** Liquidity = `adtv_crore` + delivery %.
- **No consensus estimates, no point-in-time EPS** (`valuation.py:7-17`), so any lens
  backtest through `simulate_strategy` is point-in-time-dirty — lens scores ship
  **NOT CALIBRATED** (copy the docstring convention at `decision.py:1-40` and
  `config.yaml:126` `calibrated: false`).
- **Fetching is sequential, unbatched, unthrottled** (`pipeline.py:208-246`; `pause_s`
  dead because `providers.py:28-32` never passes it). Deep fundamentals fetches must be
  shortlist-only (convention documented at `screener/recoanalyzer/engine.py:123-128`, `README.md:94`).
- `Strategy.optional_features` is declared but never consumed; `run_scan` never calls
  `feature_status` — irrelevant here since we are not writing a `Strategy`.
- Known pre-existing inconsistency (do NOT fix in this plan, just don't copy it):
  `swing.py:17-19` says swing stays disabled but `config.yaml:46` has `enabled: true`.

### 0.4 Lens → data mapping (what each lens can honestly compute)

| Lens | Horizon | Inputs that exist | Missing (report honestly) |
|---|---|---|---|
| Capital | both | `size_position`/`_capital_for_book`; ROCE (`derived.py:135`) | — |
| Liquidity | both (sign flips) | `adtv_crore`, `rel_volume`, delivery %; short-term: low ADTV = risk; long-term (Cassel): illiquidity = potential edge, sized down | impact cost, spread, float |
| Market trend | short | `assess_regime` output (`trend_regime`, `vol_regime`, breadth) | — |
| Index performance | both | micro-cap index vs `^NSEI` RS via `get_index_ohlcv` (new ticker, Phase 1) | index membership per symbol |
| Stage investing | short-led | `classify_stage`, `classify_maturity`, `stage_health` | — |
| Technical fundamentals | short | `composite_score` components (trend/momentum/volume/RS) | — |
| Jhunjhunwala | long | conviction machinery: `quality_durability_score`, valuation discipline (`decision.py:131` — target beyond own history), position conviction | — |
| Buffett | long | ROE (`fund["roe"]`), debt (`debt_to_equity_pct`), OCF/PAT (`derived.py:114`), margin stability (`revenue_margin_trend`), durability (`compounder.py:127`) | owner earnings, moat text |
| Kacholia | long | revenue growth + acceleration (`revenue_margin_trend`), earnings surprise (`engine.py:240`), `institutional_holding` level/rise, small size (market_cap) | his actual holdings feed |
| **Bakshi (specific)** | long | torpedo-avoidance vetoes: `pledge_veto`, `interest_coverage`, `net_debt_trend`, `ocf_pat_ratio` (earnings quality); quality-at-reasonable-price: `peg_ratio`, `pe_percentile`, ROCE consistency | forensic accounting, related-party data |
| Greenblatt | long | Magic-Formula **proxy**: rank by `roce()` + earnings yield proxy `1/pe` | true EBIT/EV (no enterprise value) |
| Cassel | long | cap tier == micro (index membership, Phase 1), promoter % (manual CSV), ADTV-aware sizing, multi-year revenue trend | float, insider buys, mgmt quality |

### 0.5 Re-validation delta log (2026-08-06, against `05cca26`)

Everything in §0.2 was re-checked symbol-by-symbol. Findings:

**Structural (changes plan content, not just a number)**
- `NSE_NIFTY500_URL` → `NSE_UNIVERSE_URL`, Nifty 500 → Nifty Total Market (~750,
  includes Microcap 250). §0.1 rewritten; Phase 1 items 1–2 rewritten.
- `data/nifty500_snapshot.csv` still exists but is now **orphaned** — no code reads it
  (`load_constituents` reads `niftytotalmarket_snapshot.csv`). Pre-existing dead file:
  flag, do not delete (CLAUDE.md §3). Do not build the micro-cap loader on top of it.
- ~~`README.md` still says "Nifty 500" in four places~~ — **FIXED 2026-08-06** ahead of
  this plan, as an authorised standalone doc correction: `:3` (tagline), `:40` (data-source
  table, which also named the orphaned `data/nifty500_snapshot.csv` as the fallback),
  `:94` (universe paragraph), `:221` (survivorship caveat). Phase 5's README section can
  now assume the universe is documented correctly.
- `compute_derived_fundamentals` gained a third param `qf=None`.
- `_FUNDAMENTAL_FIELDS` gained `dividendYield → dividend_yield`. Still no
  `enterpriseValue`, still no shares-outstanding — Greenblatt stays a proxy.
- `screen_compounders` sources its universe via `cli._universe_asof`, not
  `load_constituents` directly. Phase 3 step (a) updated to match.

**Line-number drift only (corrected in place)**

| Citation | Was | Now |
|---|---|---|
| `universe.py` `load_constituents` | :50 | :54 |
| `universe.py` `passes_tradability` | :120 | :124 |
| `universe.py` `_enrich_with_financedatabase` | :24-47 | :28-51 |
| `universe.py` EQ/DUMMY/ISIN filters | :83-85 | :87-89 |
| `core/features.py` `fundamentals_raw` | :228,240 | :240,256 |
| `core/regime_engine.py` engine class | :44 | :40 |
| `decision.py` module docstring | :1-34 | :1-40 |
| `decision.py` `resolve_call` ladder | :405-499 / :501 | :363-509 |
| `config.yaml` `calibrated: false` | :127 | :126 |
| `app.py` `StateOut.compounders` | :127 | :126 |
| `plain.js` `call` glossary block | :13-25 | :14-25 |
| `test_recoanalyzer.py` purity test | :881 | :913 |
| `test_index_html_css.py` `len(calls) == 11` | :106 | :114 (test fn at :106) |

**Verified unchanged** (no edit needed): `compounder.py:31,127,141,232`;
`decision.py:43,84,88,114,131,202,286,342,363,510,528`; `evidence.py:27,73,90,213`;
`sector_intelligence.py:56,68` + docstring `:32-38`; `stage.py:37,98,158`;
`stage_health.py:29`; `regime.py:29`; `shareholding.py:38,58`;
`valuation.py:33,58,67,77`; `fundamentals/engine.py:33,136,240,326`;
`indicators/engine.py:225,252,262`; `scorer.py:227`; `provider.py:32-43`;
`yfinance_provider.py:24-39,35,122-150`; `providers.py:103`; `nse_provider.py:58`;
`core/utils.py:5,9,28`; `cli.py:860,1283-1290,1336`; `app.py:343-361,617-631,991-1002`;
`state.py:257`; `index.html:85,806,891,1009-1027`; `momentum.py:38-52`;
`swing.py:17-19` vs `config.yaml:46` (inconsistency still present, still do not fix);
`config.yaml:245-251` universe floors.

**Test-file corrections**: there is no `tests/test_web_app.py` — the web tests live in
`tests/test_web.py` and `tests/test_web_state.py`. `tests/conftest.py` confirms
`make_healthy_uptrend:186` and `make_bull_benchmark:181`. `tests/test_platform.py`
`StubProvider` confirmed. `tests/test_pledge_veto_wiring.py` and
`tests/test_cli_universe_asof.py` exist and constrain Phases 1 and 3.

---

## Phase 1 — Data foundations: micro-cap universe, cap classification, cap-tier index

### What to implement

1. **`load_microcap_constituents(refresh: bool = True) -> pd.DataFrame`** in
   `screener/data/universe.py`. Copy `load_constituents` at `universe.py:54-95`
   verbatim, changing only: the URL constant (new `NSE_MICROCAP250_URL` next to
   `universe.py:18` — expected shape `https://archives.nseindia.com/content/indices/ind_niftymicrocap250_list.csv`,
   **must be live-verified first**, see checklist), the snapshot fallback constant
   (`data/microcap250_snapshot.csv`, same 5-column header as
   `data/niftytotalmarket_snapshot.csv`: `Company Name,Industry,Symbol,Series,ISIN Code`),
   and the log messages. Keep the `series == "EQ"` / `DUMMY*` / `INE*` filters
   (`universe.py:87-89`) and the best-effort `_enrich_with_financedatabase` call
   (`:28-51`) unchanged. Commit the snapshot CSV fetched during implementation.
   **Do not** source the list from `data/nifty500_snapshot.csv` — that file is orphaned
   (§0.5) and will drift silently with no code path exercising it.
2. **Cap classification, membership-first** (REVISED — the Total Market switch makes
   this materially more honest than the original market-cap-only design):
   - **`microcap_membership(refresh: bool = True) -> frozenset[str]`** in
     `screener/microcap/engine.py` (module created here, filled in Phase 3): the symbol
     set from item 1, memoised per run. This is NSE's own semi-annual cap ranking —
     authoritative, offline-capable, and free of the yfinance unit question.
   - **`classify_cap_tier(symbol: str, market_cap: float | None, membership: frozenset[str], cfg) -> dict`**.
     Pure function. Returns
     `{"tier": "micro"|"small"|"mid_or_larger"|None, "basis": "index_membership"|"market_cap"|None,
       "market_cap_crore": float|None, "agrees": bool|None, "note": str|None}`.
     Resolution order:
     1. `symbol in membership` → `tier="micro"`, `basis="index_membership"`.
     2. else if `market_cap` present → threshold classify (see 4), `basis="market_cap"`.
     3. else → `tier=None`, `basis=None`, explicit note. **Never guess a tier.**
     When both are available, set `agrees` to whether they concur and put the
     disagreement in `note` — a membership micro-cap whose yfinance cap says otherwise is
     a data-quality signal worth surfacing, not something to silently reconcile.
     Copy the missing-data honesty style of `derived.py:198-208` coverage reporting.
   - Rationale for keeping the market-cap path at all: the Microcap 250 is a fixed-size
     index, so a genuinely tiny name outside it still needs a tier, and Cassel's lens
     wants sub-index-floor names. Membership is the floor, not the ceiling.
3. **Micro-cap index RS.** Add one module-level constant
   `MICROCAP_INDEX_TICKERS: tuple[str, ...]` in `screener/microcap/engine.py`,
   copying the shape and the docstring discipline of
   `screener/sector_intelligence.py:56-68` (docstring `:32-38`: tickers must be
   live-verified; a 404 must degrade, never raise). Candidate Yahoo tickers to
   verify live: `NIFTY_MICROCAP250.NS`, `^CNXSC` (smallcap) as fallback tier signal.
   Fetch through the existing `provider.get_index_ohlcv(ticker, lookback_days)`
   (`yfinance_provider.py:122-150`) — no new provider method. Compute index-vs-benchmark
   RS over the existing windows tuple `(21, 63, 126)` (`sector_intelligence.py:68`).
4. **Config block.** Add a `microcap:` top-level section to `config.yaml`, copying the
   commented-thresholds style of `reco_analyzer.decision` (`config.yaml:125-172`),
   including a literal `calibrated: false`. Keys:
   `enabled: true`, `universe_source: "niftymicrocap250"`,
   `micro_cap_max_crore` / `small_cap_max_crore` (document that these follow the
   AMFI convention of ranking but are static thresholds here, used only as the FALLBACK
   basis when index membership is unavailable — state the chosen numbers in a comment
   with their why), `min_price: 10.0`, `min_adtv_crore: 0.5`
   (comment: deliberately far below `universe.min_adtv_crore: 20.0` at `config.yaml:249`;
   precedent for a deliberately-lower second floor is `reco_analyzer.decision.min_adtv_crore: 1.0`
   at `config.yaml:145-149`), `max_circuit_days: 3`, `shortlist_size: 25`
   (deep-fundamentals cap), `lookback_days`, plus `short_weights` / `long_weights`
   placeholders consumed in Phase 2.

### Documentation references
- Universe loader pattern: `screener/data/universe.py:18-25, 54-95`
- Snapshot header: `data/niftytotalmarket_snapshot.csv` row 1
- Index-ticker verification discipline: `screener/sector_intelligence.py:32-38, 56-68`
- Config comment style: `config.yaml:125-172`
- market_cap field: `screener/data/yfinance_provider.py:24-39` (`:35`)

### Verification checklist
- [ ] Live-verify the NSE microcap CSV URL with a one-off `uv run python -c "import pandas as pd; print(pd.read_csv('<url>').head())"`.
      If 404, try the variants NSE actually publishes (`ind_niftymicrocap250_list.csv`,
      `ind_niftymicrocap250list.csv`) and record the working one in the module docstring
      (copy the "`^CNXFINANCE` 404ed" note style, `sector_intelligence.py:27-38`).
- [ ] **Cross-check membership against the bundled Total Market snapshot**: the fetched
      Microcap 250 symbols should be a near-subset of `data/niftytotalmarket_snapshot.csv`.
      Log (do not raise on) the overlap count — a large mismatch means one of the two
      snapshots is stale and the cap tiers would be wrong.
- [ ] Live-verify the Yahoo index ticker via `provider.get_index_ohlcv`; record outcome in the docstring.
- [ ] Unit tests (new `tests/test_microcap_universe.py`): loader falls back to snapshot when
      offline (copy the snapshot-fallback approach in `tests/test_universe_config.py:16-35`);
      `classify_cap_tier` returns `basis="index_membership"` for a member,
      `basis="market_cap"` for a non-member with a cap, `tier: None` + note when both are
      absent; `agrees=False` recorded (not silently reconciled) when the two disagree;
      threshold boundary values map correctly.
- [ ] `uv run pytest tests/test_microcap_universe.py tests/test_universe_config.py -q` green;
      full suite not broken: `uv run pytest -q`.

### Anti-pattern guards
- Do NOT compute market cap from price × shares (shares outstanding does not exist in repo).
- Do NOT add a `pause_s`/retry framework; keep fetch behavior identical to the existing loader.
- Do NOT touch `load_constituents`, `NSE_UNIVERSE_URL`, or the Total Market snapshot;
  the new loader is purely additive.
- Do NOT derive the micro-cap set as `total_market − nifty500` from the two committed
  snapshots. It is tempting and needs no network, but `nifty500_snapshot.csv` is orphaned
  (§0.5) and unmaintained — the diff would rot at the next NSE rebalance with nothing
  failing. Fetch the real list.
- Do NOT invent an AMFI API; thresholds are static config with a comment.

---

## Phase 2 — Pure lens engine: `screener/microcap/lenses.py`

### What to implement

One new pure module (no I/O, no engine imports — enforced by test, see checklist),
copying `screener/recoanalyzer/decision.py` structurally:

1. **Module docstring** copying `decision.py:1-34`'s shape, ending with the explicit
   NOT CALIBRATED paragraph.
2. **Named-check tables per lens**, copying the
   `BULLISH_CHECKS` / `CHECK_WEIGHTS` / `_CHECK_LABELS` pattern of
   `screener/narrative/evidence.py:27-138`. Twelve lens functions, each
   `lens_<name>(inputs: dict, cfg) -> dict` returning
   `{"score": float|None, "verdict": str, "reasons": [str], "checks": [ {name,label,passed,weight,share} ], "missing": [str]}`:
   - `lens_capital` — ROCE level+trend; capital comes back in sizing (Phase 3).
   - `lens_liquidity(inputs, cfg, hclass)` — ADTV vs floors, delivery trend; for
     `hclass=="short"` low ADTV scores DOWN; for `"long"` it is neutral-to-positive
     but emits the reason string "illiquidity premium — size down" (Cassel framing).
   - `lens_market_trend` — regime `trend_regime`/`vol_regime`/breadth (short-horizon only).
   - `lens_index_performance` — micro-cap index RS vs benchmark from Phase 1.
   - `lens_stage` — stage number, maturity label, `stage_health`; Stage 2 = go for short horizon.
   - `lens_technicals` — reuse `composite_score` components (trend/momentum/volume/RS) passed in as inputs.
   - `lens_jhunjhunwala` — conviction framing: durability (`quality_durability_score` result passed in),
     valuation-discipline check copied conceptually from `decision.py:131-186` (implied
     exit PE beyond own history → heavy penalty), conviction basis (`multi-year` vs `single-period`).
   - `lens_buffett` — ROE ≥ threshold with consistency, `debt_to_equity_pct` low,
     `ocf_pat_ratio` ≥ 0.8 (earnings are cash), margin stability from `revenue_margin_trend`.
   - `lens_kacholia` — revenue growth + margin trend both rising, earnings surprise positive,
     `institutional_holding` present and rising, cap tier is micro/small (the hunting ground).
   - `lens_bakshi` — **the deep one.** Two sub-blocks, both surfaced in `reasons`:
     (a) *torpedo avoidance* (his dominant public theme): pledge veto
     (`pledge_veto` result passed in — a triggered pledge veto forces the lens verdict
     to AVOID regardless of other checks), `interest_coverage` < 3 penalized,
     `net_debt_trend` rising penalized, `ocf_pat_ratio` < 0.5 = earnings-quality red flag;
     (b) *quality at a reasonable price*: `peg_ratio` ≤ threshold, `pe_percentile` vs own
     history, ROCE ≥ threshold sustained. When promoter/pledge CSV is absent, emit
     `missing: ["promoter_pledge_data"]` and the reason "Bakshi lens partially blind:
     no shareholding.csv" — never silently pass.
   - `lens_greenblatt` — Magic-Formula **proxy** rank inputs: `roce()` and earnings
     yield proxy `1/pe`. The verdict string and reasons must say "proxy (no EV/EBIT data)".
   - `lens_cassel` — cap tier == micro required, promoter holding ≥ threshold when data
     present, multi-year revenue trend up, explicit reason that low ADTV is acceptable
     for the long book only.
3. **Two composites** `short_term_composite(lens_results, cfg)` and
   `long_term_composite(lens_results, cfg)` returning `(score, reasons, weights_used)`.
   Short uses {market_trend, stage, technicals, index_performance, liquidity};
   long uses {jhunjhunwala, buffett, kacholia, bakshi, greenblatt, cassel, capital, liquidity}.
   Weights from `cfg.microcap.short_weights` / `long_weights`. Missing lenses (score None)
   redistribute via a copy of `_redistribute` (`decision.py:114`) — cite it in a comment.
   Rescale display scores through `honest_scale` (`core/utils.py:9`).
4. **Verdict ladder** `resolve_microcap_call(short_score, long_score, vetoes, cfg) -> dict`,
   a flat ordered if/elif copying `resolve_call`'s shape (`decision.py:363-501`) including
   the closing `assert`. Verbs must be a subset of the existing `CALL_ORDER`
   (`decision.py:43-55`) — reuse, do not mint new verbs. Output keys:
   `{call, call_headline, call_reason, short_score, long_score, horizon_agreement}`.
   Blocking vetoes: pledge veto, untradeable liquidity for the short book, cap tier
   unknown → cap-sensitive lenses skipped and stated.

### Documentation references
- Pure-module + ladder + assert: `screener/recoanalyzer/decision.py:84, 114, 202, 363-509`
- Check tables + share apportionment: `screener/narrative/evidence.py:27, 73, 90, 213`
- Honesty rescale: `screener/core/utils.py:9-19`
- Verbs: `decision.py:43-55` `CALL_ORDER`
- Reusable scoring primitives (called by the ENGINE in Phase 3, results passed into lenses):
  `compounder.py:31, 127, 232`; `fundamentals/derived.py:211`; `fundamentals/valuation.py:33, 67`;
  `fundamentals/engine.py:33, 136, 240`; `shareholding.py:58`

### Verification checklist
- [ ] New `tests/test_microcap_lenses.py` copying the structure of
      `tests/test_reco_decision.py` (`dcfg` config fixture + neutral-defaults `_call`
      helper at `:46`): one test per lens covering pass/fail/missing-data; composite
      redistribution test (drop one lens → weights re-spread, score not neutral-filled);
      ladder branch-coverage test copying
      `test_every_call_the_matrix_emits_is_in_the_declared_order` (`:295`);
      headline test copying `:412` (number-free, ≤80 chars, ends with `.`).
- [ ] Purity test copying `tests/test_recoanalyzer.py:913`
      (`test_decision_module_stays_pure_and_free_of_engine_imports`) adapted to
      `screener.microcap.lenses`.
- [ ] Bakshi-specific tests: pledge veto forces AVOID; missing shareholding CSV yields
      the "partially blind" reason, not a pass.
- [ ] `uv run pytest tests/test_microcap_lenses.py -q` green.

### Anti-pattern guards
- No `Lens` base class, no registry of persona objects — flat named functions + tables only.
- No neutral-50 fill for missing data (the repo's honesty rule — `decision.py:114` comment).
- No new call verbs outside `CALL_ORDER`.
- Lenses take plain dict inputs; they must not import providers, engines, or `yfinance`.

---

## Phase 3 — Screen orchestration: `screener/microcap/engine.py`

### What to implement

1. **`screen_microcaps(provider, cfg, symbols: list[str] | None = None) -> dict`**,
   copying the shared-function discipline of `screen_compounders`
   (`compounder.py:141-149` — one function used by both CLI and web so surfaces can't drift).
   Sequence (each step copies a cited pattern):
   a. Universe via `load_microcap_constituents` (Phase 1); optional `symbols` filter
      (copy `pipeline.py:183-185`). Note the precedent `screen_compounders` actually
      follows is `cli._universe_asof(cfg, years)` (`compounder.py:151`, `cli.py:22`),
      which wraps `load_constituents_asof` for point-in-time honesty. **Do not** copy
      that here: `_universe_asof` is hardwired to the Total Market list and there are no
      dated micro-cap CSVs in `data/universe_history/`. Use the plain loader and state
      the survivorship caveat in the report dict + `MICROCAP_DISCLAIMER` instead — the
      screen is live-only and ships NOT CALIBRATED, so no backtest depends on it.
   b. Benchmark fetch + **as_of pinning**: `as_of = benchmark.index[-1]`, per-symbol
      `_align_to_as_of` — import and reuse the existing helper (`pipeline.py:77-100`),
      do not re-implement.
   c. Per-symbol OHLCV fetch loop, sequential like `pipeline.py:208-246`; tradability
      gate via `passes_tradability` with the **microcap config floors**
      (`cfg.microcap.min_price`, `cfg.microcap.min_adtv_crore`, `cfg.microcap.max_circuit_days`),
      recording rejections as `{"status":"rejected","stage":"tradability","reasons":[...]}`
      (shape from `momentum.py:47-52`).
   d. Cheap pass for ALL survivors: `compute_snapshot`, `classify_stage`, `stage_health`,
      basic `get_fundamentals` (one cached call — gives `market_cap`, `roe`,
      `debt_to_equity_pct`, `pe`, `institutional_holding`...), `classify_cap_tier(symbol,
      market_cap, membership, cfg)` with the membership set from Phase 1 computed **once**
      per run, not per symbol.
      Regime once per run via `assess_regime` (`regime.py:29`). Micro-cap index RS once
      per run (Phase 1 constant + `get_index_ohlcv`, never-fatal on failure).
   e. Rank survivors by the SHORT composite's technical inputs, take
      `cfg.microcap.shortlist_size` (25), and only for those run the deep pass:
      `compute_derived_fundamentals`, `quarterly_earnings_summary`, `earnings_surprise`,
      valuation helpers, `quality_durability_score`/`durability_score`/`ocf_pat_check`,
      `load_shareholding` + `pledge_veto`. This is the shortlist-only convention —
      cite `recoanalyzer/engine.py:123-128` in a comment.
      Wrap each enrichment in per-call `try/except` with a `*_basis`/missing fallback,
      copying `recoanalyzer/engine.py:503-531`.
   f. Run the Phase-2 lenses + composites + `resolve_microcap_call` per shortlisted symbol.
   g. **Sizing (the "capital" lens made concrete):** for buy-side calls, size long-book
      candidates against the core book and short-book candidates against the trading
      book by calling `size_for_call(call, hclass, current, stop, cfg)`
      (`decision.py:528`) with stop = stage-playbook exit level; include the returned
      `tranches`/`qty_per_tranche` for BUY IN PARTS.
   h. Return one report dict: `{as_of, regime, index_rs, universe_size, tradable, shortlisted,
      results: [per-symbol dict with cap_tier, lenses, short_score, long_score, call, size, missing],
      rejected_count, calibrated: false, disclaimer}`.
2. **`MICROCAP_DISCLAIMER`** constant: micro-caps carry manipulation/liquidity/circuit
   risk; scores NOT CALIBRATED; promoter data may be absent. Rendered by every surface
   (Phase 4).

### Documentation references
- Shared screen function: `screener/strategies/compounder.py:141-230` (signature verified
  unchanged: `screen_compounders(provider, cfg, symbols=None, years=5.0) -> list[dict]`)
- as_of pinning helper: `screener/pipeline.py:77-100`, call site `:231`, `as_of` derivation `:197-198`
- Tradability gate call sites: `screener/platform.py:73-78`, `strategies/momentum.py:38-45`
- Graceful per-call enrichment: `screener/recoanalyzer/engine.py:503-531`
- Shortlist-only deep fetch convention: `recoanalyzer/engine.py:123-128`, `README.md:94`
- Sizing: `screener/recoanalyzer/decision.py:510-555`

### Verification checklist
- [ ] New `tests/test_microcap_engine.py` copying fixture style from
      `tests/test_recoanalyzer.py:26-58` (tmp_path isolation) and stub providers from
      `tests/test_platform.py` (`StubProvider`) / `tests/conftest.py` generators
      (`make_healthy_uptrend:186`, `make_bull_benchmark:181`): report shape test (all top-level
      keys present), tradability rejection recorded with stage name, shortlist cap
      respected (deep fields absent beyond `shortlist_size`), provider exception on one
      symbol does not kill the run, `calibrated` is `false`, disclaimer non-empty.
- [ ] One end-to-end smoke on real data, shortlisted to a handful of symbols:
      `uv run python -m screener microcaps --symbols <3 known micro-caps> --json`
      (command exists after Phase 4; until then call `screen_microcaps` from a scratch script).
- [ ] `uv run pytest tests/test_microcap_engine.py tests/test_microcap_lenses.py -q` green.

### Anti-pattern guards
- Deep fundamentals NEVER run for the whole universe — shortlist only (cost: ~6 yf calls/symbol).
- Do not write to `.state/scan_registry.json` or touch `ScanResult` — this screen has its
  own report dict, like compounders.
- Do not pass `incumbents` into any ranking here (`services.py:28-30` — self-referential otherwise).
- No threading/parallel fetch — sequential like every other fetch loop in the repo.

---

## Phase 4 — Surfaces: CLI, API, UI

### What to implement

1. **CLI `microcaps` command.** Copy `cmd_compounders` (`cli.py:860-871`) → `cmd_microcaps`
   with flags `--symbols`, `--json`, `--horizon {short,long,both}` (filters printed
   columns only). Parser + `set_defaults` copied from `cli.py:1283-1290`; register in the
   subparser block near `:1290`. Print: symbol, cap tier, stage, short score, long score,
   CALL, headline, and the disclaimer footer. (Note: `cmd_reco` still prints legacy
   columns — do not copy that gap; print `call` here.)
2. **API.** Copy the compounders pair (`app.py:617-631` + worker `:343-361`, plus the
   module-level `compounders_lock`/`compounders_running` pair at `:229-230`):
   `POST /api/microcaps` (fire-and-forget, lock + Event + daemon thread) and
   `GET /api/microcaps/status`. Add `microcaps: dict | None = None` to `StateOut`
   (copy the `compounders` field at `app.py:126`) and a `set_microcaps` writer on `StateStore`
   (copy `state.py:257`). Long-running error convention:
   `{"ok": False, "error": str(exc)[:300]}` after `log.exception` (`app.py:991-1002`).
3. **UI panel** on `index.html`. Copy the `renderStage()` pattern (`index.html:891-931`):
   CSS additions inside the existing `<style>` using only `:root` custom properties;
   an empty `<div id="microcaps">`; a "Run micro-cap screen" button wired like the
   compounders button; `renderMicrocaps(s.microcaps)` called from `render(s)`.
   Card layout: copy the thesis-card two-tier idea (`index.html:1009-1027`) — headline
   verb + one-line reason on top, `<details>` with per-lens rows (lens name, verdict,
   top reason, "missing: ..." tags) underneath. Because the Microcap 250 is now a subset
   of the main scan universe, the panel must also state in visible text that these scores
   come from a **separate cohort**, and that a name may be absent from the momentum picks
   purely because `universe.min_adtv_crore: 20.0` rejected it there (§0.1).
   Show the NOT CALIBRATED badge exactly
   like the UNVALIDATED badge (`index.html:806`) and render `MICROCAP_DISCLAIMER`
   as visible text, not a tooltip (guard-test convention, `test_index_html_css.py:134`).
   Add glossary entries additively in `plain.js` (a new key alongside `call` at `:14-25`)
   for each lens name (one plain-English line per investor: who they are, what their lens
   checks).

### Documentation references
- CLI: `cli.py:860-871, 1283-1290, 1336`
- API job pattern: `app.py:617-631, 343-361`; lock/event pair `:229-230`;
  models `:102-140`; error convention `:991-1002`
- State: `state.py:257`
- UI: `index.html:85 (nav), 235 (#stage mount), 891 (renderStage), 1009-1027 (thesis card), 806 (UNVALIDATED badge)`;
  `plain.js:6 (GLOSSARY), 14-25 (call verbs)`
- UI guard tests: `tests/test_index_html_css.py:94-157`
  (`:106` is the call-class test; the `len(calls) == 11` assertion is at `:114`)

### Verification checklist
- [ ] `uv run python -m screener microcaps --symbols <2 symbols> --json` returns the report JSON.
- [ ] `uv run pytest tests/test_index_html_css.py -q` green after extending it: every new
      CSS class referenced in markup resolves; disclaimer text present in HTML.
- [ ] API test in `tests/test_microcap_engine.py` (or beside the existing web tests in
      `tests/test_web.py` / `tests/test_web_state.py` — note there is **no**
      `tests/test_web_app.py`): `POST /api/microcaps` with a stub provider → status
      endpoint reaches done → `GET /api/state` carries `microcaps`.
- [ ] Manual: `uv run python -m screener ui`, run the screen from the dashboard, confirm
      panel renders with badges and per-lens details.

### Anti-pattern guards
- No new HTML page, no framework, no build step — extend `index.html` exactly like `renderStage`.
- No pydantic schema invention for the report (repo convention: analysis payloads are
  `dict`, see `RecoStateOut.last_analysis`, `app.py:131`) — `microcaps: dict | None`.
- Do not modify the eleven-verb `CALL_ORDER` styling contract
  (`test_index_html_css.py:106` asserts count==11); the microcap panel reuses existing
  verb classes rather than adding new ones.

---

## Phase 5 — Final verification

1. **Full suite**: `uv run pytest -q` — everything green except the one pre-existing
   unrelated failure noted in project history (if it still exists, name it in the report).
2. **Anti-pattern greps** (all must return ONLY the sanctioned hits):
   - `grep -rn "class Lens\|class Persona" screener/` → zero hits.
   - `grep -rn "enterpriseValue\|ebit_ev" screener/` → zero hits (Greenblatt stayed a proxy).
   - `grep -rn "market_cap" screener/` → only `yfinance_provider.py:35`, `microcap/` module, tests.
   - `grep -rn "import yfinance" screener/microcap/lenses.py` → zero (purity).
   - `grep -rn "calibrated" config.yaml` → includes `microcap.calibrated: false`.
   - `grep -rn "NSE_NIFTY500_URL\|nifty500_snapshot" screener/` → zero hits. The constant
     was renamed and the snapshot orphaned at `05cca26`; a hit means the micro-cap loader
     was built on the dead path (§0.5).
3. **Contract checks**:
   - Every lens result for a symbol with full data has `checks` shares summing to 100
     (largest-remainder — `evidence.py:213` convention).
   - Every emitted call ∈ `CALL_ORDER` (`decision.py:43-55`).
   - A run with no `shareholding.csv` shows the Bakshi "partially blind" reason and
     `missing: ["promoter_pledge_data"]` — verified in tests.
4. **Docs**: add a "Micro-cap screen" section to `README.md` (command, endpoint, the
   NOT CALIBRATED + data-gap caveats: no EV, no float, manual promoter CSV, yfinance
   market-cap staleness ≤48h cache, cap tier from index membership first).
   State that this screen's universe and cohort are **separate** from the main scan's
   Nifty Total Market universe, and why (§0.1).
5. Confirm surgical footprint: `git diff --stat` touches only — `screener/data/universe.py`
   (additive), `screener/microcap/*` (new), `config.yaml` (new block), `cli.py` (one command),
   `web/app.py` + `web/state.py` + `static/index.html` + `static/plain.js` (additive),
   `data/microcap250_snapshot.csv` (new), tests (new/extended), `README.md`.
6. **Pre-existing issues to REPORT, not fix** (CLAUDE.md §3 — each predates this plan):
   - `data/nifty500_snapshot.csv` is orphaned — no code reads it, and as of the
     2026-08-06 README correction no doc references it either. Deleting it is a separate
     human call.
   - The main scan's RS percentile cohort now includes sub-tradability-floor micro-caps
     (§0.1 consequence 1).
   - `swing.py:17-19` vs `config.yaml:46` disagree on whether swing is enabled.

---

## Open decisions surfaced for the human (defaults chosen, override in config)

1. **Cap-tier thresholds**: static config numbers (default suggestion: micro < ₹5,000 Cr,
   small < ₹20,000 Cr — set in Phase 1 with a comment; AMFI publishes the real ranked
   cutoffs semi-annually and can be adopted later via the same config keys).
   *Revised scope:* these are now the **fallback** basis only. Index membership decides
   the tier whenever the symbol is in the Microcap 250 (§0.1, Phase 1 item 2).
   ***Revised again, post-production-use (2026-08-06):*** membership-always-wins was
   wrong in practice — the screen surfaced what read as small-caps, because NSE's
   Microcap 250 (rank 251-500 by market cap) routinely includes names well above what
   most Indian taxonomies call "micro-cap". `micro_cap_max_crore` dropped to **₹1,000 Cr**
   (matching the project's original "true micro-cap" intent) and became a **hard ceiling**:
   `classify_cap_tier` now relabels a Microcap-250 member to "small"/"mid_or_larger" when
   its market cap exceeds it, overriding the index name rather than just flagging the
   disagreement. `screen_microcaps` runs two independent shortlists (micro vs. small) so
   the more numerous relabeled names can't crowd out genuine micro-caps, and every
   surface renders them as two separate lists. See `screener/microcap/engine.py::
   classify_cap_tier`'s docstring for the exact resolution order.
2. **Universe source**: NIFTY MICROCAP 250 index list (survivorship-clean enough for a
   live screen; NOT suitable for backtests — the plan ships no backtest, consistent with
   NOT CALIBRATED). Note this list is now a **subset of the main scan universe**
   (Nifty Total Market, `05cca26`), so the two surfaces will show overlapping symbols
   with different scores and different cohorts. The UI must say so — a name can be a
   micro-cap BUY on this screen and absent from the momentum picks purely because
   `universe.min_adtv_crore: 20.0` rejected it there.
3. **Promoter/pledge data**: stays manual `shareholding.csv` (repo decision documented at
   `shareholding.py:1-18`); the Bakshi and Cassel lenses degrade honestly without it.
