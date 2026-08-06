# Feature: Recommendation Analyzer Revamp — Conviction/Timing Split + One-Action UI

## Summary

Rebuild the Recommendation Analyzer's decision layer and UI around two readers who
currently share one screen and are both badly served by it: the **conviction investor**
(Jhunjhunwala lens — is this business worth *owning*, at what price, how much, and what
would make me sell) and the **time-poor retail investor** (just tell me BUY / HOLD /
SELL, at what price, how many shares, and ping me when it changes). Today
`recoanalyzer/engine.py` emits a single momentum-weighted `overall` score (45% of weight
is price action: technical 16 + momentum 13 + volume 7 + RS 9; only 23% is business:
fundamentals 13 + earnings 10) plus **two** partly-contradictory jargon labels — `health`
(7 values) and `verdict` (8 values) — which the UI renders as two badges in a 13-column
sortable table with 12 numeric filters. Neither reader gets what they need.

This spec **splits the score into two independent axes** — `conviction` (slow-moving:
business durability, cash quality, leverage trend, promoter integrity, valuation vs.
growth) and `timing` (fast-moving: trend, momentum, buy-zone distance, extension, regime
fit) — resolves them into **one retail-language `call`** via a small deterministic
matrix, makes that call **position-aware** (a stock you already hold can never be told
"BUY NOW"; it routes through the existing `monitor.evaluate_position` rulebook), attaches
a **share quantity** via the existing `size_position`, and surfaces a **"what changed
since last analysis"** feed from timeline snapshots the repository already stores. The UI
becomes three tiers: an action list above the fold, an expandable plain-English "Why?",
and the entire current table demoted behind a "Detailed view" toggle.

**What this does NOT do:** no new indicator math, no new data provider, no new fetches
(every input is already computed or already in `features`), no database, no LLM, no
intraday, no calibration/backtest of the new axes (the weights ship as declared judgment,
explicitly labelled uncalibrated), and **no removal** of `overall` / `health` / `verdict`
from the payload — they stay as inputs and for the existing analytics and 27 tests.

## Interpretation (declared, not asked)

The request is ambiguous in three places. My reading, adopted for this spec:

1. **"Revamp whole strategy"** means revamp the *decision* strategy (how components
   become an actionable call), not the component scoring math. The 10 components stay;
   what changes is that they are no longer summed into one number that answers two
   different questions at once.
2. **"Rakesh Jhunjhunwala perspective"** is taken as the *conviction/ownership* lens:
   business durability over multi-year windows, promoter integrity, valuation discipline,
   concentrated sizing on high conviction, and selling only on thesis breakage — not on a
   10% price move. Operationally this means the existing "Too extended → Wait for
   Pullback / Too Late" ladder must **stop firing** on long-horizon calls, exactly as
   `strategies/compounder.py` already deliberately skips `risk_vetoes` for the same
   reason ("a multi-year compounder can look extended by momentum standards for years").
