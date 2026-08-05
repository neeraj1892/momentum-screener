# Plan 08 — Narrative Calibration (validate, then fit — honestly)

> ## ⚠ SUPERSEDED BY `plans/10-heuristic-backtest.md` — DO NOT IMPLEMENT
>
> This plan was written but **never implemented** (no `screener/narrative/calibrate.py`, no
> `narrative_calibration` config block, `rating.py:176` still hardcodes `"calibrated": False`),
> so nothing is lost by replacing it. Plan 10 supersedes it because this plan's **scope was too
> narrow to answer the viability question**: it calibrated only the evidence weights and the
> stage-health thresholds, and never tested the two things that decide whether the feature is
> worth showing — the **stage classifier** and the **`action` verb**.
>
> Plan 10 carries forward, verbatim or strengthened:
> - the **honesty contract** below (validation before fitting, holdout gate, no double-dipping,
>   multiple-testing disclosure, priors-as-permanent-fallback) — now with per-component
>   `calibrated` flags instead of one global flag;
> - the **label definition** (benchmark-relative forward return, not T1/T2 — this engine has no
>   trade plan), extended to three horizons and to max-drawdown for the risk model;
> - the **`--report` read-only phase and the human gate** before any fitting.
>
> Plan 10 additionally fixes four things this plan would have got wrong:
> 1. **History depth** — this plan never says where the data comes from; the 400-day scan window
>    leaves ~14 usable sessions after warmup. Plan 10 fetches 10 years via `--years`.
> 2. **Inference** — Wilson-on-`effective_n` patches time overlap but ignores cross-sectional
>    correlation across ~350 same-date names. Plan 10 uses Fama-MacBeth with date-clustered
>    Newey-West errors.
> 3. **The `action` test** — must be run **within Stage 2**; `rating.py:119-170` makes the verb a
>    pure function of `stage` elsewhere, so a marginal test is a tautology on 3/5 of the data.
> 4. **Look-ahead** — `waves.py::label_legs` labels every historical leg with *today's* MA slope.
>    Plan 09 Step 2 fixes this; it is a hard precondition, or the fit lands on leaked data.
>
> Kept for its reasoning, which is the origin of plan 10. Read it for context, not as a task list.

Companion to plan 07. Plan 07 introduces **literature-prior** numbers: the evidence
weights (07 Phase 2) and the six Stage-Health thresholds (07 Phase 3). This plan replaces
"we picked these from the literature" with "we **checked** them against realized forward
returns, and refit only where the check showed signal **and** it survived a holdout."

**This plan does not depend on plan 07 shipping perfectly** — it can run against whatever
weights/thresholds exist. But it is only worth running *after* 07's fields exist to
measure.

### The honesty contract (the whole point of this plan)

Read this before writing any code. Getting calibration wrong is worse than honest priors,
because a fitted-on-noise number *looks* authoritative. Non-negotiable guards:

1. **Validation before fitting.** Phase 3 only *measures* whether each prior has edge. We
   do not change a single number until Phase 4, and only where Phase 3 showed signal.
2. **Holdout gate, always.** Borrow `tqs/quant/recalibrate.py`'s discipline
   (L100 `walk_forward_split`, L143 holdout gate): fit on a train window, adopt only if an
   embargoed holdout confirms. If it doesn't, **keep the prior and record the attempt** —
   mirror recalibrate.py's "attempts are recorded too" (L146).
3. **No double-dipping.** Do not tune thresholds *and* refit weights on the same rows
   without a holdout — that is leakage.
4. **Multiple-testing honesty.** We test 6 health metrics + ~14 evidence factors. Some
   will look predictive by chance. Require holdout survival and *say in the report* how
   many were tested (a factor that clears one holdout out of 20 tests is not signal).
5. **Report uncertainty, not point estimates.** Overlapping replay windows inflate the
   sample — carry `calibration.py`'s exact caveat (L214: "overlapping simulation windows
   — effective sample is smaller") and show Wilson intervals via the existing
   `core/utils.py::wilson_interval` (L22).
