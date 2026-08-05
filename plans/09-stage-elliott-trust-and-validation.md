# Plan 09 — Stage + Wave: Trust, Calibration, and Validation

## Summary

Close the **remaining** gaps in the Stage + Wave (formerly "Stage + Elliott") Confluence
output, fix two real defects found while researching it, and answer the standing question
*"why is this marked heuristic · not backtested?"* with a researched verdict.

**Read this first — it reframes the request.** The 20-item feedback this plan responds to
describes output that **the current `main` no longer produces**. Plan 07 shipped (commit
`37c2fb9`) and already fixed roughly half the list: scores are clamped to `[5, 95]`
(`evidence.py:166`, `confidence.py:23`, `__init__.py:173-188`), `risk_score` cannot reach 0
(`__init__.py:189`, floor 5), the six stage-health metrics are computed
(`stage_health.py:115-122`), the three trend horizons exist (`trend.py:66-72`), evidence
carries per-factor contribution weights (`evidence.py:68-83`), corrections are classified
into named kinds (`correction.py`), and `tests/narrative/test_honesty_invariants.py` enforces
the no-100%/no-0 rule at CI. **`Confidence: 100%`, `Risk: 0`, and `Confluence: 100` are
already unreachable** — verified by running the suite (63 passed).

So this plan does **not** redo plan 07. It covers the **nine items genuinely still missing or
half-done**, **two defects**, and the **validation research**. Companion plan
**`plans/10-heuristic-backtest.md`** implements the backtest that makes the feature viable and
gives the `heuristic · not backtested` tag a mechanism to honestly come off; **Step 2 of this
plan is a hard precondition for it.**

No new indicators, LLM calls, randomness, or ML model — the plan-06/07 style contract binds.

---

## The two defects (found during research, not in the original feedback)

1. **A currently-red test.** `tests/narrative/test_honesty_invariants.py:62-63` calls
   `Path.read_text()` with no encoding; on Windows (cp1252) it dies on the UTF-8
   `index.html`, which contains `·` and `—`. **The honesty guardrail is not actually running
   on this machine.** Step 1.

2. **A look-ahead defect in shipped output.** `__init__.py:104-110` derives `trend_direction`
   from **today's** `sma150_slope_pct`, then passes that single value to
   `label_legs(daily_pivots, trend_direction)`, which labels **every historical leg** with it
   (`waves.py:39-40`). A leg from 200 sessions ago is classified using today's trend.
   Everything downstream of `summarize_history(daily_legs)` — `trend_quality`,
   `longest_impulse_pct`, and the `deep` threshold in `correction.py:25` — is contaminated
   with future information. Step 2.

---

## Feedback triage — all 20 items, with evidence

Verified by reading the code and running `uv run pytest tests/narrative -q`.

| # | Feedback item | Status | Evidence |
|---|---|---|---|
| 1 | Replace `Unknown` trend values | **PARTIAL** | `trend.py:19` `_label(None)` → `"Unknown"`. `long_term` has a monthly→weekly→daily fallback (`trend.py:37-41`) but **`intermediate` reads weekly only, with no fallback** (`trend.py:42`), and `short_term` is `Unknown` whenever there are <2 pivots (`trend.py:43`). Also `__init__.py:58-60` defaults and the JS `|| 'Unknown'` at `index.html:653`. |
| 2 | Never 100% / perfect scores | **DONE** | Clamped `[5,95]` in `evidence.py:166`, `confidence.py:23`, `__init__.py:173-188`; `confluence_max: 95` in config. Enforced by `test_no_exposed_score_hits_the_extremes`. *Residual:* `confluence.py:28` returns `0.0` on the no-views path; `confidence_reducers` (`rating.py:73`) is computed but never rendered. |
| 3 | Risk should never be zero | **PARTIAL** | Never 0 (`risk_score = 100 - narrative_score`, `__init__.py:189`, so ≥5) — but a **pure inverse of the narrative score, not a risk model**. Perfectly anti-correlated with `narrative_score`, so it carries **zero additional information**. No market / liquidity / execution / gap / event component, no category. |
| 4 | Populate Stage Health metrics | **6 of 7** | `stage_health.py:115-122` returns six. **`pullback_quality` absent.** |
| 5 | Separate Trend Quality from Entry Timing | **PARTIAL** | `rating` (structure, `rating.py:25`) and `action` (`rating.py:92`) already separate. **No "Current Opportunity" between them.** |
| 6 | Improve Elliott Wave reporting | **PARTIAL** | `waves.py:85` gives primary label + confidence + one alternate + note. **Missing: per-count invalidation, why-selected, why-rejected.** Alternate confidence is `min(max(100-conf,5), max(conf-5,5))` (`waves.py:109`) — arithmetic, not evaluated. |
| 7 | Replace raw statistics with insights | **MOSTLY DONE** | `history.py:62` emits a `trend_quality_note` conclusion; "21 impulse legs and 20 corrective legs" is not producible. *Gap:* `avg_impulse`/`avg_correction` computed (`history.py:24-31`) but **not returned**; no continuation rate or smoothness. |
| 8 | Actionability of `Wait` | **MOSTLY DONE** | `action_conditions`, `primary_driver`, `action_disclaimer` exist (`rating.py:172-178`), rendered on both surfaces. *Gap:* the `Wait`/`else` branch conditions are generic prose (`rating.py:170`) with **no price or volume numbers**. |
| 9 | Stock-specific timelines | **PARTIAL** | `horizons`/`timeline` come from `STAGE_PLAYBOOK` (`stage.py:42-91`) — **per-stage constants**. `stage.py:56` is literally *"Advances typically run months to multiple years"*. No review frequency. |
| 10 | Technical Thesis Summary Card | **MISSING** | No such field or render block. |
| 11 | Rank evidence by contribution | **DONE** | `CHECK_WEIGHTS` (`evidence.py:68-83`), `contributions` + `weighted_evidence` (`evidence.py:151-163`), rendered at `index.html:721`, covered by `test_evidence_weights.py`. |
| 12 | Internal consistency validation | **PARTIAL** | Invariants asserted **in tests only**. **No runtime validator.** |
| 13 | Healthy pullback vs trend failure | **4 of 5** | `correction.py` returns four classes. **`Trend Weakening` absent.** |
| 14 | Improve breakout guidance | **PARTIAL** | `confirmation_levels` is `{high_52w, generic description}` (`__init__.py:231-234`). **Missing: exact level, volume multiple, max chase %, pullback alternative, R/R now vs breakout.** |
| 15 | Multi-timeframe interpretation | **MOSTLY DONE** | Three horizons, `dominant_timeframe`, `trend_aligned`, `confluence_factors` all present and rendered as chips. *Gap:* the per-timeframe `views` dict (`__init__.py:119-134`) is **not exported**. |
| 16 | "Why This Stock?" section | **MISSING** | No such field. |
| 17 | Opportunity Score separate from Technical Score | **MISSING** | Only structure-side scores exist. No `opportunity_score`, no `execution_quality`. |
| 18 | Standardize explainability (5 questions) | **PARTIAL** | `rating_rationale` answers all five (`rating.py:68-84`). *Gap:* only the **rating** has it; `action`/`correction`/`wave_read` don't. Only `why` is rendered (`index.html:707`). |
| 19 | Portfolio relevance | **MISSING** | No New Position / Add on Pullback / Hold / Partial Booking / Watchlist guidance. |
| 20 | Elliott backtesting research | **THIS PLAN + PLAN 10** | Plan 08 was written but **never implemented**: no `calibrate.py`, no `NarrativeResult.calibrated`, no config block, `rating.py:176` hardcodes `False`. Research is Step 11; the backtest is plan 10. |