3. **"Retail investor who just reacts to buy/sell/hold"** is taken as requiring a single
   verb per row with a rupee number and no visible score, plus position-awareness (SELL
   is meaningless if the system doesn't know you own it). It is **not** taken as licence
   to delete the analyst surface — it moves behind a toggle.

## Tech Stack Notes

- **Python 3 / dataclasses / pandas.** No SQL, no ORM. Persistence is a single JSON file
  (`recommendations.json`) via `RecommendationRepository`, written with
  `paths.atomic_write_json` under a `threading.Lock`. All new state must ride existing
  keys — do not add a second store.
- **All commands run under `uv`** (CLAUDE.md §5): `uv run pytest`, never bare `python`.
- **FastAPI** for the web layer (`screener/web/app.py`, `create_app(cfg, provider_factory)`).
  Routes are closures defined inside `create_app`; `reco_repo` is captured from the
  enclosing scope. Errors are returned as `{"ok": False, "error": ...}` for
  analyze/import paths and raised as `HTTPException` for CRUD paths — both patterns are
  live, match the neighbouring route.
- **No frontend build step.** `reco.html` is a single hand-written file with inline
  `<style>` and inline `<script>`, sharing `plain.js` with `index.html` via a relative
  `<script src="plain.js">`. No framework, no bundler, no npm. Keep it that way.
- **No FastMCP / Athena / Octopus in this repo** — the skill's default assumptions do not
  apply here. This is a local CLI + FastAPI dashboard over yfinance/NSE providers.
- **Provider capabilities are declared, not assumed.** `annual_financials` is declared by
  `yfinance_provider` and `FeatureEngine.compute_symbol` already populates
  `features["annual_financials"]` when the capability is present (`core/features.py:274`).
  **This is the key enabler: conviction needs zero new fetches.**
- **Honesty norms are enforced by tests.** Plan 11's remediation established that a
  number derived from thin/absent data must say so rather than defaulting silently to a
  confident-looking value (see `trend_long_basis`, `fundamental_coverage_pct`,
  `sector_strength_index_sourced`). Every new field here follows that: `conviction_basis`
  states whether real multi-year financials backed it, and `calibrated: False` is
  explicit on the call.
- **Codebase index unavailable.** `mcp__codebase-memory-mcp__index_status` returned
  `project not found or not indexed` for both the absolute path and the listed project
  slug `C-Users-Jain2-Neeraj-Documents-workspace-momentum-screener`; `index_repository`
  was therefore not runnable as a precondition. **All research below was done with Grep +
  Read** — the fallback the skill prescribes. Every symbol and file named in this spec was
  confirmed by direct read, with line numbers.

## The Decision Model

### Axis A — `conviction` (0–100): should this be *owned* at all?

Slow-moving by design; must not flip week to week. Inputs, all already available:

| Input | Source (confirmed) | Weight |
|---|---|---|
| Multi-year durability | `strategies/compounder.py::quality_durability_score(financials, cfg)` → `durability_score(quality)` (lines 31, 127) on `feats["annual_financials"]` | 0.30 |
| Fundamental quality | existing `f_score` (`fundamental_score`, engine.py:358) | 0.20 |
| Earnings trend | existing `e_score` (`_earnings_trend_score`, engine.py:930) | 0.15 |
| Valuation discipline | new scalar from existing `valuation` dict: `implied_exit_pe` vs `pe_percentile_own_history.p90`, `peg`, `pe_vs_sector` (engine.py:466) | 0.20 |
| Cash quality of earnings | `strategies/compounder.py::ocf_pat_check(fund_raw, financials, cfg)` (line 232) | 0.10 |
| Liquidity floor | existing `liq_score` (engine.py:388) | 0.05 |

**Hard conviction vetoes** (set `conviction = 0`, `call = "SKIP"`, regardless of score):
`pledge_veto(...)` fired (`shareholding.py:58`, threshold `shareholding.pledge_veto_threshold_pct`,
default 20.0), or `snap["adtv_crore"]` below `reco_analyzer.decision.min_adtv_crore`.

**`conviction_basis`** — a required honesty field, mirroring `trend_long_basis`:
- `"multi-year"` — `quality_durability_score` returned non-None (≥3 years of annual
  financials present).
- `"single-period"` — annual financials thin/absent; conviction is fundamentals + earnings
  + valuation only, with the durability weight **redistributed proportionally** across the
  remaining inputs (never silently filled with a neutral 50, which would let a
  no-data name score identically to a verified compounder).

### Axis B — `timing` (0–100): should you act *today*, at *this* price?

Reuses the fast components already computed, reweighted: `t_score` 0.30, `m_score` 0.25,
`v_score` 0.10, `rs_score` 0.15, buy-zone proximity 0.10 (from existing `in_zone` /
`dist_from_zone`), `compat` 0.10 (existing regime-fit matrix `_COMPAT`, engine.py:47).

### The horizon gate (the Jhunjhunwala fix)

`_parse_horizon_days(rec.metadata.get("horizon"))` (engine.py:912) already resolves the
source's own stated timeframe, falling back to `ra.max_age_days[rec_type]`. Derive:

```
horizon_class = "long"  if effective_horizon_days >= decision.long_horizon_days (default 365)
                        or rec_type in ("long term", "accumulate")
                "short" otherwise
```

For `horizon_class == "long"`:
- the `extended` / `"Too extended"` branch (engine.py:537) **must not** downgrade the
  call — extension is reported as context, not as a blocker. This is the same reasoning
  `compounder.py`'s module docstring already gives for skipping `risk_vetoes`.
- conviction dominates: `decision_weight = 0.75 conviction / 0.25 timing`.
- shelf-life expiry still applies (a 400-day-old call is genuinely stale) but resolves to
  `REVIEW`, not `Expired`+`SKIP` — a long-term thesis going stale means re-underwrite it,
  not discard it.

For `horizon_class == "short"`: `0.35 conviction / 0.65 timing`, and every existing
extension/veto branch keeps its current behaviour unchanged.

### Position awareness (the retail fix)

Read the user's holdings once per `analyze()` from `cfg.ui.positions_file` (the same file
`web/state.py` and `monitor.py` already use; `web/app.py:193` resolves it). For any
recommendation whose symbol appears there:

- **Do not** emit a buy-side call. Delegate to `monitor.evaluate_position(pos, provider,
  benchmark, cfg)` (`monitor.py:159`) — it already dispatches on `book` ("trading" → R-based
  momentum ladder, "core" → `stage_trail`) and already returns `EXIT` / `BOOK HALF` /
  `BOOK` / `HOLD` / `WARN` / `REDUCE` / `MOVE STOP TO ENTRY`.