6. **Priors are the fallback, forever.** No calibration file → outputs are labelled
   "literature prior", never invented numbers — same pattern as
   `calibration.py::attach_evidence` `calibrated: False` (L191-194).

If a phase can't clear these, its correct outcome is *"insufficient evidence, priors
retained"* — that is a successful run, not a failure.

---

## Phase 0 — Documentation Discovery (facts, already gathered)

Two existing calibration patterns; this plan borrows the **replay loop** from the first
and the **holdout discipline** from the second, and uses neither wholesale.

| Reuse | File / symbol | What to copy |
|---|---|---|
| Replay-over-history loop | `screener/calibration.py` — `simulate_positional()` (L54-114) | The `for i in range(260, n-horizon-1, step)` windowed walk: at each sampled session, compute on `df.iloc[:i+1]`, then measure forward outcome over `horizon`. **This is the harness template.** |
| Aggregation + banding | `calibration.py` — `aggregate()` (L121-145), `score_band()` (L43-47), `BANDS` (L40) | Bucketing + per-bucket stats shape. |
| Persistence + honest labelling | `calibration.py` — `save/load_calibration` (L174-185), `attach_evidence` (L188-226) | `*.json` written by a CLI verb; `calibrated: False` fallback note; config-hash stamping via `config_fingerprint`. |
| Walk-forward + holdout gate | `tqs/quant/recalibrate.py` — `walk_forward_split` (L100), gate (L143-147), `recalibrate()` shape | The adopt-only-if-holdout-confirms logic. **Concept only** — do not pull in the ArtifactStore/EvidenceLog/registry machinery; that's for the TQS trade-score engine, not narrative thresholds. |
| Realized IC / rank-corr | `tqs/quant/` (`normalization.percentile_rank`, `weights.sensitivity_report`) | Reusable helpers for per-factor information coefficient if convenient; a plain Spearman is fine too. |
| Confidence intervals | `screener/core/utils.py` — `wilson_interval()` (L22) | For binary hit-rates. |
| Config block | `config.yaml` `calibration:` (L264-267): `file`, `min_sample`, `sample_every_days`; `targets.holding_days_max` (L252) | Add a parallel `narrative_calibration:` block; do not overload the momentum one. |
| CLI pattern | `screener/cli.py` — `cmd_calibrate` (L592), subparser (L951) | New `narrative-calibrate` verb modelled on it. |
| What gets calibrated | `screener/narrative/evidence.py` `CHECK_WEIGHTS` (07 Phase 2), `stage_health.py` thresholds (07 Phase 3) | The targets. |

### The label question (decide first — it differs from momentum)

Momentum calibrates against **T1/T2/stop** because a pick *is* a trade plan. The narrative
engine has no trade plan, so `walk_levels`/T1/T2 **do not apply**. The narrative label is
**forward return**:

- Primary label: benchmark-relative forward return over the horizon —
  `(sym_return_H − benchmark_return_H)`. Relative, so a rising tide doesn't flatter every
  metric. Horizon from config (default 60 trading days — a stage/narrative read is
  positional, not a swing trade).
- Binary companion label for hit-rate/Wilson CIs: `outperformed = relative_return > 0`.

**Anti-pattern:** do not reuse the momentum `holding_days_max: 30` — narrative horizons are
longer. New config key.

---

## Phase 1 — Config + label definition

### `config.yaml` new block

```yaml
narrative_calibration:
  file: "narrative_calibration.json"
  horizon_days: 60             # forward-return window for the label (positional)
  sample_every_days: 10        # replay cadence; wider than momentum's 5 (fewer, less-overlapping samples)
  min_sample: 50               # per-bucket floor before a fitted number is trusted; else prior
  embargo_days: 60             # gap between train and holdout (>= horizon_days to avoid overlap leakage)
  min_resolved: 200            # below this total, do nothing but report "insufficient evidence"
```

Note `embargo_days >= horizon_days`: the label looks `horizon_days` forward, so train and
holdout must be separated by at least that or the holdout leaks into training.