**Net: 3 done, 8 partial, 5 missing, plus 2 defects and the research deliverable.**

---

## Tech Stack Notes

This is a Python 3.12 momentum screener (pandas + yfinance + a stdlib-`http.server`
dashboard), **not** the FastMCP/Athena/Octopus stack the planning skill assumes. What binds:

- **`uv` for every Python command** (`CLAUDE.md` §5).
- **`asdict` serialization boundary.** `pipeline.py:261` does `asdict(narrative)`. Every new
  `NarrativeResult` field must be a dataclass, plain `dict`, `list`, or scalar — a custom
  class breaks serialization, and it surfaces far away in the web layer.
- **Determinism is a hard contract.** No LLM, no randomness, no new indicators in
  `screener/narrative/*` — everything derives from the already-computed
  `snapshot`/`stage`/`leg`. New thresholds go in `config.yaml`, never inline.
- **Thresholds are literature priors, not fitted.** Until plan 10 runs, every number stays
  labelled a prior.
- **Windows / cp1252.** `Path.read_text()` defaults to the OS codepage; UTF-8 assets need
  `encoding="utf-8"`. Cause of the red test.
- **Two render surfaces, always in sync.** `cli.py::cmd_narrative` and
  `index.html::renderNarrative()` both consume `narrative_index`. A field added for one but
  not the other silently disappears rather than erroring.

---

## Implementation Steps

Ordered by dependency. Steps 1–2 are the defects; 3 is a rename; 4–10 close the gaps; 11 is
the research write-up (no code) and can run in parallel with anything.

### 1. Fix the red test (`encoding="utf-8"`)

- **Do:** in `tests/narrative/test_honesty_invariants.py:62-63`, change both `read_text()`
  calls to `read_text(encoding="utf-8")`. Then `grep -rn 'read_text()' tests/ screener/` and
  fix any other bare call on a UTF-8 asset.
- **Acceptance signal:** `uv run pytest tests/narrative -q` → **64 passed, 0 failed**
  (baseline today: 63 passed, 1 failed).

> First because the honesty invariants are the guardrail every later step relies on, and on
> Windows that guardrail is currently not running. Fix the alarm before changing the wiring.

### 2. Fix the look-ahead in `label_legs` — **precondition for plan 10**

- **Do:** in `screener/narrative/__init__.py`, stop passing a single scalar
  `trend_direction` derived from the final bar. Instead pass the **SMA-150 slope series** (or a
  small lookup) so `label_legs` can resolve, for each leg, the slope **as of that leg's own
  `end.date`**. In `waves.py::label_legs`, replace the `trend_direction` scalar comparison
  (L39-40) with a per-leg lookup. The slope series is already computed inside
  `compute_snapshot` — **retrieve it, do not recompute it** (an indexing change, not a new
  indicator).
- Keep the existing no-known-direction fallback (`waves.py:44-48`) for legs whose end date
  predates a valid slope.
- **Expect values to move.** `trend_quality`, `longest_impulse_pct`, correction classes, and
  any golden expectations pinned to them will shift. That is the fix working: the old numbers
  were wrong.
- **Acceptance signal:** new test in `tests/narrative/test_waves.py` — construct a history
  whose slope is **negative early and positive late**; assert an early counter-to-early-trend
  leg is labelled using the **early** slope, not the final one. A second test asserts
  `label_legs` output is unchanged when the slope is constant throughout (proving the change
  is scoped to the varying case). Update any golden expectations in the same commit, with the
  old/new values noted in the message.

> Pulled forward from "research finding" to Step 2 by decision: it is a correctness bug in
> shipped output **and** a hard precondition for plan 10. Backtesting contaminated features
> produces falsely good results, which is strictly worse than not backtesting.

### 3. Honesty relabel: `Elliott (heuristic)` → `Wave leg (heuristic)`

- **Do:** change the **user-facing label only** — `index.html:709` and the CLI's `Wave:` line
  (`cli.py:227-230`). Add a tooltip/legend line stating plainly: *a two-state leg classifier
  (impulse = trend-aligned, corrective = counter-trend), not a rule-validated Elliott wave
  count.* Update the dashboard legend at `index.html:191`.
- **Do not** rename modules, functions, config keys, or plan titles — `waves.py`,
  `wave_read`, `primary_wave` all stay. Churn without benefit.
- **Acceptance signal:** `grep -n "Elliott" screener/` returns only docstrings/comments that
  explain what the engine is *not*, never a user-facing claim. Add the assertion to
  `test_honesty_invariants.py::test_cli_and_dashboard_render_the_qualifier`.

### 4. Eliminate `Unknown` trends (item 1)

