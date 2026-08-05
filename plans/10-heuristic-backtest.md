# Plan 10 — Heuristic Backtest (make the narrative engine viable)

## Summary

Build a **point-in-time replay backtest** for the Stage + Wave narrative engine that answers
one question: *does the heuristic beat a naive baseline, or is it decoration?* Until that is
answered, every score and the `action` verb are honestly labelled `heuristic · not
backtested` — and there is no mechanism to ever remove that label. This plan builds the
mechanism.

**The viability bar, stated once:** the `action` verb must beat **the Weinstein stage label
alone** on an embargoed holdout, after costs — tested **within Stage 2**, which is the only
stratum where the verb differs from the stage at all (`rating.py:119-170` makes `action` a pure
function of `stage` for stages 1, 3, and 4, so a marginal comparison would be a tautology on
three-fifths of the data — see Phase 4). Plan 07's honesty contract named this test ("plan 08
measures whether it beats the stage label alone"); this plan implements the valid version of it.

If `action` does not clear that bar, the **pre-registered** outcome is *demote the verb*: drop
the action headline, show stage + opportunity, keep the heuristic tag permanently. That is a
successful run — it deletes code and a false claim at once. A fitted-on-noise number that looks
authoritative is worse than an honest prior.

**This plan supersedes and absorbs `plans/08-narrative-calibration.md`.** Plan 08 was never
implemented (no `screener/narrative/calibrate.py`, no `narrative_calibration` config block,
`rating.py:176` still hardcodes `"calibrated": False`), so nothing is lost by replacing it —
and its scope was too narrow to answer the viability question. Plan 08 covered only the
evidence weights and health thresholds; it did **not** test the stage classifier or the
`action` verb, which are the two things that actually determine whether this feature is
worth showing. Plan 08's honesty contract, its label definition, and its holdout discipline
are all **carried forward verbatim** below. Mark plan 08 superseded rather than deleting it —
its reasoning is the origin of this one.

**Hard precondition:** the look-ahead defect in `screener/narrative/waves.py::label_legs`
(plan 09 Step 1) **must be merged before any measurement run.** `__init__.py:104-110`
derives `trend_direction` from *today's* SMA-150 slope and `label_legs` applies it to label
every historical leg — so `history`, `trend_quality`, and the `deep` threshold in
`correction.py:25` are contaminated with future information. Backtesting that produces
**falsely good results**, which is strictly worse than not backtesting at all.

---

## The honesty contract (carried forward from plan 08 — non-negotiable)

1. **Validation before fitting.** Phases 4–6 only *measure*. Nothing is changed until
   Phase 7, and only where a holdout confirms.
2. **Holdout gate, always.** Fit on train, adopt only if an embargoed holdout confirms.
   If it doesn't, **keep the prior and record the attempt.**
3. **No double-dipping.** Never tune thresholds and refit weights on the same rows.
4. **Multiple-testing honesty by pre-registration, not correction alone.** **3** primary
   hypotheses are declared in code before the run; the other ~37 across 9 families are
   exploratory and **gate nothing**. Report both lists, apply FDR to the primaries, and require
   holdout survival. Promoting an exploratory finding needs a new pre-registered run.
5. **Report uncertainty, not point estimates, and use the right sample size.** The sample size
   is the number of **independent dates**, not rows — ~350 names on one date share the market
   factor. Fama-MacBeth with date-clustered Newey-West errors is the primary method; carry
   `calibration.py:214`'s overlap caveat wherever the dense cadence appears.
6. **Priors are the fallback, forever.** No artifact → outputs labelled "literature prior",
   never invented numbers.
7. **Per-component calibration, never global.** A single `calibrated: True` flag covering
   the whole engine would let one validated component launder credibility onto nine
   unvalidated ones. Each component carries its own flag.

---

## Tech Stack Notes

- **`uv` for everything** (`CLAUDE.md` §5): `uv run pytest`, `uv run python -m screener.cli`.
- **Reuse the existing replay loop, don't write a new one.**
  `calibration.py::simulate_positional` (L54-114) already has the correct point-in-time
  pattern: `for i in range(260, n - horizon - 1, step)`, `window = df.iloc[:i+1]`,
  `bench_window = benchmark.loc[:window.index[-1]]`. Copy that shape.
- **The `i+1` fill convention is already established.** `calibration.py:79` fills at
  `df.iloc[i+1]["open"]` — "next session open after signal close", stamped into the artifact
  at `calibration.py:156`. Any return measured from bar `i`'s close is a same-bar
  look-ahead. Use `i+1` open.
- **Costs already have config.** `backtest.cost_bps: 30` (round-trip) and
  `backtest.stcg_tax_pct: 20.0` exist in `config.yaml:326-327`. Reuse; do not invent a cost
  model.
- **Determinism.** No ML model, no randomness, no new indicators. The one exception is the
  permutation baseline (Phase 4), which **must** take an explicit integer seed so runs
  reproduce.