### Verification
- [ ] Config loads; `cfg.narrative_calibration.horizon_days == 60`.

---

## Phase 2 — Replay harness → labelled dataset

New module `screener/narrative/calibrate.py`. Copy the windowed walk from
`calibration.py::simulate_positional` (L54-114); at each sampled session, instead of a
trade sim, **run the narrative analysis on the window and record its features + forward
return**.

```python
def build_narrative_dataset(histories, benchmark, cfg) -> list[dict]:
    """One record per (symbol, sampled session):
      {symbol, date, stage, evidence_factors: {name: bool}, weighted_score,
       stage_health: {metric: float}, fwd_return_pct, rel_return_pct, outperformed}
    Forward return measured over cfg.narrative_calibration.horizon_days."""
```

- Reuse `analyze_narrative()` on the window `df.iloc[:i+1]` — do **not** reimplement the
  metrics. (If calling the full orchestrator per window is too slow over the universe,
  call only the specific builders — `build_evidence`, `stage_health` — with a snapshot
  computed once; note this as a `# ponytail:` perf shortcut if taken.)
- Forward return: `df.iloc[i+H]["close"] / df.iloc[i]["close"] − 1`, minus the benchmark's
  same-window return. Guard the tail (skip sessions without a full forward window — the
  `n - horizon - 1` bound in the template loop already does this).
- Which evidence factors fired: record the per-check booleans (the passing-check names
  `build_evidence`/`_run_checks` already computes), so Phase 3 can correlate each factor
  independently.

### Verification
- [ ] `tests/narrative/test_calibrate.py`: on a small synthetic 2-symbol history, dataset
      has one row per sampled session, `fwd_return_pct` matches a hand-computed value, and
      rows without a full forward window are absent.
- [ ] No new indicator computed — `grep -nE "rolling|import ta|compute_snapshot" screener/narrative/calibrate.py` shows only the reused `analyze_narrative`/snapshot call.

---

## Phase 3 — Measure edge (report only, changes nothing)

New function `narrative_edge_report(rows, cfg) -> dict` in the same module + a CLI verb
`narrative-calibrate --report`. **This phase is read-only** — it fits nothing, writes no
calibration file. It answers: *do the priors actually predict forward return?*

Per **evidence factor** (each of the ~14 checks):
- IC = rank correlation between "factor fired" and `rel_return_pct` (Spearman, or reuse
  `sensitivity_report`); plus mean `rel_return_pct` when fired vs not, with Wilson CI on
  `outperformed`.
- Flag factors whose CI straddles zero as "no measured edge".

Per **stage-health metric** (each of the 6):
- Tercile spread: mean `rel_return_pct` for top vs bottom tercile of the metric. A metric
  with edge separates them; one without doesn't.