- **Do:** in `trend.py`, change to `trend_status(views, leg, snapshot=None)` and add a
  moving-average-structure fallback:
  - `intermediate`: fall back weekly → monthly → daily stage (mirroring `long_term`'s chain
    at L37-41) before giving up.
  - Final fallback for **any** horizon: sign of `snapshot["sma150_slope_pct"]` against
    `config.yaml stage_analysis.slope_flat_eps_pct` → `up`/`down`/`sideways`.
  - `Unknown` stays reachable **only** when `sma150_slope_pct` itself is absent — and then the
    surfaces render *"insufficient history"*, never the bare word.
- Update the call site `__init__.py:137` to pass `snapshot`.
- Change `index.html:653` `_chip` fallback from `'Unknown'` to `'insufficient history'`.
- Fix `confluence.py:28`: the no-views branch returns `0.0`, violating the ≥5 floor — clamp it.
- **Acceptance signal:** `tests/narrative/test_trend.py` — a `views` dict with **no** weekly
  key plus a positive-slope snapshot yields `intermediate == "Uptrend"`. Extend
  `test_honesty_invariants.py` with
  `assert "Unknown" not in (n.trend_long, n.trend_intermediate, n.trend_short)`.

### 5. Add the two missing classifications (items 4, 13)

- **`pullback_quality`** — seventh metric in `stage_health.py`'s return dict, from inputs
  already local to that function: pullback depth vs `history["longest_impulse_pct"]`, whether
  the 150-MA is rising (`slope`), whether price holds above `sma150`, whether volume is
  contracting on the dip (`rel_vol`). Neutral 50 when the current leg is not corrective —
  matching the module's degrade-to-50 discipline and the Stage-4 `base_quality = 20.0`
  precedent for "semantically N/A".
- **`Trend Weakening`** — fifth class in `correction.py`, sitting between `Healthy Pullback`
  and `Potential Trend Failure`: deep-ish pullback **but** the 150-MA still rising and
  unbroken (trend intact, degrading). Insert **after** the `stage in (3,4)` check and
  **before** `rising_ma and not deep` so existing classifications don't shift.
- Render both: `index.html:720` and the CLI health line (`cli.py:214`).
- **Acceptance signal:** `test_stage_health.py` asserts **seven** keys, all in `[0,100]`;
  `test_correction.py` gains a `Trend Weakening` case **and** keeps the existing four cases
  returning their original labels (regression).

### 6. Build a real risk model (item 3)

- **Do:** new `screener/narrative/risk.py` —
  `assess_risk(stage, snapshot, leg, history, health, cfg) -> dict` returning
  `{score, category, components, components_missing, dominant_risk, why}`:
  - `score`: 0–100, clamped `[5,95]`.
  - `category`: `Very Low` | `Low` | `Moderate` | `High` | `Very High` from config'd cuts.
  - `components`: named weighted breakdown so the number is explainable —
    *market* (backdrop, reuse `screener/regime.py`), *volatility* (`snapshot["atr_pct"]`),
    *liquidity* (volume from `snapshot`), *gap* (extension above `sma150`, the same input
    `stage_health.py:52` uses), *event* (earnings proximity via `screener/earnings.py`),
    *structural* (stage + `distribution_risk` from `health`).
  - **Missing inputs:** drop that component, **renormalize the surviving weights**, and name
    the omission in both `components_missing` and `why`. Renormalizing keeps scores comparable
    across symbols, which matters for a screener that ranks; naming the omission keeps it
    honest.
  - Never compute a new indicator to fill a gap.
- Add `narrative.risk:` to `config.yaml` (component weights + category cuts), commented as
  literature priors like `narrative.health`.
- Replace `__init__.py:189` with `assess_risk(...)`. **Keep the field name `risk_score` and
  its direction** (high = worse, unchanged from today), so `index.html:225`'s "Sort: Risk"
  still means "riskiest first" and no saved state migrates. Add `risk_category` and
  `risk_components`. Note the changed *derivation* in `CHANGES_LOG.md`.
- **Acceptance signal:** `tests/narrative/test_risk.py` — score always `[5,95]`; an
  all-inputs-missing snapshot yields a mid-range score with every omission named (not a crash,
  not 0); a Stage-4 + high-ATR + thin-volume case scores strictly higher than a Stage-2 +
  low-ATR + liquid case; weights renormalize to 1.0 when a component drops.

### 7. Separate Technical Quality from Current Opportunity (items 5, 17)

- **Do:** new `screener/narrative/opportunity.py` —
  `build_opportunity(ctx, health, risk, trend, correction, cfg) -> dict` returning
  `{opportunity_score, execution_quality, opportunity_rating, why, what_would_improve}`:
  - **Technical Quality** (exists: `structural_quality` / `rating`) — *is this a good trend?*
  - **Current Opportunity** (new) — *is now a good time to act?* From `base_quality`,
    `breakout_readiness`, `pullback_quality`, extension above the 150-MA (penalise chase),
    and `risk.score`.
  - **Execution Quality** (new) — *how cleanly can this be entered?* Liquidity proxy from
    volume, ATR-based stop distance, gap risk.
- Both clamped `[5,95]`. `opportunity_rating` from a fixed vocabulary
  (`Excellent`|`Good`|`Fair`|`Poor`|`Avoid`), mirroring `rating.py::RATINGS`.
- **Acceptance signal:** `tests/narrative/test_opportunity.py` proves the split is real —
  a **Stage-2, high-evidence, 40%-extended** case yields
  `rating == "Very Strong Technical Structure"` **while** `opportunity_rating` is `Poor` or
  worse and `action` is not `Buy`. That is exactly the "strong structure, bad entry" case from
  the feedback.

### 8. Enrich the wave report and history insights (items 6, 7, 15)

- **`waves.py::wave_read`** — add to each count: `invalidation` (the level that kills that
  specific count — prior swing low from `leg.start.price` for an up-impulse read, prior swing
  high for a corrective read), `why_selected`, and `why_not_primary` on each alternate. All
  from geometry already on `WaveLeg` — no new computation.