- Map its verdict into the call vocabulary (`EXIT` → `SELL`, `BOOK HALF`/`BOOK` →
  `BOOK PARTIAL`, everything else → `HOLD`), and attach `position: {qty, entry_price,
  book, unrealized_pct}`.
- **One exit rulebook for the whole platform.** Do not invent a second one in
  `recoanalyzer`. If `monitor.evaluate_position` raises or the symbol has no history, fall
  back to `HOLD` with `call_reason` stating the position could not be evaluated — never
  silently emit a buy call for something already owned.

### The call matrix (deterministic, ordered — first match wins)

| # | Condition | `call` |
|---|---|---|
| 1 | conviction veto (pledge / illiquid) | `SKIP` |
| 2 | symbol in positions | delegated to `monitor.evaluate_position` (above) |
| 3 | `health == "Already achieved target"` | `BOOKED` |
| 4 | expired **and** `horizon_class == "long"` | `REVIEW` |
| 5 | expired **and** `horizon_class == "short"` | `SKIP` |
| 6 | non-valuation `risk_vetoes` present | `AVOID` |
| 7 | `conviction < decision.min_conviction` (default 45) | `SKIP` |
| 8 | `decision_score >= decision.buy_now` (75) **and** `in_zone` | `BUY NOW` |
| 9 | `conviction >= decision.high_conviction` (70) **and** `horizon_class == "long"` **and** not `in_zone` | `BUY IN PARTS` |
| 10 | `conviction >= 60` **and** `timing < 50` | `WAIT` (+ the price level to wait for) |
| 11 | `decision_score >= decision.watch` (55) | `WATCH` |
| 12 | otherwise | `SKIP` |

`decision_score = w_conv * conviction + w_time * timing` using the horizon weights above.

**`WAIT` must carry a number.** Retail cannot act on "wait for a dip". Emit
`wait_for_price = zone_hi` (the existing buy-zone upper bound, engine.py:419) and phrase
it as "wait for ₹X or below".

**Quantity.** For `BUY NOW` / `BUY IN PARTS`, call `core/risk.py::size_position(entry=current,
stop=eff_stop, capital, risk_pct, max_position_pct)` (risk.py:20) with the same
`cfg.risk` values the main pipeline uses, and emit `size: {qty, position_value,
capital_at_risk, capital_at_risk_pct}`. For `BUY IN PARTS`, additionally emit
`tranches: decision.tranche_count` (default 3) and the per-tranche qty. This is the
single biggest missing piece for the retail reader: the current payload computes
reward:risk but never says how much to buy.

### What changed

`repo.record_snapshot` (repository.py:83) already stores one snapshot per as-of date with
`overall` / `health` / `verdict`. Extend the snapshot dict with `call` and `conviction`,
and — **before** appending — compare against the previous snapshot to emit on the result:

```
"changed": {"from": "WAIT", "to": "BUY NOW", "since": "2026-08-01", "driver": "price re-entered the buy zone"}
```

`driver` is chosen deterministically from whichever axis moved most (conviction vs
timing), not free-form prose. `null` when nothing changed or there is no prior snapshot.
No new endpoint, no new file — this is the feed the time-poor reader opens the page for.

## Implementation Steps

1. **Add the config block.** In `config.yaml`, under the existing `reco_analyzer:` key
   (line ~1 of that block, after `min_sector_peers`), add a `decision:` sub-block:
   `long_horizon_days: 365`, `min_conviction: 45`, `high_conviction: 70`, `buy_now: 75`,
   `watch: 55`, `min_adtv_crore: 1.0`, `tranche_count: 3`, plus nested
   `conviction_weights:` and `timing_weights:` maps matching the tables above, and a
   literal `calibrated: false` with a comment stating these are declared judgment, not
   backtested. `reco_analyzer` is absent from `config.user.example.yaml` (confirmed) — no
   change needed there.
   *Verify:* `uv run pytest tests/test_settings.py tests/test_universe_config.py -q` passes
   (config schema/loading unaffected).

2. **Create `screener/recoanalyzer/decision.py`** with pure, side-effect-free functions —
   no provider, no I/O, no `Config` mutation:
   `conviction_score(quality, durability, f_score, e_score, valuation, ocf_ratio, liq_score, cfg) -> (float, str basis, list reasons)`,
   `valuation_discipline_score(valuation, cfg) -> float | None`,
   `timing_score(t, m, v, rs, in_zone, dist_from_zone, compat, cfg) -> (float, list reasons)`,
   `horizon_class(rec_type, effective_horizon_days, cfg) -> str`,
   `resolve_call(...) -> dict` implementing the ordered matrix,
   `map_position_verdict(monitor_verdict) -> str`.
   Keep every threshold read from `cfg.reco_analyzer.decision` — no magic numbers in the
   function bodies.
   *Verify:* `uv run pytest tests/test_reco_decision.py -q` (written in step 8) passes;
   `decision.py` imports nothing from `engine.py` (no cycle).