- **History depth is a CLI argument, not the scan window.** `data.lookback_days: 400` is the
  *live scan* window and is **far too short to backtest** (~274 sessions, minus a 260-bar
  warmup, leaves nothing). `cmd_calibrate` already solves this at `cli.py:625`:
  `lookback = int(args.years * 365) + 400`, passed to `provider.get_ohlcv(symbol, lookback)`.
  **Copy that pattern with `--years 10`.** At 10 years the universe (NIFTY 500,
  `config.yaml:132`) yields ~2,380 usable sessions per symbol across ~350 names with
  sufficient history — tens of thousands of rows. Sample *size* is not a binding constraint;
  sample *independence* is (see Phase 6).
- **Performance is the real constraint.** `analyze_narrative()` calls `compute_snapshot` +
  `classify_stage` **three times** (daily, weekly, monthly — `__init__.py:125-134`). Over 10
  years × ~350 symbols at 10-day cadence that is ~250k orchestrator calls. Budget for a
  multi-hour run, cache aggressively, and see Phase 3's measured-then-optimize note.
- **Artifact + provenance pattern exists.** `calibration.py:174-185` (`save`/`load`) and
  `config_fingerprint` stamping (`calibration.py:152`) — follow exactly, including the stale
  hash → ignore-and-warn path.

---

## Implementation Steps

### Phase 1 — Precondition gate (no code)

- **Do:** confirm plan 09 Step 1 (the `label_legs` look-ahead fix) is merged and
  `uv run pytest tests/narrative -q` is green.
- **Acceptance signal:** a test in `tests/narrative/test_waves.py` proves each leg is
  labelled using the SMA-150 slope **as of that leg's own end date**, not the final bar's.
  Until this exists, **do not run Phase 4 or later** — the numbers would be leakage.

### Phase 2 — Config block

Add to `config.yaml`, mirroring the existing `calibration:` block's style and comments:

```yaml
narrative_backtest:
  file: "narrative_backtest.json"   # written by `screener narrative-backtest`
  years: 10                    # history depth to FETCH (not data.lookback_days, which
                               # is the 400-day live-scan window — useless for backtest)
  horizons: [20, 60, 120]      # test all three; 60 is primary. A signal that appears at
                               # only one horizon is suspect and must be reported as such
  primary_horizon: 60          # the one the gate keys off
  sample_every_days: 60        # == primary_horizon ⇒ NON-OVERLAPPING headline windows
  exploratory_every_days: 10   # denser cadence, exploratory tests only, never gating
  warmup_bars: 260             # matches calibration.py's range() floor
  min_sample: 50               # per-bucket floor before a fitted number is trusted
  embargo_days: 60             # >= primary_horizon, or the holdout leaks into train
  min_resolved: 200            # below this, report "insufficient evidence" and stop
  min_independent_dates: 30    # date-blocks, not rows — the real power constraint
  holdout_frac: 0.3            # trailing fraction of the date range held out
  fdr_alpha: 0.10              # Benjamini-Hochberg false-discovery rate
  newey_west_lags: 3           # >= ceil(primary_horizon / sample_every_days) for FM t-stats
  bootstrap_blocks: 200        # block-bootstrap resamples; block length > primary_horizon
  permutation_runs: 200        # label-shuffle baseline
  permutation_seed: 7          # explicit — the one permitted source of randomness
  cost_bps: 30                 # reuse the backtest round-trip cost assumption
  benchmark_mode: "equal_weight_universe"  # NOT ^NSEI — see Phase 3's survivorship note
```

Three load-bearing choices:

- **`embargo_days >= primary_horizon`** — the label looks forward, so train and holdout must
  be separated by at least that.
- **`sample_every_days == primary_horizon`** — non-overlapping windows for every headline
  test. This is an *exact* fix for overlap inflation rather than the approximate
  `effective_n` correction, and it is affordable now that `years: 10` makes history
  plentiful. The denser `exploratory_every_days` cadence exists for hypothesis *generation*
  only and **may never gate a decision.**
- **`min_independent_dates`, not just `min_resolved`** — with ~350 symbols per date, rows are
  not independent observations. The binding count is independent date-blocks (~40 at H=60
  over 10 years). Gate on both.

- **Acceptance signal:** `cfg.narrative_backtest.primary_horizon == 60` loads;
  `tests/test_settings.py`-style assertion added; a test asserts
  `sample_every_days >= primary_horizon` and `embargo_days >= primary_horizon`, failing
  loudly if either is ever loosened.

### Phase 3 — Point-in-time replay harness

New module `screener/narrative/backtest.py`.

```python
def build_dataset(histories, benchmark, cfg) -> list[dict]:
    """One record per (symbol, sampled session), point-in-time only.
    {symbol, date, stage, action, rating, correction_class, wave_kind,
     evidence_factors: {name: bool}, health: {metric: float},
     risk_score, risk_category, opportunity_score, scenario_probs: {name: pct},
     fwd_return_pct, bench_return_pct, rel_return_pct, outperformed,
     max_drawdown_pct, cost_adj_rel_return_pct}
    """
```

