# Plan 13 — Prove the Narrative Edge (run the harness that already exists)

> **Robustness axis chosen:** *Prove the edge is real.* Of the four robustness
> reads offered (validated edge / survivorship / data-source resilience /
> regime), this plan does **only the first**. It is the biggest lever because —
> as of this writing — **not one component of the narrative engine is validated**.

## The one-paragraph truth this plan acts on

The narrative engine (`screener/narrative/`) is architecturally mature: plans
06–11 shipped cross-sectional resolution, reproducibility, an honesty contract,
and a **complete point-in-time / Fama-MacBeth / FDR / embargoed-holdout backtest
harness** (`screener/narrative/backtest.py`, `screener/backtest/engine.py`, CLI
command `narrative-backtest`). But `narrative_backtest.json` **does not exist on
disk**, so `resolve_calibration()` returns `None` and every component runs on
`"literature prior — not yet backtested"`. The harness has never been run. This
plan runs it, reads what it says, and records the result honestly — flipping a
component's `calibrated` flag **only** where an embargoed holdout confirms an edge.

## What this plan is NOT (scope guards — read before touching anything)

- **Do NOT build or reimplement the harness.** It exists and is CLI-wired. If you
  find yourself writing a new backtest function, an IC computation, a
  Fama-MacBeth routine, or a new score, **stop — it is already there.** The
  entire deliverable is: run, interpret, record, regression-test.
- **Do NOT fix survivorship bias.** The user did not choose that axis. The run
  will be survivorship-biased (today's survivors backfilled — `data/universe_history/`
  is empty). That is acceptable **only because the harness already reports it as a
  bound with a −50%/−100% sensitivity interval on every primary claim.** Your job
  is to *carry that caveat*, not remove it. (Fixing it is a separate plan.)
- **Do NOT re-tune any threshold, weight, or prior to make a component pass.**
  That is double-dipping and violates honesty-contract rule 3. If the holdout says
  no edge, the correct, successful outcome is "priors retained."
- **Do NOT add an indicator, an LLM call, or randomness.** The plan-06/07/10
  determinism contract binds.
- **A null result is success.** If the holdout gate fails for every component and
  nothing is written, that is the honesty contract working — not a failed task.
  The engine stays labelled "literature prior" and we have *measured* that it is
  not yet validated. Set this expectation before running.

---

## Phase 0 — Documentation Discovery (DONE — consolidated facts)

Verified by reading the code, not assumed. Cite these; do not invent alternatives.

### Allowed APIs (the only entry points this plan uses)

| Capability | Symbol | Location | Notes |
|---|---|---|---|
| Run report (writes nothing) | `narrative-backtest --report` | `screener/cli.py:981` `cmd_narrative_backtest` | Prints 9 component families + 3 primaries; **provably no file, no config mutation** |
| Run fit + gate (writes artifact) | `narrative-backtest` (no `--report`) | same | Calls `run_fit_and_gate`; writes `narrative_backtest.json` **only if ≥1 holdout gate passes** |
| Build the replay dataset | `build_dataset(histories, benchmark, cfg, cadence_days=…)` | `screener/narrative/backtest.py` | Reuses `analyze_narrative()` per window — no feature drift |
| Measure edge (read-only) | `edge_report(rows, cfg)` / `render_report(report)` | same | Exploratory + primary; gates nothing |
| Fit, gate, write | `run_fit_and_gate(rows, cfg)` | same | Purged split → `fit` (train) → `gate` (embargoed holdout) → artifact |
| Load artifact for consumers | `resolve_calibration(cfg)` | same | `config_hash`-guarded, `WeakKeyDictionary`-cached; stale hash → priors + warning |
| Persist / load artifact | `save_narrative_backtest` / `load_narrative_backtest` / `narrative_backtest_path` | same | Path is `cfg.narrative_backtest.file` via `paths.resolve` |

### Preconditions — already satisfied (verified, cite in the run log)

- **Look-ahead fix (plan 09 step 2) is merged.** `waves.py::label_legs` takes a
  `pd.Series` and resolves direction per-leg via `_direction_asof(slope, end.date)`;
  `narrative/__init__.py:207-209` passes `_sma150_slope_series(df, cfg)`. Regression
  test `tests/narrative/test_waves.py:44
  test_label_legs_uses_the_slope_as_of_each_legs_own_end_date`. **⇒ features are not
  leaked; a measurement run is trustworthy on this axis.**