3. **Wire conviction inputs in `engine.py::_analyze_one`.** After the existing `fq` /
   `f_score` block (engine.py:349–360) and after the `valuation` dict is built
   (engine.py:466), read `financials = feats.get("annual_financials")` — already populated
   by `FeatureEngine`, **no new fetch** — and call `quality_durability_score` /
   `durability_score` / `ocf_pat_check` from `strategies.compounder`. Guard each in a
   `try/except` that degrades to `None` and sets `conviction_basis = "single-period"`,
   matching the graceful-degradation pattern already used for `long_histories`
   (engine.py:118–123).
   *Verify:* run `analyze()` against the existing `StubProvider` in
   `tests/test_recoanalyzer.py` (which supplies no annual financials) and confirm
   `conviction_basis == "single-period"` with no exception.

4. **Load positions once per `analyze()`.** In `engine.py::analyze` (near the
   `load_shareholding()` call, engine.py:161 — same "one cheap read for the whole batch"
   pattern), add `positions = {p["symbol"]: p for p in load_positions(cfg.ui.positions_file)}`
   using `monitor.load_positions` (monitor.py:46), wrapped in `try/except` → `{}` so a
   missing/absent `positions.yaml` is a no-op. Pass the matching row (or `None`) into
   `_analyze_one`.
   *Verify:* a new test asserts `analyze()` succeeds and every `call` is buy-side when
   `positions.yaml` does not exist.

5. **Emit the new fields in `_analyze_one`'s result dict.** After the existing `verdict`
   assignment (engine.py:711), add `conviction`, `conviction_basis`,
   `conviction_reasons`, `timing`, `timing_reasons`, `horizon_class`,
   `effective_horizon_days`, `decision_score`, `call`, `call_reason`, `call_calibrated:
   False`, `wait_for_price`, `size`, `position`, `changed`. **Keep `overall`, `health`,
   `health_reason`, `verdict`, `verdict_reason` byte-identical in meaning** — they are
   inputs to the matrix and are consumed by `build_analytics` and 27 existing tests.
   *Verify:* `uv run pytest tests/test_recoanalyzer.py -q` — all 27 existing tests pass
   **unmodified**. This is the non-negotiable regression gate for the whole change.

6. **Route positions through the monitor.** In `_analyze_one`, when a position row is
   present, call `monitor.evaluate_position(pos, self.stack.primary, ctx.benchmark, cfg)`
   and map its verdict via `map_position_verdict`. Wrap in `try/except` →
   `call = "HOLD"` with an explicit "could not evaluate the position you hold" reason.
   Confirm `ctx.benchmark` is the right handle on `FeatureContext` before using it; if the
   attribute name differs, read the benchmark the same way `analyze()` already obtains
   market data rather than adding a second fetch.
   *Verify:* a test with a stubbed `positions.yaml` containing one recommended symbol
   asserts the call is one of `HOLD` / `SELL` / `BOOK PARTIAL` and never `BUY NOW`.

7. **Extend the snapshot and compute `changed`.** In `_analyze_one`, before
   `repo.record_snapshot` (engine.py:733), read the recommendation's existing
   `rec.history` tail, compute the `changed` dict, then add `call` and `conviction` to the
   snapshot payload being recorded. `MAX_HISTORY = 100` and the one-per-as-of-date
   replacement in `repository.py:92` need no change.
   *Verify:* a test analyzes twice with a mutated price series and asserts `changed.from`
   / `changed.to` / `changed.since` are populated on the second run and `changed is None`
   on the first.

8. **Create `tests/test_reco_decision.py`.** Pure-function unit tests for `decision.py`,
   following the existing file conventions (module-level `def test_*`, `rcfg`/`repo`
   fixtures from `tests/test_recoanalyzer.py`'s pattern, plain `assert`, no classes, no
   mocks beyond the existing `StubProvider`). Must cover: each matrix branch exactly once;
   the long-horizon extension gate (a `long term` call up 40% is **not** downgraded, the
   same input as a `swing` call **is**); `conviction_basis` degradation with weight
   redistribution; the pledge veto forcing `SKIP`; `wait_for_price` present on every
   `WAIT`; `size.qty > 0` on every `BUY NOW`.
   *Verify:* `uv run pytest tests/test_reco_decision.py -q` passes.