- **Fetch depth:** copy `cmd_calibrate`'s pattern (`cli.py:625`) —
  `lookback = int(cfg.narrative_backtest.years * 365) + 400`, then
  `provider.get_ohlcv(sym, lookback)`. **Do not use `data.lookback_days`.**
- Call `analyze_narrative(sym, df.iloc[:i+1], benchmark.loc[:...], snap, cfg)` — **reuse the
  engine, never reimplement a metric.** Anything computed differently here than in
  production invalidates the whole exercise.
- **The benchmark is an equal-weighted index of the same test universe**, not `^NSEI`
  (`config.yaml:133`). This is a **survivorship fix, not a preference**: the universe is
  current NIFTY-500 constituents, so delisted losers are absent and every absolute return is
  biased upward. Benchmarking against `^NSEI` (a *different*, Nifty-50 set) leaves that bias
  in the label. Benchmarking against an equal-weighted version of the *same biased pool*
  makes the level bias **largely cancel**, because both sides inherit it. Keep the `^NSEI`
  relative return as a secondary column for comparison.
- **Labels** (all measured from the `i+1` open, per the established convention). Compute for
  **every** horizon in `cfg.narrative_backtest.horizons`, suffixed `_h20` / `_h60` / `_h120`:
  - `fwd_return_pct` = `df.iloc[i+1+H].close / df.iloc[i+1].open - 1`
  - `rel_return_pct` = `fwd_return_pct - bench_return_pct` over the same window —
    **relative, so a rising tide doesn't flatter every metric.**
  - `outperformed` = `rel_return_pct > 0`
  - `max_drawdown_pct` = worst close-to-trough inside the window — the correct label for a
    **risk** score, which return cannot validate.
  - `cost_adj_rel_return_pct` = `rel_return_pct - cost_bps/100` — used only for the
    action-verb test, since that is the one output a user would trade on.
- Multi-horizon costs nothing extra (same replay, three slices) and is a free robustness
  check: **a signal that appears at only one horizon is reported as fragile**, not as edge.
- Skip sessions without a full forward window for the horizon in question (the
  `n - horizon - 1` bound does this).
- **Perf:** measure before optimizing. If a full-universe run is impractical, the permitted
  shortcut is to compute the daily `snapshot` once per window and call only the needed
  builders — marked `# ponytail: perf shortcut, skips the weekly/monthly re-classify;
  upgrade to the full orchestrator if timeframe confluence is ever the thing under test.`
  Record in the artifact **which** path was used, because it changes what the numbers mean.
- **Acceptance signal:** `tests/narrative/test_backtest_dataset.py` — on a synthetic
  2-symbol history, one row per sampled session; `fwd_return_pct` matches a hand-computed
  value; rows without a full forward window are absent; **a row's features are byte-identical
  to calling `analyze_narrative` on that window directly** (the no-drift guarantee).

### Phase 4 — Baselines and the incremental test (this is the viability bar)

`def baselines(rows, cfg) -> dict`. Without these, per-component statistics are unanchored —
"Buy setups returned +4%" is meaningless if the universe returned +6%.

**First, a structural fact that dictates the test design.** `rating.py:119-170` shows
`build_action` is a **pure function of `stage`** for stages 1, 3, and 4
(`stage 1 → Watchlist`, `stage 3 → Reduce`, `stage 4 → Avoid`, unconditionally). Only the
Stage-2 branch sub-divides, on exactly three modulators: short-term trend, extension beyond
`health.extended_ext_pct`, and correction class. Therefore a **marginal** "does `action` beat
`stage`" comparison is **testing a tautology on three-fifths of the data** and is guaranteed
to return null whether or not the modulators carry signal. Testing it that way would produce
a meaningless null and discard a real question.

So the bar is an **incremental, stratified test**:

- **B0 — label sanity.** Mean `rel_return_pct` across all rows. ≈0 by construction against
  the equal-weighted universe benchmark; confirms the label is built correctly.
- **B1 — stage alone.** Mean `rel_return_pct` per stage bucket. The incumbent.
- **B2 — `action` *within* Stage 2 (the actual viability test).** Restrict to `stage == 2`
  and ask whether `{Buy, Hold, Reduce}` separates `cost_adj_rel_return_pct` versus treating
  all Stage-2 names alike. **This is the only stratum where the verb carries information**,
  so it is both the honest test and the higher-powered one.
- **B2b — the three modulators, tested directly.** Within Stage 2, test short-term trend,
  the extension flag, and correction class as individual signals. If the verb has edge, it
  must come from these; testing them directly localises *which* one works and avoids
  crediting the verb for a single underlying effect.
- **B3 — permutation test.** Shuffle outcomes `permutation_runs` times with
  `permutation_seed`, preserving the `action` distribution **within stage**, and recompute the
  spread. The empirical p-value is the share of shuffles matching or beating the observed
  value. Stratified shuffling matters: a naive global shuffle would break the
  stage-action dependency and inflate the apparent effect.