- **Fix the decorative alternate confidence.** Replace `waves.py:109`'s arithmetic with an
  **independent** score over the same named criteria as the primary (trend alignment, size vs
  prior leg, fib-ratio proximity), then normalise the pair to sum ≤95. **If the alternate
  scores higher, let it become the primary** — that is the point of ranking. Docstring notes
  this ranks a two-state classifier, not Elliott rule conformance. (This is also what makes
  the ranking testable at all — see plan 10's Out of Scope.)
- **`history.py`** — return the discarded `avg_impulse_pct`/`avg_correction_pct` (L24-31) plus
  `trend_smoothness` (dispersion of impulse leg sizes; lower = smoother) and
  `continuation_rate` (share of corrective legs historically followed by a new
  trend-direction impulse). Both from the existing `legs` list.
- **`__init__.py`** — export the per-timeframe `views` as `timeframe_views` so Monthly/Weekly/
  Daily each show individually (item 15). Already a plain nested dict; `asdict`-safe.
- **Acceptance signal:** `test_waves.py` — every count carries non-empty `invalidation` and
  `why_selected`/`why_not_primary`; a constructed case where the alternate scores higher
  actually swaps into primary. `test_history.py` asserts the new keys and
  `continuation_rate ∈ [0,1]`.

### 9. Actionability, timelines, breakout, portfolio role, thesis card (items 8, 9, 10, 14, 16, 18, 19)

All output/composition layer, sharing one test surface, so they land together.

- **Breakout guidance (14)** — replace `__init__.py:231-234`'s generic `confirmation_levels`
  with concrete numbers from `snapshot`: `{breakout_level, required_volume_multiple (from
  narrative.health.vol_expansion), max_chase_pct, pullback_entry_level (the sma150),
  rr_at_current, rr_at_breakout}`. R/R uses the ATR-derived stop already implied by the stage
  playbook — do not invent a new stop model.
- **Stock-specific timelines (9)** — new `screener/narrative/timelines.py`. Measure this
  stock's own median impulse/correction **durations** from the `legs` list (each `WaveLeg`
  carries `start.date`/`end.date`), and emit `{short_term_expectation,
  intermediate_duration, long_term_horizon, review_frequency, source, bars}`. **Report in
  weeks** (readable) with the raw **bar count** in `bars` for the hover. Fall back to
  `STAGE_PLAYBOOK` horizons only when legs are too few, with
  `source: "measured" | "stage prior"` so a generic timeline never masquerades as
  stock-specific.
- **Wait-actionability (8)** — in `rating.py::build_action`, quantify the `Wait` and `Stage 1`
  branch conditions using `snapshot["sma150"]`, `high_52w`, and the volume multiple. Every
  `conditions_to_change` entry reads *"close above ₹X on >Nx volume → Buy"*, not prose.
- **Portfolio role (19)** — add `portfolio_role` to `build_action`: one of `New Position` |
  `Add on Pullback` | `Hold Existing` | `Partial Profit Booking` | `Watchlist`, keyed off
  `(stage, opportunity_rating, extension, correction)` — **the modulators directly, never the
  `action` string**, so it survives a plan-10 demotion of the verb. Docstring states plainly
  that this is a **deterministic re-presentation for portfolio context, not an independent
  signal**, and that the engine does not read `positions.yaml`.
- **Standardized explainability (18)** — extract the five-question shape already in
  `rating.py:68-84` into a helper (new `explain.py`) and apply it to `action`, `correction`,
  `wave_read`, and `opportunity`, each carrying `why` / `supporting` / `contradicting` /
  `what_would_increase_confidence` / `what_would_invalidate`. **Render `confidence_reducers`
  and `what_would_improve`** — computed today and thrown away.
- **Why This Stock? (16)** — `why_this_stock: list[str]`, the top three entries from
  `evidence["contributions"]` (already weight-sorted, `evidence.py:111-123`) in plain
  language. Assembly, not new logic.
- **Technical Thesis Summary Card (10)** — `thesis_summary: dict` assembled **last** in
  `analyze_narrative`, with the eleven requested keys: overall rating, recommended action,
  opportunity rating, stage + health, wave context, primary thesis, biggest risk (from
  `risk.dominant_risk`), ideal entry, invalidation level, overall confidence.
  **Assembly only — it must reference existing fields, never recompute.**
- **Acceptance signal:** `test_compose.py` + new `test_thesis.py` — `thesis_summary` has all
  11 keys non-empty for `make_uptrend()` and `make_downtrend()`; each value is **identical** to
  the source field it summarises (proving no recomputation); `why_this_stock` ≤3 entries;
  `timelines["source"] == "measured"` on a fixture with enough legs.

### 10. Runtime consistency validator (item 12)

- **Do:** new `screener/narrative/validate.py` —
  `validate_narrative(result) -> list[str]`, returning violated-rule names:
  1. no exposed score outside `[5, 95]`;
  2. `risk_score` never 0, never absent;
  3. `action_calibrated is False` ⇒ non-empty disclaimer present;
  4. `rating` in the Strong/Very Strong tiers ⇒ **either** `trend_short != "Downtrend"`
     **or** `trend_conflict_note` non-empty (the divergence must be *explained*, not absent —
     plan 07 is explicit that showing the tension is correct and collapsing it is the
     regression);
  5. `action == "Wait"` ⇒ `opportunity_score` not top-tier;
  6. no trend horizon is the bare string `"Unknown"`;
  7. every score with a `why` has a non-empty one;
  8. no user-facing field claims a validated Elliott count (guards Step 3).
- **Warn in production, fail in tests.** `pipeline.py` calls it where `narrative_index[sym]`
  is assigned, logs violations, and attaches them as `consistency_warnings`. A hard raise
  would kill an entire scan over one symbol's edge case. **No config flag** — the two
  behaviours are the production call site and the test assertion, not a setting.
- **Acceptance signal:** `test_validate.py` — a hand-built contradictory record (rating
  `Very Strong`, `trend_short` `Downtrend`, empty conflict note, `risk_score` 0) returns ≥3
  named violations; every fixture in `test_honesty_invariants.py` returns **zero**. Add the
  zero-violations assertion to `test_narrative_end_to_end.py` so regressions fail CI.

### 11. Research write-up (item 20)