- **History depth is `years`, not `lookback_days`.** `cli.py:990` sets
  `lookback = int(years*365) + 400`; `years` defaults to `cfg.narrative_backtest.years`.
  Universe via `_universe_asof(cfg, years)`; benchmark via `get_benchmark_ohlcv`.

### The three pre-registered primary hypotheses (gate decisions ride only on these)

1. **B0/stage separation** — forward relative return separates by Weinstein stage.
2. **B2 / `action` within Stage 2** — the `action` verb adds edge *inside Stage 2*
   (stages 1/3/4 make `action` a pure function of stage — a tautology; the test is
   pinned to prove it). **This is the bar that flips `action_calibrated`.**
3. **risk vs. drawdown** — the risk score predicts realized forward max drawdown.

The other ~37 checks across 9 families are **EXPLORATORY — not gating**. Report both.

### Anti-patterns to avoid (verified against current code)

- Reading `data.lookback_days` for the backtest window — **wrong**, use `years`.
- Feeding the dense (`--report`) cadence into `fit`/`gate` — the fit path already
  uses `cfg.narrative_backtest.sample_every_days` (non-overlapping). Do not override it.
- Treating "insufficient evidence, priors retained" as a failure exit — it is a
  successful outcome (`run_fit_and_gate` returns `written: False` with a note).
- A single global `calibrated` flag — the artifact carries `per_component_calibrated`
  per honesty-contract rule 7; never collapse it.

---

## Phase 1 — Baseline & run parameters (verify, decide, record)