**Pre-register the null outcome so it is actionable.** If B2/B2b show nothing, the decision is
**demote the verb** — drop the `action` headline, show stage + opportunity instead, and keep
the `heuristic` tag permanently on the verb. Deleting the verb is a legitimate and valuable
result; it removes code and a false claim at once. Do **not** respond to a null by adding
modulators until something passes.

- **Acceptance signal:** `tests/narrative/test_backtest_baselines.py` — B0 within tolerance of
  zero on synthetic data; a test asserts `action` is provably constant within stages 1/3/4 on
  real replay output (**pinning the tautology, so the marginal test is never mistakenly used
  as the bar**); on noise data B3's p-value is not significant; on data where Stage-2 `Buy` is
  constructed to genuinely outperform, it is.

### Phase 5 — Per-component measurement (read-only; changes nothing)

`def edge_report(rows, cfg) -> dict` + CLI verb `narrative-backtest --report`. **Writes no
file, mutates no config.**

**Pre-registered hypothesis split — declare this in code as a constant before running.**
Testing ~40 hypotheses and then gating on whichever survived is the multiple-testing trap
that FDR only partly rescues. Instead:

```python
PRIMARY_HYPOTHESES = (
    "stage_separation",          # do stage buckets separate forward return?
    "action_within_stage2",      # B2 — the viability bar
    "risk_vs_drawdown",          # does the risk score rank realized drawdown?
)
# Everything else is EXPLORATORY: reported, never gating, never used to flip a
# calibrated flag. Promotion to primary requires a NEW pre-registered run.
```

FDR across **3** primary hypotheses has far more power than across 40; the remaining ~37 are
hypothesis *generation* for a future run. The report must print both lists and label every
exploratory result `EXPLORATORY — not gating`.

Nine families, each with the test that actually fits it:

| Family | Test | Success looks like |
|---|---|---|
| **Weinstein stage** (4 buckets) | Mean `rel_return_pct` + Wilson CI on `outperformed`, per stage | Monotone 2 > 1 > 3 > 4; **do this first, it is the cleanest and most load-bearing** (SMA-based, no pivot dependency, no repainting) |
| **`action` verb** (6 values) | Mean `cost_adj_rel_return_pct` per verb, **vs B1 and B2** | `Buy` > `Hold` > `Reduce` > `Avoid` monotone, and `Buy` beats B1 |
| **14 evidence factors** | Per-factor IC (Spearman) + mean when fired vs not + Wilson CI | CI clear of zero; factors whose CI straddles zero are flagged **"no measured edge"** |
| **7 health metrics** | Top-vs-bottom tercile `rel_return_pct` spread | Terciles separate |
| **`correction` (5 classes)** | Resumption rate: share where the trend direction continued | `Healthy Pullback` resumes materially more than `Distribution` |
| **Breakout rule** | Hit rate of `close > high_52w on > vol_expansion×` → `rel_return_pct` | Validates the plan-09 breakout guidance directly |
| **Scenario probabilities** | Brier score + a reliability curve (predicted vs realized, decile-binned) | Reliability near-diagonal. Currently a linear map off `evidence_score` (`scenarios.py:34`) — this shows whether "72%" means anything |
| **`risk_score` / category** | Rank correlation vs `max_drawdown_pct` | Higher risk category ⇒ deeper realized drawdown |
| **Wave leg `kind`** | Mean `rel_return_pct` by (kind, direction) | **Expect weak edge** — it is largely a restatement of MA slope. A null result here is a real finding, not a bug |

Report header **must** state: total resolved rows, horizon, replay cadence, the
effective-sample caveat (see Phase 6), the number of hypotheses tested, the FDR threshold,
and the survivorship-bias caveat.

- **Acceptance signal:** `uv run python -m screener.cli narrative-backtest --report` prints
  all nine families with CIs and the disclosure header; writes **no** file; a synthetic
  dataset with one perfectly-predictive factor shows that factor with the top IC and a CI
  clear of zero.

**Human decision point.** Read this report before Phase 7. If most components show no
measured edge, the honest call is to **stop here, keep the priors, keep the tag**, and record
the verdict in `CHANGES_LOG.md`. Do not proceed to fitting to rescue a null result.

### Phase 6 — Statistical honesty layer

Small, sharp, and the easiest place in the whole plan to manufacture a false positive — so it
is its own phase with its own tests.

**The core problem, stated correctly.** With ~350 symbols sampled on the same date, rows are
**not** independent observations in two distinct ways:

1. *Time-series overlap* — successive windows share outcome bars.
2. *Cross-sectional correlation* — all names on one date share the market factor.

An `effective_n` correction only patches (1) and does **nothing** for (2), which is the larger
inflator in a 500-name universe. So `effective_n` is **not** the primary tool here.