Deliverable: **`plans/09-RESEARCH-elliott-validation.md`** (no code). The findings are
established below; this step writes them up with per-limitation verdicts and file:line
citations, and marks `plans/08-narrative-calibration.md` as **superseded by plan 10**.

- **Acceptance signal:** the file exists; each of the seven candidate limitations has an
  explicit applies/does-not-apply verdict with a citation; the "what can be validated today"
  table maps each row to a plan-10 phase.

---

## Files Affected

| File | Action | Notes |
|------|--------|-------|
| `tests/narrative/test_honesty_invariants.py` | MODIFY | Step 1 — `encoding="utf-8"`, fixes the red test. Also gains no-`Unknown`, no-Elliott-claim, and zero-violations assertions. |
| `screener/narrative/waves.py` | MODIFY | **Step 2 (defect)** — per-leg slope lookup replacing the scalar `trend_direction` (L39-40). Step 8 — invalidation/why fields, independent alternate ranking (L109). |
| `screener/narrative/__init__.py` | **MODIFY — high blast radius** | Steps 2,4,6,7,8,9 — the `NarrativeResult` dataclass and the sole `analyze_narrative()` orchestrator. Every field addition lands here; keep all new fields dataclass/dict/list/scalar or `asdict` at `pipeline.py:261` breaks. |
| `screener/web/static/index.html` | MODIFY | Steps 3,4,5,9 — wave relabel (L709) + legend (L191), `_chip` fallback (L653), stage-health line (L720), thesis card + opportunity/risk chips in `renderNarrative()` (L659-733). |
| `screener/cli.py` | MODIFY | Steps 3,5,9 — wave relabel (L227-230), seventh metric (L214), thesis card, portfolio role, timelines. |
| `screener/narrative/trend.py` | MODIFY | Step 4 — `intermediate` fallback chain + MA-structure final fallback; new `snapshot` param. |
| `screener/narrative/confluence.py` | MODIFY | Step 4 — clamp the no-views `0.0` to the `[5,95]` floor. |
| `screener/narrative/stage_health.py` | MODIFY | Step 5 — seventh metric `pullback_quality`. |
| `screener/narrative/correction.py` | MODIFY | Step 5 — fifth class `Trend Weakening`. |
| `screener/narrative/risk.py` | **CREATE** | Step 6 — multi-component risk model with renormalization. |
| `screener/narrative/opportunity.py` | **CREATE** | Step 7 — opportunity + execution quality. |
| `screener/narrative/history.py` | MODIFY | Step 8 — return discarded averages + smoothness + continuation rate. |
| `screener/narrative/timelines.py` | **CREATE** | Step 9 — stock-measured durations in weeks, with `source` provenance. |
| `screener/narrative/explain.py` | **CREATE** | Step 9 — the shared five-question helper. |
| `screener/narrative/rating.py` | MODIFY | Step 9 — quantified `Wait`/Stage-1 conditions, `portfolio_role`. |
| `screener/narrative/compose.py` | MODIFY | Step 9 — thesis card + "Why this stock" sentences. |
| `screener/narrative/validate.py` | **CREATE** | Step 10 — runtime consistency rules. |
| `screener/pipeline.py` | MODIFY | Step 10 — call the validator at the `narrative_index[sym] = asdict(...)` assignment (L261). |
| `config.yaml` | MODIFY | Steps 6,7,9 — new `narrative.risk`, `narrative.opportunity`, `narrative.timelines` blocks, commented as literature priors like `narrative.health`. |
| `plans/08-narrative-calibration.md` | MODIFY | Step 11 — mark superseded by plan 10. |
| `plans/09-RESEARCH-elliott-validation.md` | **CREATE** | Step 11 — the research deliverable. |
| `CHANGES_LOG.md` | MODIFY | The `risk_score` derivation change, the wave relabel, the look-ahead fix and its value shifts. |
| `tests/narrative/test_{trend,stage_health,correction,waves,history,compose}.py` | MODIFY | Extend existing suites; Step 2 shifts some golden expectations. |
| `tests/narrative/test_{risk,opportunity,thesis,validate}.py` | **CREATE** | New suites. |
| `screener/stage.py` | **READ ONLY** | `STAGE_PLAYBOOK`/`_NEUTRAL_HORIZONS` are the timeline fallback. Do not change the classifier — plan 05's tests pin it. |
| `screener/narrative/evidence.py` | **READ ONLY** | `contributions` already weight-sorted; Step 9 consumes it. Weights are plan 10's to refit. |
| `screener/{regime,earnings}.py`, `screener/core/utils.py` | **READ ONLY** | Risk-component inputs. Reuse, don't duplicate. |

**High-blast-radius warning:** `screener/narrative/__init__.py` is the package's import hub
(14 sibling imports, L14-27) and sole writer of `NarrativeResult`. Six steps touch it. Land
steps **one at a time**, running `uv run pytest tests/narrative -q` between each.

---

## Code Conventions to Follow

From the existing code, not invented.

- **Module docstring declares what it does *not* do.** Follow `stage_health.py:1-5`:
  > *"six 0-100 scores comparable across symbols, each a pure normalization of fields already
  > in `snapshot`/`stage`/`history`. No new indicators… A missing/NaN input degrades that
  > metric to a neutral 50, never a crash."*

- **Builder shape:** pure function, context/primitives in, plain `dict` out, `cfg` last
  (`stage_health.py:26`, `correction.py:9`, `rating.py:25`):
  ```python
  def stage_health(stage, snapshot: dict, leg, history: dict, cfg) -> dict:
  ```

- **Config access with a prior fallback**, never a bare magic number (`stage_health.py:21-32`):
  ```python
  def _health_cfg(cfg):
      n = cfg.narrative if cfg.get("narrative") else None
      return n.health if n and n.get("health") else None
  ...
  vol_exp = float(h.vol_expansion) if h else 1.2
  ```

- **NaN-safe reads — the `v == v` idiom**, not `math.isnan` (`stage_health.py:16-18`):
  ```python
  v = snapshot.get(key)
  return v if (v is not None and v == v) else None  # v==v filters NaN
  ```