Report header must state: total resolved rows, effective-sample caveat (overlap), horizon,
**and how many factors/metrics were tested** (multiple-testing disclosure, guard #4).

### Verification
- [ ] `uv run python -m screener.cli narrative-calibrate --report` prints a table of
      per-factor IC + CI and per-metric tercile spread, with the multiple-testing count.
- [ ] Report writes **no** file and mutates **no** config.
- [ ] Test: a synthetic dataset where one factor is constructed to perfectly predict
      forward return shows that factor with the top IC and a CI clear of zero.

**Decision point for the human:** read this report before Phase 4. If most priors show no
measured edge on this universe/history, the honest call is to *stop here and keep the
priors* — document that in `CHANGES_LOG.md` and do not proceed to fitting.

---

## Phase 4 — Fit (only what survived) with a holdout gate

Only for factors/metrics Phase 3 flagged as having edge. Borrow
`recalibrate.py::walk_forward_split` (L100) and the gate (L143-147).

1. Split rows into train / embargoed holdout (`embargo_days >= horizon_days`).
2. **Weights:** refit `CHECK_WEIGHTS` from realized IC on the *train* set (normalize the
   surviving factors' IC to sum to 1; zero-out factors with no edge). Factors that showed
   no edge in Phase 3 keep their prior or drop to a small floor — do not invent weight.
3. **Health thresholds:** for each metric with edge, choose cut points that best separate
   forward-return terciles on *train* (simple quantile or a 1-D threshold search — no ML
   model, keep deterministic per the narrative-engine style).
4. **Holdout gate:** recompute the weighted evidence score / metric buckets on holdout with
   the fitted numbers; adopt **only if** holdout predictive quality (IC, or top-vs-bottom
   bucket spread) is ≥ the incumbent/prior. Else discard the fit, keep priors, and record
   the attempt in the report (guard #2).
5. Write survivors to `narrative_calibration.json` via a `save_narrative_calibration()`
   copied from `calibration.py::save_calibration` (L174), stamped with
   `config_fingerprint` and the train-window end date.

### Verification
- [ ] `tests/narrative/test_calibrate_fit.py`: on a dataset with one genuinely predictive
      factor and noise factors, the fit up-weights the real one and the holdout gate
      passes; on pure-noise data, the gate **fails** and no file is written.
- [ ] The written JSON contains `config_hash`, `horizon_days`, `n_train`, per-factor fitted
      weights, and per-metric fitted thresholds.

---

## Phase 5 — Consume fitted values, fall back to priors

Make the engine prefer the fitted file when present, prior otherwise — never invented.

- `evidence.py`: `CHECK_WEIGHTS` becomes `load_narrative_calibration(cfg)`'s weights if the
  file exists and its `config_hash` matches (stale hash → ignore, use prior + warn), else
  the config/literature priors. One loader, cached per run.
- `stage_health.py`: same for thresholds.
- Surface provenance on the output (mirror `attach_evidence`'s `calibrated` flag): add
  `NarrativeResult.calibrated: bool` + a one-line note (e.g. *"weights fitted on 214
  setups through 2026-05; health thresholds: literature prior"*). This shows in the CLI
  block and dashboard legend from plan 07 Phase 7.

### Verification
- [ ] With no `narrative_calibration.json`: `NarrativeResult.calibrated is False`, note says
      "literature prior", numbers equal plan-07 config priors (regression test).
- [ ] With a valid file: weights/thresholds come from the file; `calibrated is True`.
- [ ] Stale `config_hash` in the file → priors used, a warning logged (matches the momentum
      engine's stale-artifact handling).

---

## Phase 6 — Final verification

1. `uv run pytest tests/narrative -q` green (new: `test_calibrate*`, provenance regression).
2. `uv run python -m screener.cli narrative-calibrate --report` on real history — sanity-eyeball
   that at least the strongest priors (rising MA slope, relative strength) show non-trivial
   IC; if they don't, that itself is a finding to record, not a bug to force away.
3. Full replay→fit→consume dry run on a subset; confirm the holdout-fail path keeps priors
   and writes no file.
4. `CHANGES_LOG.md`: record the new CLI verb, the config block, the `calibrated` field, and
   — importantly — the Phase 3 report's verdict on which priors had measured edge on this
   dataset (so the next person knows what's fitted vs still a prior).

---

## What this plan deliberately does NOT do (scope guards)

- **No ML model / no `tqs` ArtifactStore-EvidenceLog-registry stack.** That machinery
  (recalibrate.py's imports L16-21) is for the versioned trade-score engine. Narrative
  thresholds get a single JSON + holdout gate — same weight as `calibration.json`.
- **No per-symbol or per-sector fitting.** The universe is too small; pooled fit only,
  same reasoning as recalibrate.py falling back to pooled when a strategy lacks coverage.
- **No auto-refit on every scan.** Calibration is a deliberate CLI verb the human runs and
  reviews, exactly like `screener calibrate`.
- **No promise the priors will improve.** The plan's success is an *honest measurement* +
  a fit that only ships if a holdout confirms. "Priors retained, insufficient edge" is a
  valid, successful outcome.

## Dependency order

Phase 1 → 2 → 3 → (human reads report / decision point) → 4 → 5 → 6. Phases 1-3 are safe
and non-mutating; the human gate before Phase 4 is intentional.