- **Primary inference: Fama-MacBeth with date-clustered errors.** Compute each statistic
  **per date, cross-sectionally** (per-date IC, per-date Stage-2 Buy-minus-Hold spread), then
  test the **mean of that time series** with Newey-West standard errors at
  `newey_west_lags`. This absorbs cross-sectional correlation inside each date and handles
  autocorrelation across dates — one method, both problems. Report the number of dates in the
  series alongside every t-stat; **that count, not the row count, is the sample size.**
- **Non-overlapping headline windows.** `sample_every_days == primary_horizon` (Phase 2) makes
  overlap *zero* for gating tests, which is exact rather than approximate. The dense
  `exploratory_every_days` cadence is reported with an explicit overlap warning and gates
  nothing.
- **Block bootstrap as the robustness check.** `bootstrap_blocks` resamples with block length
  > `primary_horizon`, so autocorrelation survives resampling. If bootstrap and Fama-MacBeth
  disagree materially, trust neither and say so in the report.
- **Wilson intervals** remain for binary hit-rates only, computed on the **date count** for
  gating claims — never on raw rows. Carry `calibration.py:214`'s wording verbatim:
  *"overlapping simulation windows — effective sample is smaller"* wherever the dense cadence
  is shown.
- **Purged, embargoed split.** Split by **date**, not by row: train = earliest
  `1 - holdout_frac`, holdout = trailing `holdout_frac`, and **drop every train row whose
  forward window reaches into the embargo**. Without purging, the last `primary_horizon` days
  of train share outcome bars with holdout.
- **FDR correction** at `fdr_alpha` across the **3 primary** hypotheses (Phase 5), reported
  separately from the exploratory set. Print raw and adjusted p-values so the reader sees what
  the correction cost.
- **Survivorship bias — partially fixed, remainder bounded.** The universe is *current*
  NIFTY-500 constituents (`screener/data/universe.py`), so delisted losers are absent. It
  cannot be fully removed without point-in-time constituents, but it can be largely
  neutralised for the tests we actually run:
  - The **equal-weighted-same-universe benchmark** (Phase 3) makes the *level* bias mostly
    cancel — both sides of the relative label inherit it.
  - **Within-date cross-sectional tests are inherently survivorship-robust**: every name in
    the comparison is drawn from the same biased pool on the same date.
  - What remains is the cross-sectional "which names survived" component. **Bound it:**
    estimate the exit rate over the period and run a sensitivity assigning exited names
    −50% and −100% forward returns; report the resulting range as an interval on every
    primary claim.
  - Going forward, snapshot the constituent list each run (`universe.py`'s
    `refresh_constituents` already pulls the NSE archive) to build a point-in-time series for
    *future* backtests. This cannot retro-fix history — state that plainly.
- **Acceptance signal:** `tests/narrative/test_backtest_stats.py` — purging removes exactly the
  rows whose forward window crosses the boundary; on synthetic data with a known
  cross-sectionally-correlated factor, the **pooled** t-stat is inflated while the
  Fama-MacBeth t-stat is not (this test is the whole point of the phase); block bootstrap on
  autocorrelated data yields wider CIs than a naive i.i.d. bootstrap; BH correction on
  null-drawn p-values rejects at or below `fdr_alpha`; the survivorship sensitivity produces a
  strictly wider interval than the point estimate.

### Phase 7 — Holdout gate and per-component artifact

Only for components Phase 5 flagged as having edge.