- **Honesty clamp on every exposed score** (`evidence.py:165-166`, `confidence.py:22-23`):
  ```python
  # clamped [5,95] — never a false-certain 0/100 (Phase 2 honesty cap)
  "evidence_score": round(min(95.0, max(5.0, combined * 100)), 1),
  ```

- **Fixed label vocabularies as module constants** so tests can pin them (`rating.py:13-22`).
  New vocabularies (`opportunity_rating`, `risk_category`, `portfolio_role`) follow suit.

- **`# ponytail:` for a deliberate prior/shortcut, naming the ceiling** (`evidence.py:65-67`):
  ```python
  # ponytail: literature-prior contribution weights, same spirit as rating.py's
  # thresholds — a ranking/explanation device, not backtested.
  ```

- **Tests:** `tests/narrative/test_<module>.py`, plain `pytest`, fixtures from
  `tests/conftest.py` (`make_uptrend`, `make_downtrend`, `make_bull_benchmark`),
  `@pytest.mark.parametrize` over pre-computed results for invariants
  (`test_honesty_invariants.py:25-28`). Run `uv run pytest tests/narrative -q`.

- **Errors: degrade to neutral and continue; never raise out of a builder.**
  `__init__.py:85-90` swallows a failed per-timeframe classify to `stage = None` rather than
  aborting the symbol. The validator follows this — warn, don't raise.

- **Logging:** this package doesn't log; `pipeline.py` owns scan-level output. Validator
  warnings go there, not inside builders.

---

## Research: why it was marked "heuristic · not backtested"

The verdict up front, because it reframes the question: **the label is accurate, but not for
the reason the question assumes.** The blocker is not that Elliott Wave is too interpretive
to test. It is that

1. **plan 08 — the calibration plan — was written and never implemented**, so nothing in the
   narrative engine has been backtested (`rating.py:176` hardcodes `"calibrated": False`;
   there is no `screener/narrative/calibrate.py`); and
2. **what is displayed as "Elliott" is not an Elliott engine.** `waves.py::label_legs`
   assigns two labels — `impulse` if the leg agrees with the SMA-150 slope, `corrective`
   otherwise (L39-48). No wave numbering (1-2-3-4-5 / A-B-C), no rule validation, and
   `fib_ratio_to_prior` is explicitly descriptive, *"not as a rule the count must satisfy"*
   (L1-7). The code is honest; the dashboard label `Elliott (heuristic)` (`index.html:709`)
   oversells it. Hence Step 3.

Plus **one real defect** independent of calibration — limitation 3 below, now Step 2.

### Per-limitation verdict