9. **Add position/change tests to `tests/test_recoanalyzer.py`** (append only — do not
   edit existing tests): the position-aware routing from step 6, the no-positions-file
   case from step 4, and the `changed` feed from step 7.
   *Verify:* `uv run pytest tests/test_recoanalyzer.py -q` — 27 original + 3 new all pass.

10. **Expose positions in `/api/reco/state`.** In `web/app.py:841`, add
    `"positions": state.read_positions_raw()` to the returned dict and the matching field
    to `RecoStateOut` (app.py:129) as `positions: list[dict] = []`. `read_positions_raw`
    already exists on the state store (used at app.py:506). No new endpoint.
    *Verify:* `uv run pytest tests/test_web.py -q` passes; `GET /api/reco/state` returns a
    `positions` key.

11. **Add the call vocabulary to `plain.js`.** Extend `GLOSSARY` with a `call:` category
    mapping each of the 11 call values to a retail-language phrase (`BUY IN PARTS` → "Buy
    gradually, in 3 parts"; `REVIEW` → "Your thesis is old — re-check it"; `BOOKED` →
    "Target already hit — nothing to do"). `plain.js` is shared with `index.html`, so this
    is additive only — do not change existing `GLOSSARY` entries or any `reasonText`
    replacement.
    *Verify:* `uv run pytest tests/test_web.py::test_plain_js_served_at_root_relative_path -q`
    passes; `index.html` renders unchanged.

12. **Rebuild `reco.html` Tier 1 — the action list.** Above every existing section, add a
    `#changed` strip ("3 calls changed since 1 Aug") and a `#actions` container rendering
    one card per recommendation, grouped by `call` in urgency order
    (`SELL`, `BOOK PARTIAL`, `BUY NOW`, `BUY IN PARTS`, `REVIEW`, `WAIT`, `HOLD`, `WATCH`,
    `BOOKED`, `AVOID`, `SKIP`), with the low-urgency groups (`HOLD` and below) collapsed to
    a count. Each card is **one line**: verb · symbol · price · the one number that
    matters for that verb (qty for buys, `wait_for_price` for WAIT, unrealized % for
    holds) · a short reason clause · a `Why?` disclosure. **No score, no grade, no badge
    pair, no reward:risk in Tier 1.**
    *Verify:* load `/reco` against a stubbed analysis and confirm a `BUY NOW` row shows a
    share count and a `WAIT` row shows a rupee level.