1. Fit on **train** only: refit `CHECK_WEIGHTS` from realized IC (normalise surviving
   factors' IC to sum to 1; zero out no-edge factors — **do not invent weight**); choose
   health-metric cut points that best separate forward-return terciles (quantile or 1-D
   threshold search — no ML model).
2. **Gate:** recompute on holdout with the fitted numbers. Adopt **only if** holdout quality
   ≥ the incumbent prior **and** the component cleared FDR. Else discard the fit, keep the
   prior, and **record the attempt** in the report.
3. Write survivors to `narrative_backtest.json` via `save_narrative_backtest()` copied from
   `calibration.py::save_calibration`, stamped with `config_fingerprint`, horizon,
   `n_train`, `n_independent_dates`, the train-window end date, the harness path used
   (Phase 3), and a **`per_component_calibrated: {component: bool}`** map.
- **Acceptance signal:** `tests/narrative/test_backtest_fit.py` — on data with one genuinely
  predictive factor plus noise factors, the fit up-weights the real one and the gate passes;
  **on pure-noise data the gate fails and no file is written.** The second half is the more
  important test.

### Phase 8 — Consume, with honest provenance

- `evidence.py::CHECK_WEIGHTS` and `stage_health.py`'s thresholds prefer the artifact when
  present **and** its `config_hash` matches; stale hash → priors + a logged warning
  (matching the momentum engine's stale-artifact handling). One loader, cached per run.
- Add `NarrativeResult.calibration: dict` = `{per_component: {...}, n_train, horizon,
  as_of, note}`. Keep it a plain dict — `pipeline.py:261` does `asdict(narrative)` and a
  custom class breaks serialization.
- **Flip `action_calibrated` to `True` if and only if** the within-Stage-2 test (**B2**) cleared
  the embargoed holdout with FDR-adjusted Fama-MacBeth significance. This is the *only*
  condition under which the `heuristic · not backtested` tag may disappear, and it is
  per-component: a validated stage classifier does **not** license removing the tag from
  `action`. If B2 failed, execute the pre-registered demotion instead (Phase 4).
- Every surface renders the qualifier off its own component's flag —
  `cli.py:209-211` and `index.html:686` already key off `action_calibrated`, so this is a
  data change, not a render change.
- **Acceptance signal:** with no artifact, `action_calibrated is False`, the note reads
  "literature prior", and numbers equal the plan-09 config priors (regression test). With a
  valid artifact where `action` cleared the gate, `action_calibrated is True` and the tag
  disappears from both surfaces. With a stale `config_hash`, priors are used and a warning is
  logged.

### Phase 9 — Final verification

1. `uv run pytest tests/narrative -q` green.
2. `uv run python -m screener.cli narrative-backtest --report` on real history. Sanity-eyeball
   that the **stage classifier** shows non-trivial separation. If even that shows nothing,
   suspect the harness before believing the result — stage separation is the best-evidenced
   effect in this literature, so a null there is more likely a bug than a discovery.
3. Dry-run the full replay → report → fit → consume path on a universe subset; confirm the
   holdout-fail path keeps priors and writes no file.
4. `CHANGES_LOG.md`: record the CLI verb, the config block, the `calibration` field, and —
   most importantly — **the report's verdict on which components had measured edge**, so the
   next person knows what is fitted vs still a prior.
5. Mark `plans/08-narrative-calibration.md` **superseded by plan 10** at its head.

---

## Files Affected

| File | Action | Notes |
|------|--------|-------|
| `screener/narrative/backtest.py` | **CREATE** | Phases 3-7: `build_dataset`, `baselines`, `edge_report`, purged split, BH-FDR, fit + gate, `save/load_narrative_backtest`. |
| `config.yaml` | MODIFY | Phase 2 — new `narrative_backtest:` block. |
| `screener/cli.py` | MODIFY | Phase 5/7 — `narrative-backtest` verb with `--report`, modelled on `cmd_calibrate` (L616) and its subparser (L974-979). |
| `screener/narrative/evidence.py` | MODIFY | Phase 8 — `CHECK_WEIGHTS` prefers the artifact, falls back to priors. |
| `screener/narrative/stage_health.py` | MODIFY | Phase 8 — thresholds from the artifact, else priors. |
| `screener/narrative/__init__.py` | **MODIFY — high blast radius** | Phase 8 — new `calibration` dict field on `NarrativeResult`; keep it a plain dict. |
| `screener/narrative/rating.py` | MODIFY | Phase 8 — `"calibrated"` (L176) reads the artifact instead of the hardcoded `False`. |
| `screener/narrative/waves.py` | MODIFY | Phase 1 — the look-ahead fix (shared with plan 09 Step 1; whichever plan lands first owns it). |
| `plans/08-narrative-calibration.md` | MODIFY | Phase 9 — mark superseded by this plan. |
| `CHANGES_LOG.md` | MODIFY | Phase 9 — the verdict on measured edge. |
| `tests/narrative/test_backtest_{dataset,baselines,stats,fit}.py` | **CREATE** | One suite per phase. |
| `screener/calibration.py` | **READ ONLY** | The replay-loop template (L54-114), `aggregate` (L121), persistence (L174-185), `attach_evidence`'s `calibrated: False` pattern (L188). **Copy the shape; do not import or modify** — it owns momentum trade calibration, a different label. |
| `screener/backtest/engine.py` | **READ ONLY** | Cost/tax handling reference. Its `Trade`/stop/target model does **not** apply — the narrative engine has no trade plan. |
| `screener/core/utils.py` | **READ ONLY** | `wilson_interval` (L22), `config_fingerprint`. |
| `screener/data/universe.py` | **READ ONLY** | Source of the survivorship caveat. |
| `tests/conftest.py` | **READ ONLY** | `make_uptrend`/`make_downtrend`/`make_bull_benchmark` fixtures. |

**High blast radius:** `screener/narrative/__init__.py` (sole owner of `NarrativeResult`) and
`evidence.py` / `stage_health.py` (Phase 8 changes how every symbol's numbers are sourced).
Land Phase 8 last and separately, with a regression test pinning the no-artifact path to
today's values.

---

## Caveats and Risks

- **Leakage is the top risk, and it fails silently in the flattering direction.** A leaky
  backtest reports edge that isn't there, which is worse than no backtest — it would let the
  `heuristic · not backtested` tag come off dishonestly. Three specific vectors: the
  `label_legs` look-ahead (Phase 1), the unpurged train/holdout boundary (Phase 6), and
  same-bar fills (mitigated by the `i+1` open convention).
- **Zigzag repainting.** `find_zigzag`'s final pivot is provisional — confirmed only once
  price reverses by `zigzag_pct` (5.0). The current leg's `kind` can change retroactively, so
  any wave-derived feature is measured on a label the engine could not have known live.
  Mitigation: mark unconfirmed legs and either exclude them or report wave-family results
  separately, flagged. This limits how much the wave family can ever be trusted.
- **Survivorship bias: partially fixed, not eliminated.** The equal-weighted-same-universe
  benchmark plus within-date testing cancels most of the *level* bias; the cross-sectional
  "which names survived" component remains and is **bounded by sensitivity analysis**, not
  removed. Absolute-return claims are still unsafe — keep every headline claim relative.
- **Cross-sectional correlation, not time overlap, is the bigger significance inflator** in a
  350-name universe. `effective_n` does not address it at all. Fama-MacBeth (Phase 6) is
  mandatory; a pooled t-stat over ~80k rows will look overwhelmingly significant on pure
  noise.
- **The real sample size is the number of independent dates (~40 at H=60 over 10 years), not
  the row count.** Reporting `n=83,000` next to a t-stat would be actively misleading. Gate on
  `min_independent_dates`.
- **Hypothesis count is controlled by pre-registration, not by FDR alone.** 3 primary
  hypotheses declared in code before the run; ~37 exploratory results that gate nothing.
  Promoting an exploratory finding requires a new pre-registered run — otherwise this becomes
  a fishing expedition with a correction bolted on.
- **Perf is now a real cost.** 10 years × ~350 symbols at 10-day cadence ≈ 250k orchestrator
  calls, each triple-computing snapshots. Budget hours, cache aggressively, and stamp which
  harness path was used into the artifact — the Phase 3 shortcut changes what the numbers mean.
- **`action` is provably constant within stages 1/3/4** (`rating.py:119-170`), so the marginal
  "action vs stage" comparison is a tautology on 3/5 of the data. Phase 4's within-Stage-2
  incremental test is the only valid version. **If the modulators show nothing, the
  pre-registered response is to demote the verb** — not to add modulators until something
  passes.
- **Multi-horizon results may disagree.** That is informative, not a bug: a signal present only
  at H=20 or only at H=120 is fragile and must be reported as fragile rather than cherry-picked.
- **Regime dependence.** A single train/holdout split over one market period may just measure
  one regime. Note it; a full walk-forward across multiple folds is a possible follow-up, out
  of scope here.
- **No trade plan.** Unlike momentum, the narrative engine has no stop/target, so
  `walk_levels`/T1/T2 do not apply and `backtest/engine.py`'s trade model can't be reused.
  Forward return is the label. This is a deliberate carry-forward from plan 08.

## Out of Scope

- **Any ML model**, and the `tqs` ArtifactStore/EvidenceLog/registry stack — that machinery
  is for the versioned trade-score engine. This gets one JSON plus a holdout gate.
- **Per-symbol or per-sector fitting.** Universe too small; pooled only.
- **Auto-refit on every scan.** A deliberate CLI verb the human runs and reviews, exactly
  like `screener calibrate`.
- **Multi-fold walk-forward / regime-conditional calibration.** Single embargoed split here.
- **Point-in-time universe reconstruction** to remove survivorship bias.
- **Backtesting Elliott wave *numbering*.** It does not exist in the codebase (plan 09
  research, limitation 4) — there is nothing to test. Only the 2-state leg classifier is
  measurable.
- **Backtesting the alternate-count ranking** until plan 09 Step 6 makes it independently
  scored; while its confidence is arithmetic (`waves.py:109`), it is untestable by
  construction.
- **Changing `screener/calibration.py`** or the momentum calibration artifact.
- **Any promise that the priors will improve.** Success is an honest measurement plus a fit
  that only ships if a holdout confirms.

## Decisions Taken (no open questions)

1. **Supersede plan 08 rather than run both.** It was never implemented and its scope
   couldn't answer the viability question. Its contract and label definition are carried
   forward verbatim.
2. **Forward benchmark-relative return is the label**, 60-day horizon — not a trade
   simulation. The engine has no trade plan to simulate.
3. **`max_drawdown_pct` is the label for the risk model**, not return. A risk score
   validated against returns isn't validated.
4. **Per-component `calibrated` flags, never one global flag** — otherwise one validated
   component launders credibility onto nine unvalidated ones.
5. **The bar is `action` *within Stage 2*, not `action` vs `stage` marginally.** The marginal
   test is a tautology on 3/5 of the data (`rating.py:119-170`). Beating the benchmark is easy
   in a long universe; beating the simpler incumbent *where the verb actually differs from it*
   is the question that matters.
6. **Fetch 10 years via `--years`, never `data.lookback_days`.** The 400-day scan window leaves
   ~14 usable sessions after warmup — no backtest is possible on it. `cmd_calibrate` already
   established the pattern (`cli.py:625`).
7. **Fama-MacBeth with date-clustered Newey-West errors is the primary inference method**, not
   Wilson-on-`effective_n`. `effective_n` patches time overlap only and ignores cross-sectional
   correlation, which is the larger problem in a 350-name universe. Wilson survives for binary
   hit-rates, computed on the date count.
8. **Non-overlapping headline windows** (`sample_every_days == primary_horizon`). Exact beats
   approximate, and 10 years of history makes it affordable.
9. **Benchmark against an equal-weighted version of the same universe**, not `^NSEI`. This is
   the cheap survivorship fix: the level bias cancels when both sides of the relative label
   inherit it. `^NSEI`-relative return is kept as a secondary column.
10. **Three pre-registered primary hypotheses; everything else exploratory and non-gating.**
    FDR on 3 has real power; FDR on 40 does not. Promotion requires a new pre-registered run.
11. **Test all three horizons (20/60/120), gate on 60.** Free robustness check; single-horizon
    signals are reported as fragile.
12. **Gate on independent date-count, not row-count.** `min_independent_dates: 30` alongside
    `min_resolved`.
13. **`--report` is read-only and the human gate before fitting is kept.** Inherited from
    plan 08 and correct.
14. **A null on the viability test means demote the verb**, pre-registered before the run so the
    outcome cannot be renegotiated afterward.

## Acceptance Criteria

- [ ] Plan 09 Step 1 (`label_legs` look-ahead fix) is merged and tested **before** any
      measurement run — Phase 1 gate.
- [ ] `uv run pytest tests/narrative -q` green, including the four new suites.
- [ ] `uv run python -m screener.cli narrative-backtest --report` prints all **nine**
      component families, and a header stating: resolved rows, `n_independent_dates`, all three
      horizons, cadence, the 3 primary vs ~37 exploratory hypothesis split, FDR threshold,
      overlap caveat, and the survivorship caveat with its sensitivity interval.
- [ ] `--report` provably writes no file and mutates no config.
- [ ] A dataset row's features are **byte-identical** to calling `analyze_narrative()` on that
      window directly (no reimplementation drift).
- [ ] History is fetched via `years` (≈10), **not** `data.lookback_days`; the run reports
      sessions-per-symbol actually used.
- [ ] All returns measured from the `i+1` open; no same-bar fill anywhere.
- [ ] Labels computed at **all three horizons**; the report flags any signal present at only one.
- [ ] The benchmark is the equal-weighted test universe; `^NSEI`-relative is a secondary column.
- [ ] Purging verified: train rows whose forward window crosses the embargo are dropped.
- [ ] Headline tests use **non-overlapping** windows (`sample_every_days >= primary_horizon`),
      asserted by a test that fails if the config is loosened.
- [ ] **Fama-MacBeth t-stats reported with the date count as the sample size**; a test proves a
      pooled t-stat is inflated on cross-sectionally-correlated synthetic data while the
      Fama-MacBeth t-stat is not.
- [ ] Block-bootstrap CIs reported alongside; material disagreement with Fama-MacBeth is called
      out rather than silently resolved.
- [ ] Exactly **3 primary hypotheses** declared as a code constant; every other result is
      labelled `EXPLORATORY — not gating`.
- [ ] `min_independent_dates` gate enforced alongside `min_resolved`.
- [ ] A test asserts `action` is **constant within stages 1/3/4** on real replay output, pinning
      the tautology so the marginal comparison can never be used as the bar.
- [ ] B0 ≈ 0 on real data (label sanity); B1 per-stage reported; **B2 (`action` within Stage 2)
      is the gate**; B2b tests the three modulators individually; B3's permutation p-value is
      reported with its seed and shuffles **within stage**.
- [ ] Survivorship sensitivity (exited names at −50% / −100%) reported as an interval on every
      primary claim.
- [ ] On pure-noise synthetic data the holdout gate **fails** and no artifact is written.
- [ ] The artifact contains `config_hash`, `horizons`, `primary_horizon`, `n_train`,
      `n_independent_dates`, train-window end date, harness path used, and
      `per_component_calibrated`.
- [ ] With no artifact: `action_calibrated is False`, note reads "literature prior", numbers
      equal the plan-09 priors (regression test).
- [ ] `action_calibrated` flips to `True` **only** on B2 (within-Stage-2) clearing the embargoed
      holdout with FDR-adjusted Fama-MacBeth significance — verified by a test constructing both
      outcomes. On failure, the pre-registered demotion path is exercised instead.
- [ ] A stale `config_hash` falls back to priors and logs a warning.
- [ ] `plans/08-narrative-calibration.md` is marked superseded.
- [ ] `CHANGES_LOG.md` records which components had measured edge and which retained priors.
- [ ] No new indicator computed:
      `grep -nE "rolling|import ta" screener/narrative/backtest.py` is empty.
- [ ] "Insufficient evidence, priors retained" is reachable and treated as success — a test
      asserts a below-`min_resolved` dataset produces that outcome and writes nothing.