| # | Candidate limitation | Applies? | Why it does / doesn't block backtesting | Reducible? |
|---|---|---|---|---|
| 1 | Subjective wave counting (multiple valid interpretations) | **No — not the blocker** | Real for genuine Elliott, but this engine has no counts to be subjective about: 2 labels from 1 deterministic rule (`waves.py:39-48`). Same input always gives the same label. | N/A — already objective, just far less expressive than Elliott. |
| 2 | Non-deterministic algorithms that change with future price action | **Yes — partly** | `find_zigzag` confirms a pivot only once price reverses by `zigzag_pct` (5.0). The **final pivot is always provisional**, so the current leg's `kind` — and hence `primary_wave`, `trend_short`, correction class, `action` — can **repaint** as bars arrive. Not fatal, but a naive backtest scores labels the engine couldn't have known live. | **Yes.** Mark the last pivot `confirmed: False` and exclude unconfirmed legs from scored decisions, **and** enforce point-in-time evaluation (plan 10 Phase 3). Do both. |
| 3 | Look-ahead bias from pivot identification | **Yes — live defect** | Two sources. (a) Zigzag confirmation lag, above. (b) **The bug:** `__init__.py:104-110` derives `trend_direction` from **today's** slope, then `label_legs` labels **every historical leg** with it (`waves.py:39-40`). Everything downstream of `summarize_history` — `trend_quality`, `longest_impulse_pct`, `correction.py:25`'s `deep` threshold — is contaminated. **Must be fixed before any calibration run** or plan 10 fits on leaked data. | **Yes, fully** — Step 2. Label each leg with the slope as of its own end date. An indexing change, not a new indicator. |
| 4 | Lack of explicit machine-readable Elliott rules | **Yes — completely** | Zero rules exist. None of the three hard rules (wave 2 doesn't retrace >100% of 1; wave 3 isn't the shortest impulse; wave 4 doesn't overlap wave 1) is implemented, so there is no rule-conformance to score and no way to reject an invalid count. | **Yes** — those three are objective and codable over the existing `Pivot`/`WaveLeg`. But it is a *new feature*; prove its value first (recommendation 6). |
| 5 | Multiple alternate counts without objective ranking | **Yes** | One alternate exists, produced by flipping the primary's label (`waves.py:63-73`), with confidence `min(max(100-conf,5), max(conf-5,5))` (L109) — **arithmetically constructed to sit below primary**. It encodes no independent evidence, so ranking accuracy is **untestable by construction**. | **Yes** — Step 8: score candidates independently, let the winner take primary. |
| 6 | Human discretionary judgment | **No** | Fully deterministic: no LLM, no randomness, no manual input anywhere in `screener/narrative/*` (explicit style contract, plan 06 Phase 0 and every module docstring). Same history ⇒ same output. | N/A — not a blocker. |
| 7 | Missing historical labels / benchmark dataset | **Yes, but a red herring** | No labelled Elliott corpus exists, and building one needs discretionary human counts (reintroducing limitation 6). **But label accuracy is the wrong target.** The right one is benchmark-relative forward return, which needs **no** labelled Elliott data — only price history. | **Sidestep it** — plan 10 tests *predictiveness*, not *count correctness*. |

### Can a deterministic approximation be backtested instead?

**Yes — and it already is one.** The `impulse`/`corrective` classifier is a deterministic,
config-driven function of zigzag pivots and MA slope. Once Step 2's look-ahead is fixed, it is
straightforwardly testable via plan 10's harness: does `impulse-up` predict positive
benchmark-relative forward return? Expect weak edge — it largely restates MA slope, and a null
there is a real finding, not a bug.

### What can be statistically validated today

All deterministic; all need only price history plus plan 10's harness. Ranked by expected
value per unit of effort — this table **is** plan 10 Phase 5's target list.

| Component | Testable? | Label / harness | Plan 10 |
|---|---|---|---|
| **Weinstein stage** | **Yes — highest value** | Forward relative return by stage bucket | Phase 5. Purely SMA-based ⇒ **no repainting, no pivot dependency**. The cleanest and most load-bearing thing in the codebase. Do first. |
| **`action` verb** | **Yes — the viability bar** | Cost-adjusted relative return per verb vs stage-alone, tested **within Stage 2** | Phase 4 (B2). `rating.py:119-170` makes `action` a pure function of `stage` for stages 1/3/4, so only the Stage-2 stratum carries information — a marginal test would be a tautology on 3/5 of the data. This is the test that decides whether the verb earns its place. |
| **14 evidence factors** | **Yes** | Per-factor IC + Wilson CI | Phase 5 |
| **7 health metrics** | **Yes** | Top-vs-bottom tercile spread | Phase 5 (incl. Step 5's `pullback_quality`) |
| **Breakout success rate** | **Yes** | Hit rate of 52w-high + volume breakout | Phase 5. Validates Step 9's breakout guidance directly. |
| **Correction classes (5)** | **Yes** | Resumption rate by class | Phase 5. **Requires Step 2 first** (reads `longest_impulse_pct`). |
| **Scenario probabilities** | **Yes** | Brier score + reliability curve | Phase 5. Currently a linear map off `evidence_score` (`scenarios.py:34`); reliability shows whether "72%" means anything. |
| **Risk model (Step 6)** | **Yes** | Realized forward **max drawdown** by category | Phase 5 — one of plan 10's **three pre-registered primary hypotheses**. Return can't validate a risk score. |
| **Wave leg `kind`** | **Yes, after Step 2** | Forward return by (kind, direction) | Phase 5, flagged for repainting. Expect weak edge. |
| **Alternate-count ranking** | **Not as built** | — | Untestable while confidence is arithmetic (`waves.py:109`). Step 8 makes it testable. |
| **Elliott wave numbering** | **No** | — | Does not exist in the codebase. Nothing to test. |

### Actionable recommendations, in order

1. **Fix the look-ahead first** (Step 2). Everything else measures contaminated data until
   then.
2. **Relabel `Elliott (heuristic)` → `Wave leg (heuristic)`** (Step 3). Free, and the largest
   honesty gap between what the code does and what the UI claims.
3. **Mark the final zigzag pivot `confirmed: False`** and exclude unconfirmed legs from scored
   decisions, so the engine can't act on a leg it may relabel tomorrow.
4. **Run plan 10 Phases 1-5** (replay + report, non-mutating), targeting the **stage
   classifier and the `action` verb *within Stage 2*** — not the wave labels, and not `action`
   marginally (a tautology on 3/5 of the data). Read the report before fitting; the human gate
   before plan 10 Phase 7 is correct and should be kept. Note plan 10 fetches **10 years** of
   history via `--years`, not the 400-day scan window, and benchmarks against an
   equal-weighted version of the test universe rather than `^NSEI` — both are load-bearing.
5. **Make the alternate count independently scored** (Step 8) — converts limitation 5 from
   untestable to testable.
6. **Only then** consider a rule-validated Elliott engine (limitation 4). The three hard rules
   are codable, but build them **after** step 4 shows whether wave structure adds anything
   over the stage classifier. If the leg classifier shows no edge, a stricter version of it
   won't either.
7. **Keep `calibrated: False` and the visible qualifier** until a holdout confirms something,
   per-component. *"Priors retained, insufficient edge"* is a successful outcome; a
   fitted-on-noise number that looks authoritative is worse than an honest prior.

---

## Caveats and Risks

- **Blast radius: `screener/narrative/__init__.py`.** Sole owner of `NarrativeResult`; six
  steps touch it. Land steps individually with the suite green between each.
- **Step 2 will move existing values.** `trend_quality`, `longest_impulse_pct`, and correction
  classes all shift. Golden expectations must be updated **in the same commit** with old/new
  noted — otherwise the diff looks like an unexplained regression to the next reader.
- **`asdict` serialization trap.** `pipeline.py:261` does `asdict(narrative)`. A field holding
  a custom class serializes wrong or raises, and the failure surfaces in the web layer, far
  from the cause.
- **Two surfaces drift silently.** A field rendered in `index.html` but not `cli.py` is
  invisible rather than broken. `test_cli_and_dashboard_render_the_qualifier` is the existing
  cross-surface pin — extend it for the thesis card and the wave relabel.
- **Score proliferation.** This plan adds `risk_score` (new derivation), `risk_category`,
  `opportunity_score`, `execution_quality`, `pullback_quality`. Five more numbers on an
  already-dense card risks making it *less* decision-useful. Mitigation: the thesis card is the
  headline; the rest live inside the existing `<details>` block.
- **All new numbers remain uncalibrated priors.** Adding an `opportunity_score` and a
  `risk_category` makes the output *look* more quantitative without adding validation. Both
  must carry the same `heuristic · not backtested` treatment as `action`, or this plan makes
  the credibility problem worse. **Validator rule 3 and plan 10's per-component flags are the
  enforcement.**
- **Stage-1 `pullback_quality` is semantically odd** (a base isn't a pullback). Degrade to
  neutral 50 rather than inventing a meaning — matching the Stage-4 `base_quality = 20.0`
  precedent.
- **No new indicators is hard.** The risk model's liquidity and event components are only
  buildable from what `snapshot`/`regime.py`/`earnings.py` already produce. Missing input ⇒
  drop and name it; do not add an indicator to fill the gap.
- **Renormalizing risk weights hides sparsity.** A symbol scored on 3 of 6 components gets a
  comparable number, which is the point — but `components_missing` must be surfaced, not just
  stored, or comparability becomes false precision.
- **Plan 10 may demote the `action` verb, and Step 9 builds on it.** Plan 10's pre-registered
  response to a failed within-Stage-2 test is to drop the action headline and show stage +
  opportunity instead. But Step 9's `portfolio_role` is keyed off `action`, and
  `thesis_summary` carries a "Recommended Action" field. **Mitigation:** derive
  `portfolio_role` from `(stage, opportunity_rating, extension, correction)` — the modulators —
  rather than from the `action` string itself, so it survives a demotion. Keep
  `thesis_summary`'s action field, but source it through one accessor so a demotion is a
  one-line change rather than a hunt across two render surfaces. This costs nothing now and
  avoids rework if plan 10 returns a null.
- **Cost/perf:** all additions are pure functions over already-computed fields, so scan cost is
  unchanged. Plan 10's replay harness is the expensive part.

## Out of Scope

- **The backtest itself** — `plans/10-heuristic-backtest.md`. This plan delivers the research
  and Step 2's precondition.
- **A rule-validated Elliott Wave engine.** Wave numbering and the three hard rules are
  deferred until plan 10 shows whether wave structure earns its keep.
- **Renaming modules, functions, config keys, or plan titles.** Step 3 changes the *user-facing
  label only*.
- **Changing `stage.py::classify_stage` or its thresholds** — plan 05's tests pin it.
- **Refitting `CHECK_WEIGHTS` or health thresholds** — plan 10 Phase 7's job; touching them
  here without a holdout is exactly the leakage plan 10 guard #3 forbids.
- **Reading `positions.yaml`** — `portfolio_role` is generic guidance, not position-aware.
- **Intraday / daytrade surfaces**, the TQS engine, the recommendation analyzer.
- **New data sources** (FII/DII flows, institutional ownership, options) — `compose.py:6-9`'s
  restriction to confirmed-populated fields holds.

## Decisions Taken (previously open questions)

1. **Relabel `Elliott (heuristic)` → `Wave leg (heuristic)`; keep internal names.** The label
   oversells a two-state classifier as Elliott analysis. Relabelling is free and closes the
   biggest honesty gap; renaming modules/plans is churn without benefit. **Step 3.**
2. **The look-ahead fix lands in this plan, as Step 2 — not deferred.** It is a correctness
   defect in shipped output *and* a hard precondition for plan 10. Backtesting contaminated
   features yields falsely good results, which is worse than not backtesting. Accepted cost:
   golden expectations move.
3. **The validator warns in production and fails in tests.** Warn-only at the `pipeline.py`
   call site so one symbol can't kill a scan; tests assert zero violations. **No config flag**
   — the two behaviours are two call sites, not a setting.
4. **Risk components with missing inputs: renormalize the survivors and name the omission.**
   Comparability across symbols matters for a screener that ranks; `components_missing` plus
   the `why` line keeps it honest.
5. **`risk_score` keeps its name and direction.** High = worse both before and after, so
   `index.html:225`'s "Sort: Risk" still means "riskiest first" and nothing migrates. Only the
   derivation changes (from the information-free `100 - narrative_score` to a real model) —
   recorded in `CHANGES_LOG.md`.
6. **`portfolio_role` keeps the five-value vocabulary**, documented as a deterministic
   re-presentation of `action` + opportunity for portfolio context, **not** an independent
   signal. It answers item 19 as asked without pretending to be a second engine.
7. **Timelines report in weeks, with the bar count in `bars` for the hover.** Weeks are
   readable; bars stay available for precision.

## Acceptance Criteria

- [ ] `uv run pytest tests/narrative -q` → **64+ passed, 0 failed** (baseline: 63 passed /
      1 failed on Windows).
- [ ] `uv run pytest -q` (full suite) shows no new failures vs. the pre-change baseline.
- [ ] No bare `read_text()` on a UTF-8 asset: `grep -rn 'read_text()' tests/ screener/` empty.
- [ ] **Step 2 verified:** a test proves each leg is labelled with the SMA-150 slope as of its
      own end date; a constant-slope history produces unchanged labels; shifted golden values
      are updated with old/new documented.
- [ ] `grep -n "Elliott" screener/` yields no user-facing claim — only docstrings explaining
      what the engine is *not*.
- [ ] No trend horizon renders the bare string `Unknown` when `sma150_slope_pct` exists —
      asserted in `test_honesty_invariants.py`.
- [ ] `stage_health()` returns **7** keys, all in `[0,100]`.
- [ ] `correction.py` can return all **5** classes; the original 4 unchanged for their existing
      cases.
- [ ] `risk_score` in `[5,95]` with a `risk_category`, a named `components` breakdown, and
      `components_missing`; no longer `100 - narrative_score`; weights renormalize to 1.0 when
      a component drops.
- [ ] A test demonstrates **Very Strong Technical Structure + Poor current opportunity + a
      non-`Buy` action** — the item-5 split is real, not cosmetic.
- [ ] Every count in `wave_read` carries non-empty `invalidation` and
      `why_selected`/`why_not_primary`; the alternate's confidence is **not** derived
      arithmetically from the primary's, and a higher-scoring alternate can take primary.
- [ ] `thesis_summary` has all **11** keys, each identical to the source field it summarises
      (no recomputation).
- [ ] `timelines["source"]` distinguishes `"measured"` from `"stage prior"`; durations in
      weeks with `bars` present; no card shows a stage prior labelled as stock-specific.
- [ ] `validate_narrative()` returns **zero** violations for every fixture in
      `test_honesty_invariants.py` and `test_narrative_end_to_end.py`, and ≥3 named violations
      for a hand-built contradictory record.
- [ ] Every new score carries the `heuristic · not backtested` treatment; no new field claims
      calibration; `action_calibrated` still `False` (plan 10 owns flipping it).
- [ ] All new thresholds in `config.yaml` under `narrative.*`, commented as literature priors;
      no inline magic numbers in the new modules.
- [ ] No new indicator in `screener/narrative/`:
      `grep -nE "rolling|import ta|compute_snapshot" screener/narrative/*.py` matches only the
      pre-existing `__init__.py` call.
- [ ] `plans/09-RESEARCH-elliott-validation.md` exists, gives an explicit verdict on all 7
      candidate limitations with file:line citations, and maps each validatable component to a
      plan-10 phase.
- [ ] `plans/08-narrative-calibration.md` marked **superseded by plan 10**.
- [ ] `CHANGES_LOG.md` records the new fields, the `risk_score` derivation change, the wave
      relabel, and the look-ahead fix with its value shifts.