13. **Tier 2 — `Why?`.** The disclosure body reuses the existing `scoreStory(r, symbol,
    history)` function (reco.html:178) **unchanged**, prefixed by the two axes rendered as
    words, not numbers: "Business: strong (multi-year record). Price today: stretched." Map
    conviction/timing bands to words in JS; show the numeric axes only in Tier 3. When
    `conviction_basis === "single-period"`, say so plainly ("judged on one period only —
    no multi-year record available"), consistent with how `earningsStory` already
    discloses its yfinance caveat (plain.js:81).
    *Verify:* expanding `Why?` shows the axis sentence followed by the existing story text.

14. **Tier 3 — demote the table.** Wrap the current `<h2>Comparison dashboard</h2>` +
    `#results` + `#pfit` + `#analytics` blocks in a `<details>` labelled "Detailed view
    (all metrics, filters, sorting)". `render()`, `renderPfit()`, `renderAnalytics()`,
    `sortBy()`, `FILTERS` and `FILTER_UI` all stay **exactly as they are** — this is a
    wrapper, not a rewrite. Add a `call` column to the table so Tier 3 and Tier 1 can be
    reconciled.
    *Verify:* every existing filter and column sort still works inside the disclosure.

15. **Add the reco.html CSS-class guard test.** `tests/test_index_html_css.py:39` asserts
    every `class="..."` in `index.html` resolves to a defined CSS rule, but covers
    `index.html` only (confirmed). Add the parallel assertion for `reco.html` in the same
    file, since step 12 introduces a batch of new classes.
    *Verify:* `uv run pytest tests/test_index_html_css.py -q` passes.

16. **Full suite.** `uv run pytest -q` — 672 passed / 1 skipped baseline (per the last
    recorded run) plus the new tests, zero failures.
    *Verify:* no test file other than `tests/test_recoanalyzer.py` (append-only),
    `tests/test_index_html_css.py` (append-only) and the new
    `tests/test_reco_decision.py` is modified.

## Files Affected

| File | Action | Notes |
|------|--------|-------|
| `screener/recoanalyzer/decision.py` | CREATE | Pure conviction/timing/call/horizon functions; the only new module |
| `tests/test_reco_decision.py` | CREATE | Unit tests for every matrix branch and the horizon gate |
| `screener/recoanalyzer/engine.py` | MODIFY | `_analyze_one`: conviction inputs (step 3), position routing (6), new fields (5), `changed` (7); `analyze`: batch position load (4). **High blast radius** — imported by `web/app.py:957`, `cli.py`, and `tests/test_recoanalyzer.py` |
| `screener/web/static/reco.html` | MODIFY | Tiers 1–3 (steps 12–14). Largest diff; additive above, wrapper below |
| `screener/web/static/plain.js` | MODIFY | `GLOSSARY.call` only. **Shared with `index.html`** — additive changes only |
| `screener/web/app.py` | MODIFY | `RecoStateOut.positions` + `/api/reco/state` (step 10). **High blast radius** — 1025 lines, ~40 routes, `tests/test_web.py` + `tests/test_web_state.py` depend on it |
| `config.yaml` | MODIFY | `reco_analyzer.decision:` block (step 1) |
| `tests/test_recoanalyzer.py` | MODIFY | Append 3 tests; **existing 27 must not be edited** |
| `tests/test_index_html_css.py` | MODIFY | Append the reco.html class-resolution assertion |
| `screener/strategies/compounder.py` | READ | `quality_durability_score` (31), `durability_score` (127), `ocf_pat_check` (232) — call sites only, do not modify |
| `screener/monitor.py` | READ | `load_positions` (46), `evaluate_position` (159) — the single exit rulebook |
| `screener/core/risk.py` | READ | `size_position` (20) |
| `screener/shareholding.py` | READ | `pledge_veto` (58), `DEFAULT_PLEDGE_VETO_THRESHOLD_PCT` |
| `screener/core/features.py` | READ | Confirms `features["annual_financials"]` is already populated (274) — the no-new-fetch guarantee |
| `screener/recoanalyzer/repository.py` | READ | `record_snapshot` (83) accepts an arbitrary dict — no schema change needed |
| `screener/recoanalyzer/models.py` | READ | `Recommendation` is unchanged; `metadata["horizon"]` is the horizon source |
| `screener/fundamentals/valuation.py` | READ | `implied_exit_pe`, `pe_percentile`, `peg_ratio`, `pe_vs_sector_median` — already called in `engine.py` |

**High-blast-radius summary:** `engine.py`, `app.py`, and `plain.js` each have >3
consumers. `plain.js` is the sharpest risk because a regression there breaks the main
dashboard, not just `/reco` — hence additive-only.

## Code Conventions to Follow

- **Config access** (`engine.py:400`, `engine.py:117`): dotted attribute access with a
  `.get(key, default)` fallback for optional keys —
  `int(cfg.data.get("long_lookback_days", 2500))`,
  `float(cfg.get("shareholding", {}).get("pledge_veto_threshold_pct", DEFAULT_...))`.
  Weight maps come out via `ra.weights.as_dict()`. Do the same for `decision`.
- **Graceful degradation** (`engine.py:118–123`): wrap each optional enrichment in
  `try/except Exception: pass` with a comment naming exactly what degrades — "degrade
  gracefully — that symbol's PE percentile is just None". Never a bare `except` without
  that comment.
- **Honesty fields** (`narrative/__init__.py:62–68`, `engine.py:381–387`): when data is
  thin, emit both the neutral value **and** a `*_basis` / reason string explaining why.
  Never let a defaulted value read as a measured one.
- **Deterministic ordered rules** (`engine.py:520–583`, the `health` ladder): a flat
  `if/elif` chain with `HEALTH_ORDER`-style declared precedence and a full sentence
  assigned to a `*_reason` variable in every branch. `resolve_call` must follow this shape
  exactly, not a dict-dispatch or a scoring blend.
- **Reason strings are for humans**: full sentences with units and the actual numbers
  interpolated (`f"Up {gain_pct:+.1f}% since entry — it's risen further/faster than is
  comfortable to chase at this price."`). No bare metric names.
- **Errors**: `web/app.py` CRUD routes `raise HTTPException(404, f"no recommendation {rec_id}")`;
  long-running routes return `{"ok": False, "error": str(exc)[:300]}` after
  `log.exception(...)` (app.py:931). Match the neighbour.
- **Tests** (`tests/test_recoanalyzer.py`): `test_<behaviour>_<expected>` module-level
  functions, docstring stating the regression being locked, `rcfg`/`repo` pytest fixtures,
  a hand-rolled `StubProvider` class rather than `unittest.mock`, plain `assert`. No
  classes, no parametrize-heavy tables.
- **UI** (`reco.html`): CSS custom properties from the `:root` palette only — never a raw
  hex in a rule (`var(--green)` for gains, `var(--red)` for losses/exits, `var(--amber)`
  for warnings, `var(--accent)` for the single action colour). Badge classes are the
  one-letter set `g`/`b`/`a`/`r`/`n`. Rendering is template-string concatenation into
  `innerHTML` with a `$(id)` helper; no framework, no virtual DOM.
- **Comments carry the *why*, referencing the plan step** — the prevailing style in this
  repo is a multi-line comment naming the defect being fixed (e.g. "plan 11 step 34:
  `volume_score` previously omitted delivery % entirely here"). New non-obvious branches
  should carry the same, referencing this spec.

## Caveats and Risks

- **Blast radius — `engine.py::_analyze_one`.** It is a single ~490-line function
  returning one large dict consumed by `reco.html`, `build_analytics`, and 27 tests. The
  mitigation is strict: **add fields, change none.** Any test in
  `tests/test_recoanalyzer.py` needing an edit to pass is a signal the change went too
  far.
- **Two exit rulebooks is the main design risk.** If `resolve_call` reimplements sell
  logic instead of delegating to `monitor.evaluate_position`, the platform will emit
  contradictory advice for the same symbol on `/` and `/reco`. Plan 11 step 25/26
  deliberately split "trading" vs "core" rulebooks; a third one in `recoanalyzer` would
  undo that.
- **Uncalibrated weights presented as a decision.** The conviction/timing weights and the
  matrix thresholds are declared judgment with **no backtest**. `call_calibrated: False`
  must be emitted and surfaced in the UI. The existing `historical_evidence` block
  (`attach_evidence`, engine.py:600) is calibrated only when
  `flags.tracking_backtest` and a calibration artifact exist — do not blur the two.
  Presenting an uncalibrated `BUY NOW` to a retail user who "just reacts to calls" is the
  single most consequential honesty risk in this feature.
- **The retail simplification is the point and also the danger.** Hiding the score is
  requested and correct for the target reader, but it removes their ability to notice a
  thin-data call. Mitigation: the `Why?` disclosure must always state
  `conviction_basis` and the `call_calibrated: False` caveat, and Tier 1 must show a
  visible marker (not a hidden tooltip) when `conviction_basis == "single-period"`.
- **`quality_durability_score` returns `None` for most names.** It needs ≥3 years of
  annual financials; yfinance coverage for mid/small-cap NSE names is patchy, and the
  `StubProvider` used in tests supplies none. Expect `"single-period"` to be the common
  path — the weight-redistribution logic is therefore hot, not an edge case, and must be
  tested directly.
- **`monitor.evaluate_position` fetches OHLCV per position.** It calls
  `provider.get_ohlcv(...)` internally (monitor.py:167). For recommendations already in
  `positions.yaml` the symbol's history is already in the batch's `histories` dict, so
  this is a **duplicate fetch** — cached by `cache_ttl_hours`, so cheap in practice, but
  worth noting. Do not refactor `monitor.py` to accept a pre-fetched frame as part of this
  change; that is a separate, wider-blast-radius edit.
- **No IAM / cloud cost dimension.** This runs locally against yfinance/NSE. The only cost
  driver is provider API call volume, and this change adds **zero new fetches** except the
  `monitor` duplicate above.
- **`reco.html` is 449 lines of hand-written HTML+CSS+JS in one file.** Steps 12–14 will
  push it past ~700. That is acceptable for this codebase's conventions (`index.html` is
  1392 lines) but the file has no test coverage beyond the class-resolution check added in
  step 15 and the `plain.js` routing check. Manual verification against a real analysis is
  required, not optional.
- **Timezone/date handling.** `changed.since` comes from snapshot `as_of` strings
  (`str(df.index[-1].date())`). Do not introduce `datetime.now()` comparisons against
  them — the existing code consistently uses the last bar's date as "today", and mixing in
  wall-clock time would make the feed non-deterministic across a test run.

## Out of Scope

- Changing any component scoring function (`trend_score`, `momentum_score`,
  `volume_score`, `relative_strength_score`, `risk_quality_score`, `fundamental_score`,
  `_earnings_trend_score`) or the 10 existing `reco_analyzer.weights`.
- Removing or renaming `overall`, `health`, `verdict`, or any existing payload field.
- Backtesting or calibrating the new axes/thresholds. (Natural follow-on: feed
  `call` outcomes into `screener/validation.py`'s walk-forward harness the same way
  strategy auto-enablement uses it. Not this change.)
- The `RECOMMENDATION_ARCHITECTURE.md` proposal — SQLite registry, UUID identity, event
  sourcing, diff engine, `StrategyAllocationEngine`. Entirely separate; the `changed` feed
  here is a deliberately minimal read of existing snapshots, **not** a Recommendation Diff
  Engine, and should not be mistaken for a first step toward one.
- Refactoring `monitor.py` to accept pre-fetched OHLCV.
- Any change to `index.html`, the main dashboard, the scan pipeline, the narrative engine,
  TQS, or the importer.
- Portfolio-level construction changes: `_portfolio_fit` (engine.py:835) keeps filtering on
  `verdict in ("Strong Buy", "Buy", "Accumulate")`. Switching it to the new `call`
  vocabulary is a follow-on — doing it here would change shortlist output and break
  `test_portfolio_fit_flags_duplicates`.
- Notifications / push alerts on call changes (`notify.py` exists; wiring it is separate).
- Mobile-specific layout beyond the existing `viewport` meta tag.

## Open Questions

1. **Which capital figure sizes the position?** `size_position` needs `capital`,
   `risk_pct`, `max_position_pct`. `risk.py::_capital_for_book(cfg_risk, book)` (line 84)
   already resolves per-book capital for "trading" vs "core". Should a
   `BUY IN PARTS` / long-horizon call size off the **core** book's capital and a
   short-horizon `BUY NOW` off the **trading** book? That mapping is the intuitive one and
   this spec assumes it — confirm before implementing, because it directly changes the
   rupee number a retail user acts on.
2. **Should `WAIT` write to `watchlist.yaml`?** A time-poor user told "wait for ₹1,712"
   will not come back and check. The watchlist evaluation cycle already exists
   (`app.py:215`, plan 11 step 19) and would close the loop automatically. Auto-writing
   user-facing state from an analysis run is a side effect the current analyzer never has
   — offer it as an explicit button instead?
3. **Does `FeatureContext` expose the benchmark frame as `ctx.benchmark`?**
   `compounder.py:176` constructs `FeatureContext(benchmark=..., sector_rs=...,
   shareholding=...)`, so the field exists at construction — confirm the attribute is
   readable off the `ctx` that `engine.py::analyze` builds via
   `self.features.build_context(...)` before step 6 relies on it.
4. **Should conviction be recomputed every analysis?** By design it is slow-moving, but it
   is recomputed on every run, so provider noise in `annual_financials` could still make it
   twitch. Worth pinning conviction to the most recent snapshot unless the basis or a
   veto changes?
5. **What happens to a `SKIP`?** Auto-delete, keep and grey out, or move to an archive
   section? Silently keeping SKIPs in the list is what makes the current 13-column table
   overwhelming; deleting loses the service-performance analytics `build_analytics`
   depends on. This spec keeps them in a collapsed group — confirm that is right.
6. **Is 3 the right `tranche_count` for `BUY IN PARTS`,** and should the tranches be
   price-triggered (at declining levels) or time-spaced (monthly)? This spec emits a count
   and per-tranche qty only, with no trigger — the simplest thing that is still actionable.

## Acceptance Criteria

- [ ] `uv run pytest -q` passes with zero failures; the 27 tests in
      `tests/test_recoanalyzer.py` pass **without any edit to their bodies**.
- [ ] `screener/recoanalyzer/decision.py` contains no I/O, no provider access, and no
      import from `engine.py`; every threshold is read from `cfg.reco_analyzer.decision`.
- [ ] Every analyzed result carries `conviction`, `conviction_basis`, `timing`,
      `horizon_class`, `call`, `call_reason`, and `call_calibrated: False`.
- [ ] `conviction_basis` is `"multi-year"` **only** when `quality_durability_score`
      returned non-None; otherwise `"single-period"`, with the durability weight
      redistributed rather than filled with a neutral value.
- [ ] A `long term` recommendation up 40% from entry does **not** receive a
      timing-driven downgrade; the otherwise-identical `swing` recommendation does. One
      test asserts exactly this pair.
- [ ] No symbol present in `positions.yaml` ever receives a buy-side `call`; its call is
      derived from `monitor.evaluate_position`, and `recoanalyzer` contains no independent
      exit rule.
- [ ] Every `BUY NOW` / `BUY IN PARTS` carries `size.qty > 0`; every `WAIT` carries a
      non-null `wait_for_price`.
- [ ] A pledge veto or sub-threshold ADTV forces `call == "SKIP"` regardless of any score.
- [ ] `/reco` renders an action list above the fold showing one verb and one number per
      row, with no score, grade, or badge pair in Tier 1.
- [ ] The full metrics table, all 12 filters, column sorting, portfolio fit, and service
      analytics remain reachable and functional inside the "Detailed view" disclosure.
- [ ] `single-period` conviction and `call_calibrated: False` are both visibly disclosed
      in the UI — not only in a `title` tooltip.
- [ ] `plain.js` changes are additive; `index.html` renders unchanged and
      `test_plain_js_served_at_root_relative_path` passes.
- [ ] `tests/test_index_html_css.py` asserts class resolution for `reco.html` as well as
      `index.html`.
- [ ] `git diff --stat` touches only the 9 files listed as CREATE/MODIFY above.