**What to do**
1. Baseline the suite so the later regression is meaningful:
   `uv run pytest tests/narrative -q` and record pass/fail counts. (Repo note: a
   pre-existing `test_consolidation.py` failure is unrelated — baseline it, don't chase it.)
2. Confirm the starting state: `narrative_backtest.json` absent, and a live
   `narrative` CLI/dashboard card shows `"(heuristic · not backtested)"`
   (`cli.py:321`). This is the "before" for the flip.
3. Read the run parameters from config (no change unless a number is absent):
   `narrative_backtest.years`, `.sample_every_days`, `.embargo_days`,
   `.min_resolved`, `.min_independent_dates`, `.fdr_alpha`, `.horizons`,
   `.primary_horizon`, `.file`. Record them into the run log verbatim — the
   artifact's `config_hash` will pin them.

**Verify**
- [ ] Baseline counts recorded; the only red is the known-unrelated one.
- [ ] `ls narrative_backtest.json` → absent (confirms production is on priors).
- [ ] All `narrative_backtest.*` config keys resolve to concrete values (none `None`).

**Anti-pattern guard:** do not "tidy" any config number here. Changing a threshold
now changes the `config_hash` and is indistinguishable from tuning-to-pass later.

---

## Phase 2 — Measurement run: `--report` (writes nothing, gates nothing)

This is the honest look at the data *before* any fit. It is the deliverable even if
Phase 3 writes nothing.

**What to do**
1. Warm the cache / run the report:
   `uv run python -m screener.cli narrative-backtest --report`
   Expect it to be **slow and network-heavy** (~10y × the `_universe_asof` universe,
   yfinance rate-limited — `pause_s` applies). Run it once; the price cache makes
   Phase 3 cheap. If a subset is needed to iterate, `--symbols A B C` is supported.
2. Read `render_report` output. Capture into the run log:
   - resolved-row count and **`n_independent_dates`** (the real sample size),
   - the **3 primary** results (point estimate + Fama-MacBeth p-value + CI) vs the
     **~37 exploratory**,
   - the **survivorship sensitivity interval** (−50% / −100% on exited names) —
     it must appear on every primary claim,
   - the overlap caveat and cadence.

**Verify**
- [ ] `--report` wrote no file and mutated no config (`ls narrative_backtest.json`
      still absent; `git status` clean except the run log).
- [ ] The report prints **all 9 families**, the 3-vs-37 split, FDR threshold,
      overlap caveat, and the survivorship interval.
- [ ] `n_independent_dates` ≥ `min_independent_dates`; resolved rows ≥ `min_resolved`.
      If not, the honest outcome is "insufficient evidence" — stop here and record it.

**Anti-pattern guard:** do not read a single-date's ~N rows as N samples. The sample
size is independent dates. The report already does this; don't second-guess it with
a pooled statistic.

---

## Phase 3 — Fit & gate: produce the artifact (only if an edge survives)

**What to do**
1. Run the gating path (no `--report`):
   `uv run python -m screener.cli narrative-backtest`
   This does the purged train/holdout split, fits on train, and adopts a component
   **only if the embargoed holdout confirms** and it cleared FDR.
2. Read the outcome:
   - **Written:** print shows `per_component_calibrated: {…}`. Record exactly which
     components flipped `True` and which stayed `False`. Expect **few** — most likely
     only stage and/or B2 if anything. That is the correct shape.
   - **Not written:** `"holdout gate failed for every component — priors retained"`
     or `"insufficient evidence, priors retained"`. **This is a valid success.**
     Record it and skip artifact-consumer checks.
3. If written, confirm consumers pick it up **without a restart caveat**: in a fresh
   process, `resolve_calibration(cfg)` returns the artifact (matching `config_hash`),
   and a validated component's surface drops the `"(heuristic · not backtested)"`
   tag (`cli.py:321` keys off `action_calibrated`). Only the *validated* components
   should lose the tag; the rest keep it.

**Verify**
- [ ] If any gate passed: `narrative_backtest.json` exists and contains
      `config_hash`, `horizons`, `primary_horizon`, `n_train`, `n_independent_dates`,
      `train_window_end`, `harness_path`, `per_component_calibrated`.
- [ ] `action_calibrated` is `True` **iff** B2 (within-Stage-2) cleared the holdout —
      never because stage separation alone passed (rule 7, no credibility laundering).
- [ ] A validated component's CLI/dashboard card no longer says "not backtested";
      an unvalidated one still does.
- [ ] If nothing passed: no file written, `git status` shows no `narrative_backtest.json`,
      and the "priors retained" note is recorded as the result.

**Anti-pattern guard:** if a primary just misses the bar, **do not** widen the
universe, extend `years`, drop `embargo_days`, or nudge `fdr_alpha` to get it over.
Each of those is p-hacking. Record the miss; the demotion path *is* the outcome.

---

## Phase 4 — Lock in the honesty (records + regression, no new logic)

**What to do**
1. `CHANGES_LOG.md`: one entry stating **which components had measured out-of-sample
   edge and which retained priors**, with `n_independent_dates`, the run date, the
   `config_hash`, and the survivorship caveat. This is the audit trail the honesty
   contract requires.
2. Mark `plans/08-narrative-calibration.md` **superseded** by plan 10's harness (if
   the earlier plans haven't already) — a plan-10 acceptance item.
3. Confirm the guard rails already specified in plan 10 exist and pass (write only
   the ones genuinely missing — most are already in the suite):
   - no artifact → `action_calibrated is False`, note "literature prior", numbers
     equal plan-09 priors;
   - stale `config_hash` → falls back to priors + logs a warning;
   - pure-noise synthetic data → holdout gate fails, nothing written;
   - below-`min_resolved` dataset → "insufficient evidence", nothing written.
4. If Phase 3 wrote an artifact, decide (one line, record it): is
   `narrative_backtest.json` committed to the repo, or treated as a generated
   local artifact and git-ignored? Recommendation: **git-ignore it** — it is a
   fitted output tied to a data snapshot, and committing it invites a stale
   `config_hash` in review. The `config_hash` guard makes a missing file safe.

**Verify**
- [ ] `uv run pytest tests/narrative -q` — no new failures vs the Phase 1 baseline.
- [ ] `grep -nE "rolling|import ta" screener/narrative/backtest.py` is empty
      (no indicator was smuggled in).
- [ ] `CHANGES_LOG.md` names the validated vs prior-retained components.
- [ ] The four honesty regressions above are green.

---

## Phase 5 — Final verification (prove the state changed honestly)

- [ ] **Before:** every narrative component was on "literature prior" (Phase 1).
- [ ] **Measured:** the `--report` output (3 primaries + ~37 exploratory, with
      `n_independent_dates` and survivorship interval) is captured in the run log.
- [ ] **After:** either specific components carry a holdout-confirmed
      `per_component_calibrated: True` **or** the engine is now *measured* to lack
      validated edge and stays honestly on priors — and we can say which, with numbers.
- [ ] No threshold/weight/prior was changed to force a pass; `config_hash` reflects
      the unchanged config.
- [ ] Survivorship bias is disclosed on every primary claim, not silently ignored.

---

## Phase 6 — Auto-trigger recalibration (IMPLEMENTED)

So the calibration never silently rots after a config change, recalibration is
**self-triggering** — no manual re-run, no external cron to forget.

**Mechanism (all in `screener/cli.py`):**
- `_narrative_calibration_is_current(cfg)` — the single staleness predicate:
  artifact present **and** its `config_hash` matches the live config.
- `narrative-backtest --if-stale` — runs the fit/gate **only** when not current;
  a current artifact is an instant no-op (JSON read + hash compare, no network,
  no replay). This is the reusable "trigger when stale" primitive (cron-friendly).
- `cmd_narrative_backtest` writes a `narrative_backtest.running` marker around the
  expensive fit/gate and clears it in `finally`.
- `cmd_scan` calls `_maybe_trigger_narrative_recal(cfg)` after printing results:
  if calibration is stale/missing **and** no refit is in flight, it spawns a
  detached `narrative-backtest --if-stale` and returns immediately. The scan never
  blocks; the **next** scan consumes the fresh, holdout-gated artifact.

**Why this shape (not "run the backtest inside every scan"):** the replay needs
~10y × the full universe and forward returns — it cannot piggyback on the 400-day,
single-date live scan (see the plan-13 discussion). So the scan *detects* staleness
cheaply and *delegates* the heavy run to a background process. Recursion is avoided
by triggering from `cmd_scan` (CLI) only — never from the library `run_scan`, which
the backtest's own `analyze_narrative` replay sits under.

**Trigger condition is config-hash, by design.** It fires when *config* changes
(the thing that invalidates a fit), not on every new trading day. A periodic
data-freshness refit (calendar cadence) is a deliberate *non-goal* here — add a
cron calling `narrative-backtest --if-stale` on a schedule if that is wanted later.

**Verify**
- [ ] `tests/test_narrative_autotrigger.py` green (staleness predicate + spawn/skip).
- [ ] `narrative-backtest --if-stale` with a current artifact prints "skipping" and
      touches the network zero times.
- [ ] A scan with a stale/absent artifact prints the "recalibration started in the
      background" line and spawns exactly one detached run; a second scan while it
      runs spawns nothing (marker present).

**Anti-pattern guard:** the trigger must stay fire-and-forget. Never `.wait()` on
the spawned process from the scan, and never call it from `run_scan`/`backtest`.

## Files affected

| File | Action | Notes |
|---|---|---|
| `narrative_backtest.json` | CREATE (maybe) | Only if a holdout gate passes. Git-ignored (`.gitignore:18`). |
| `screener/cli.py` | MODIFY (done) | Phase 6 — `--if-stale`, `.running` marker, `_narrative_calibration_is_current`, `_maybe_trigger_narrative_recal` wired into `cmd_scan`. |
| `tests/test_narrative_autotrigger.py` | CREATE (done) | Phase 6 — staleness predicate + trigger spawn/skip. |
| `.gitignore` | MODIFY (done) | Ignore `narrative_backtest.running` marker. |
| `CHANGES_LOG.md` | MODIFY | Record validated vs prior-retained components + caveats. |
| `plans/08-narrative-calibration.md` | MODIFY | Mark superseded (if not already). |
| `.gitignore` | MODIFY (maybe) | Ignore the fitted artifact per Phase 4.4. |
| `tests/narrative/…` | MODIFY (maybe) | Only regressions genuinely missing from plan 10's set. |
| **All `screener/narrative/*.py`** | **NO CHANGE** | The harness and consumers exist. Editing them is out of scope. |

## Caveats & risks

- **Cost/time:** ~10y × the full `_universe_asof` universe over rate-limited
  yfinance is the expensive part. Phase 2 warms the cache so Phase 3 is cheap. A
  `--symbols` subset is fine for iterating but the *gating* run should use the full
  universe for `n_independent_dates`.
- **Likely outcome is modest.** Expect stage separation to be the strongest primary
  and most exploratory checks to retain priors. `action`-within-Stage-2 (B2) is a
  genuine coin-flip — the whole point is that we don't know until the holdout speaks.
- **Survivorship inflates every number.** Results are an optimistic bound. The
  −50%/−100% sensitivity interval is the honest framing; carry it.
- **Determinism:** the run must be reproducible for a fixed data snapshot. If two
  runs disagree, suspect the price cache / as-of (plan-12 spec territory), not the
  harness.

## Open question — RESOLVED

Artifact is **git-ignored** (already present at `.gitignore:18`
`narrative_backtest.json`). It is a locally-regenerated fitted output; the
`config_hash` guard makes a missing file safe. No commit, no staleness in review.
