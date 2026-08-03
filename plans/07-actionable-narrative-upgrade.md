# Plan 07 — Actionable Narrative Upgrade

Make the Market Narrative Engine (plan 06) *decision-first* instead of narrative-first.
Resolve *incoherent* output (e.g. a card that labels the same stock "Strong Technical
Structure" **and** "64% Continued Decline" with no explanation of how both are true),
replace false certainty with capped probability, and lead every card with an explicit,
**clearly-labelled-heuristic** action.

**What "kill contradiction" does and does NOT mean (read first — this reframes the whole plan):**
The "strong structure + near-term decline" pairing is **not a bug to hide — it is honest
signal**: the market genuinely is a long-term uptrend *and* a short-term pullback at the
same time. The failure in plan 06 is not that both facts appear, it's that they appear as
two *unreconciled headline claims* with no relationship stated. The fix is to **make the
divergence explicit and coherent** (one long-term horizon, one short-term horizon, a
`conflict_note` tying them), **never to collapse it into a single confident verb that
erases the ambiguity.** Every card must still let a user *see* that structure and near-term
point different ways — Phase 7's three trend chips exist precisely so the tension stays
visible. A summary that reads "Buy" while suppressing that the short-term is falling is a
regression, not the goal.

**Honesty contract (binding on Phases 2, 5, 7 — the calibration critique):**
Every score and every action verb in this plan is an **uncalibrated deterministic heuristic**.
None has been backtested — that is plan 08's job, and **plan 08 has not run yet**. Therefore:
- Capping a score at 95 (Phase 2) is *cosmetic* honesty. It prevents "100% certain" from
  appearing on screen; it does **not** make the number predictive. Do not let the cap
  become an excuse to present the number as if it were validated.
- The `action` verb (Phase 5) is a **rule-of-thumb suggestion, not a validated buy/sell
  signal.** Wherever it is shown (CLI, dashboard, composed text) it MUST carry a visible
  "heuristic — not backtested" qualifier (Phase 5c / 7). It is labelled provisional until
  plan 08 measures whether it beats the stage label alone (see "Calibration gate" below).
- No new score or verb may be presented more prominently or more confidently than the
  underlying evidence justifies. When in doubt, show the divergence, not a single answer.

**Style contract (read before touching code):** this feature is deliberately
deterministic, template-based, and reuses already-computed `snapshot`/`stage`/`leg`
fields — *no new indicators, no LLM calls, no randomness* (see the docstrings in
`screener/narrative/*.py` and plan 06 Phase 0). Every addition below must hold that
line. Thresholds live in `config.yaml`, not as magic numbers in code, mirroring
`stage_analysis` and `narrative.rating`.

---

## Phase 0 — Documentation Discovery (facts, already gathered)

### Files that own each concept (the "Allowed APIs" — do not invent others)

| Concept | File / symbol | Notes |
|---|---|---|
| Orchestration + `NarrativeResult` dataclass | `screener/narrative/__init__.py` — `analyze_narrative()`, `NarrativeResult` (L27-53) | Every new output field is added here and populated at the `return NarrativeResult(...)` (L174-206). |
| Per-timeframe direction+stage (`views`) | `screener/narrative/__init__.py` L100-116 | `views = {"daily": {...}, "weekly": {...}, "monthly": {...}}`, each `{direction, stage}`. **This already holds the raw material for Long/Intermediate/Short-term trend — reuse it, do not recompute.** |
| Cross-timeframe agreement + confluence score | `screener/narrative/confluence.py` — `check_consistency()` | Hardcodes `100.0` (L40) and `50.0`/derived (L56). |
| Wave confidence (0-1) | `screener/narrative/confidence.py` — `structural_confidence()` | Can hit exactly 1.0 → 100%. |
| Heuristic wave labels | `screener/narrative/waves.py` — `WaveLeg`, `label_legs()`, `primary_wave_label()`, `alternate_wave_label()` | `WaveLeg` carries `kind`, `direction`, `pct_move`, `fib_ratio_to_prior`. |
| Evidence checks + score | `screener/narrative/evidence.py` — `BULLISH_CHECKS`, `BEARISH_CHECKS`, `build_evidence()` | **All weights are currently `1.0` (L87, L104)** — flat, no per-factor contribution. |
| Scenarios | `screener/narrative/scenarios.py` — `build_scenarios()` | Keys off `ctx.leg.direction` (short-term) — this is *why* it disagrees with the stage-based rating. |
| Rating (structural label) | `screener/narrative/rating.py` — `RATINGS`, `build_rating()` | Keys off stage + evidence (long-term). 8-value vocabulary. **Not an action.** |
| History stats | `screener/narrative/history.py` — `summarize_history()` | Emits raw counts + one `trend_quality_note`. |
| Narrative text template | `screener/narrative/compose.py` — `compose_narrative()` | Canned sentence templates, filled from structured fields. |
| Stage + maturity + playbook | `screener/stage.py` — `classify_stage()`, `classify_maturity()`, `STAGE_PLAYBOOK`, `STAGE_MATURITY_LABELS` | `classify_stage()` returns `stage, label, reasons, playbook, sma150, sma150_slope_pct, sub_stage, maturity_label, current_price, as_of`. |
| Shared input bundle | `screener/narrative/context.py` — `NarrativeContext(stage, snapshot, leg, confluence)` | Add fields here if builders need new inputs. |
| Config | `config.yaml` `narrative:` block L169-180, `stage_analysis:` L154-167 | Add new threshold sub-blocks here. |

### Consumer surfaces (must be updated when fields change)

- **Pipeline serialization:** `screener/pipeline.py` L259-261 — `result.narrative_index[sym] = asdict(narrative)`. `asdict` auto-includes any new `NarrativeResult` field, so **no change needed here unless a nested non-dataclass object is added** (keep new fields as plain `dict`/`list`/scalars).
- **CLI:** `screener/cli.py` `cmd_narrative()` L201-233.
- **Web state:** `screener/web/app.py` L86, L205 (`state.set_narrative`).
- **Dashboard render:** `screener/web/static/index.html` — `renderNarrative()` L609-654, legend L159-195, `STAGE_LABELS` map (already defined, used L641).

### Anti-patterns to avoid (verified against current code)

- ❌ Recomputing indicators inside narrative modules — everything comes from `snapshot`/`stage`/`leg`. Grep guard: no `compute_snapshot`/`sma`/`rsi(` calls added to new files except the one already in `_timeframe_view`.
- ❌ Adding a field to `NarrativeResult` that is a custom class — breaks `asdict` at pipeline L261. Use dataclasses (asdict recurses) or plain dicts.
- ❌ Emitting a score of exactly `100` or `0` anywhere — see Phase 2.
- ❌ Registering confidence via `tqs/confidence.py::register_dimension()` — already rejected in `confidence.py` docstring; keep local.
- ❌ Turning heuristic wave labels into claimed Elliott Wave rule validation — plan 06 Phase 0 scope forbids it. Labels stay "heuristic".

### Test locations

- `tests/narrative/` (existing suite). Add per-module tests alongside existing ones. Run: `uv run pytest tests/narrative -q`.

---

## Phase 1 — Separate trend into three horizons + cap confluence

**Solves:** requirement 1 (separate Long/Intermediate/Short-term) and requirement 2
(no perfect confluence). Foundational — Phases 5-7 consume these.

### 1a. New module `screener/narrative/trend.py`

Copy the pure-function-over-`views` pattern from `confluence.py::check_consistency()`
(it already receives the same `views` dict). Add:

```python
def trend_status(views: dict, leg) -> dict:
    """Three horizon reads from the already-computed multi-timeframe views.
    monthly = long-term, weekly = intermediate, daily leg = short-term.
    Returns {long_term, intermediate, short_term} each one of
    'Uptrend'|'Downtrend'|'Sideways'|'Unknown', plus 'aligned': bool and
    'conflict_note': str explaining any long-vs-short divergence."""
```

- Long-term = `views["monthly"]["direction"]` (fallback weekly → daily).
- Intermediate = `views["weekly"]["direction"]`.
- Short-term = `leg.direction` (the current daily leg) — this is the field
  `scenarios.py` already keys off, so short-term trend and the primary scenario now
  agree *by construction*.
- `None` direction → `"Unknown"`; map `up`→`Uptrend`, `down`→`Downtrend`.
- `conflict_note`: when long-term ≠ short-term, produce e.g. *"Long-term uptrend intact;
  short-term pullback in progress"* — this string is what lets the summary card show a
  strong structure **and** a near-term decline without reading as a contradiction.

### 1b. Cap confluence in `confluence.py`

- L40: change `100.0` → `float(cfg.narrative.confluence_max)` (new config, default `95`).
  Pass `cfg` into `check_consistency()` (currently takes only `views`) **or** clamp at
  the call site in `__init__.py` L117 with `min(..., 95)` — prefer passing `cfg` for
  one source of truth.
- L56 derived branch: wrap final score in `min(score, cfg.narrative.confluence_max)`.
- Add to the returned dict a `score_factors: list[str]` naming what raised/lowered it
  (e.g. `"all 3 timeframes present (+)"`, `"weekly/daily direction disagree (−)"`) —
  requirement 2's "clearly explain which factors".

### 1c. Wire into `analyze_narrative()` and `NarrativeResult`

- After L117 (`confluence = ...`), call `trend_status(views, current_leg)`.
- Add `NarrativeResult` fields: `trend_long: str`, `trend_intermediate: str`,
  `trend_short: str`, `trend_conflict_note: str`, `confluence_factors: list`.
- Populate in the `return` block.

### Config additions (`config.yaml` under `narrative:`)

```yaml
  confluence_max: 95            # never output a perfect confluence score
```

### Verification

- [ ] `uv run pytest tests/narrative -q` green.
- [ ] New `tests/narrative/test_trend.py`: a Stage-2 stock with monthly=up, daily
      leg=down yields `trend_long="Uptrend"`, `trend_short="Downtrend"`, and a non-empty
      `conflict_note`.
- [ ] `grep -n "100.0" screener/narrative/confluence.py` returns nothing (or only comments).
- [ ] `uv run python -m screener.cli narrative --symbols <one>` runs without error.

### Anti-pattern guards

- Do **not** recompute directions — read them from `views`. If `views` lacks a
  timeframe (short history), that horizon is `"Unknown"`, not an error.

---

## Phase 2 — Probabilistic scores (never 100/0) + weighted evidence

**Solves:** requirement 2 (cap all scores) and requirement 9 (weighted, ranked evidence).

### 2a. Weighted evidence in `evidence.py`

Currently `_run_checks` (L83-96) uses `weights = {name: 1.0 ...}` — flat. Change to a
per-check weight map so `evidence_score()` (reused from `tqs`) already respects it, and
return each passing factor's contribution.

- Add module-level `CHECK_WEIGHTS: dict[str, float]` (e.g. `rising_ma_slope: 0.25`,
  `positive_relative_strength: 0.20`, `timeframes_aligned: 0.15`, `volume_expansion: 0.15`,
  `stage_2: 0.15`, `obv_rising: 0.10`, `macd_bullish: 0.10`, `impulse_leg_up: 0.10`, and
  bearish analogues). These are literature priors — mark with a `# ponytail:` comment,
  same as `rating.py` L5.
- In `_run_checks`, use `CHECK_WEIGHTS.get(name, 1.0)` instead of `1.0`.
- Return, alongside `reasons`, a `contributions: list[dict]` — `[{factor, label,
  weight_pct, direction}]` sorted by `weight_pct` desc, **only for passing checks**.
- In `build_evidence()`, add `weighted_evidence` to the returned dict: merged
  bullish/bearish contributions, ranked, signed (e.g. `"150-DMA slope rising +25%"`,
  `"current corrective leg −15%"`) — exactly requirement 9's example format.

### 2b. Clamp composite scores in `__init__.py`

- `structural_confidence()` (`confidence.py` L21): clamp result to `0.95` max so
  Confidence/Wave-confidence never reads 100%. One-line change: `min(..., 0.95)`.
- `narrative_score` (L149-157) and `structural_quality` (L148): clamp to `[5, 95]`.
- `risk_score = 100 - narrative_score` (L158) then naturally lands in `[5, 95]`.

### Verification

- [ ] New `tests/narrative/test_evidence_weights.py`: a fully-bullish context produces
      `weighted_evidence` ranked descending, top factor ≈ highest weight, and
      `evidence_score < 100`.
- [ ] Assert no `NarrativeResult` numeric score can exceed 95 or be below 5 (parametrized
      extreme-input test).
- [ ] `uv run pytest tests/narrative -q` green.

### Anti-pattern guards

- Weights are a *ranking/explanation* device; do not change the pass/fail predicates in
  `BULLISH_CHECKS`/`BEARISH_CHECKS`.

---

## Phase 3 — Stage Health metrics

**Solves:** requirement 4 (Stage Health, Trend Quality, Base Quality, Accumulation Score,
Distribution Risk, Breakout Readiness — all 0-100 for cross-stock comparison).

### New module `screener/narrative/stage_health.py`

Copy the "pure function of `snapshot` + `stage` + threshold-config" pattern from
`stage.py::classify_maturity()`. Every metric is a 0-100 derivation from **fields already
in `snapshot`** — no new indicators.

```python
def stage_health(stage: int | None, snapshot: dict, leg, history: dict, cfg) -> dict:
    """All values 0-100 (clamped [0,100]). Comparable across symbols."""
```

Metric → inputs (all present in `snapshot`; confirm each with a grep before use):

| Metric | Derivation (inputs already computed) |
|---|---|
| `stage_health` | Composite: agreement of `sma150_slope_pct` sign with stage + distance-from-MA sanity. High for a clean Stage 2 on a rising MA, low for Stage 2 far extended (`ext_pct` from `close`/`sma150`). |
| `trend_quality` | From `history` (Phase 4 output) — persistence of impulse vs corrective legs + `sma150_slope_pct` magnitude. |
| `base_quality` | `bb_squeeze` + tightness (`atr_pct`) + proximity to breakout (`dist_to_52w_high_pct`). Meaningful in Stage 1; low/`n/a` in Stage 4. |
| `accumulation_score` | `rel_volume`, `obv_rising`, positive `rs_*`. Mirrors `compose.py::_institutional_read()` logic — reuse its thresholds. |
| `distribution_risk` | Inverse: weak volume on advance, falling OBV, negative RS, Stage 3/4. |
| `breakout_readiness` | `bb_squeeze` + `dist_to_52w_high_pct` small + rising volume — high when coiled near highs. |

- Return a flat `dict[str, float]`. Add a single `NarrativeResult` field
  `stage_health: dict` (asdict-safe).
- Wire in `analyze_narrative()` after evidence/history are built.
- Thresholds → new `config.yaml` block `narrative.health:` (reuse existing
  `stage_analysis` values where sensible rather than duplicating).

### Verification

- [ ] New `tests/narrative/test_stage_health.py`: all six metrics in `[0,100]`; a clean
      Stage-2 fixture scores `stage_health` high + `distribution_risk` low; a Stage-4
      fixture inverts it.
- [ ] `grep -nE "compute_snapshot|\.rolling\(|ta\." screener/narrative/stage_health.py`
      returns nothing (no recomputation).

### Anti-pattern guards

- If a required `snapshot` field is missing/NaN, that metric returns a neutral `50`, not
  a crash — match `classify_maturity`'s `None`-guarding style.

---

## Phase 4 — Wave confidence, correction classification, actionable history

**Solves:** requirements 5 (Primary/Alternate counts + Wave Confidence % + evidence),
6 (Healthy Pullback vs Trend Failure), 7 (raw stats → conclusions).

### 4a. Wave counts with confidence + evidence — `waves.py`

Keep it heuristic (scope-locked). Replace the two bare-string helpers with a structured
read while **keeping** the string helpers for back-compat text:

```python
def wave_read(legs, wave_confidence: float) -> dict:
    """{primary: {label, confidence_pct, evidence: [..]},
        alternates: [{label, confidence_pct, evidence}],
        note: 'heuristic, not a validated Elliott count'}"""
```

- `primary.confidence_pct` = `round(wave_confidence*100)` (already capped ≤95 by Phase 2).
- `alternates` = at least the existing `alternate_wave_label` interpretation, each with a
  *lower* confidence and its own one-line evidence (leg size / fib ratio / trend
  alignment from `WaveLeg` fields). Never force a single interpretation (requirement 5).
- `evidence` per count cites concrete `WaveLeg` numbers already computed
  (`pct_move`, `fib_ratio_to_prior`, `direction`, `kind`).

### 4b. Correction classifier — new `screener/narrative/correction.py`

```python
def classify_correction(leg, stage: int | None, snapshot: dict, history: dict, cfg) -> dict | None:
    """None if current leg is not corrective. Else one of:
    'Healthy Pullback' | 'Normal Consolidation' | 'Distribution' |
    'Potential Trend Failure', with a 'why'."""
```

Decision inputs (all already available):
- depth = `abs(leg.pct_move)` vs `history['longest_impulse_pct']` / fib ratio.
- `sma150_slope_pct` sign (rising MA + shallow pullback → Healthy).
- volume: falling volume on the pullback → Healthy; rising volume down → Distribution.
- stage: Stage 3/4 corrective → lean Distribution / Trend Failure.
- shallow + flat → Normal Consolidation; deep + rising-volume-down + broken MA →
  Potential Trend Failure.

### 4c. Actionable history — `history.py`

Replace the raw-count `trend_quality_note` (L26-34) with a *conclusion*
(requirement 7). Keep the raw numbers in the returned dict (still useful for
`stage_health`), but the human-facing note becomes e.g.:
- "Trend persistence above average — impulse legs outrun corrections ~2:1."
- "Frequent shallow corrections — consistent with steady institutional demand."
- "Choppy, no dominant direction — low trend quality."

Derive the label from `completed_cycles`, avg impulse vs avg correction size (already
computed L27), and `avg_fib_ratio`.

### 4d. Wire into `analyze_narrative()` + `NarrativeResult`

New fields: `wave_read: dict`, `correction: dict | None`. Feed `wave_read` from `wave_confidence`
computed at L123. Feed `correction` before rating (Phase 5 consumes it).

### Verification

- [ ] `tests/narrative/test_waves.py` extended: `wave_read` has primary + ≥1 alternate,
      both with `confidence_pct` ≤ 95 and non-empty `evidence`.
- [ ] New `tests/narrative/test_correction.py`: shallow pullback on rising MA →
      "Healthy Pullback"; deep decline + rising down-volume + Stage 4 →
      "Potential Trend Failure".
- [ ] `history` note strings contain no bare "N impulse legs and M corrective legs"
      phrasing (grep the composed narrative in an end-to-end test).

---

## Phase 5 — Explicit Action recommendation + specific time horizons

**Solves:** requirement 3 (Buy/Wait/Hold/Reduce/Watchlist/Avoid + change conditions) and
requirement 8 (concrete timelines). Depends on Phases 1, 3, 4.

> **Read the Honesty contract first.** The `action` verb produced here is an *uncalibrated
> heuristic* derived from the stage/trend/correction signals — **not** a validated trade
> signal. It ships **labelled provisional** and every surface that renders it must say so
> (5c, Phase 7). Whether it earns the "provisional" label being dropped is decided by plan
> 08, not this plan — see the **Calibration gate** at the end of this phase.

### 5a. Action engine — extend `rating.py` (do not replace `build_rating`)

Add `build_action(ctx, trend_status, correction, stage_health, evidence, cfg) -> dict`:

```python
{"action": "Buy"|"Wait"|"Hold"|"Reduce"|"Watchlist"|"Avoid",
 "conditions_to_change": ["...", "..."],   # what flips the call
 "primary_driver": "one-line why",
 "calibrated": False,                       # plan 08 flips this once backtested
 "disclaimer": "Heuristic suggestion — not backtested. See stage label for the raw call."}
```

`calibrated` is a hard-coded `False` in this plan (there is nothing to calibrate against
yet). It is a real field, not decoration: Phase 7 keys the visible "heuristic — not
backtested" qualifier off it, so when plan 08 lands and flips it to `True` per-engine, the
qualifier disappears automatically with no UI edit. Until then it is `False` everywhere.

Decision table (reconciles the three trend horizons — **this is the fix for the headline
contradiction**):

| Long-term | Short-term | Correction class | → Action |
|---|---|---|---|
| Uptrend (Stage 2) | Uptrend | — | **Buy** (if not extended / 2D) / **Hold** if already trending |
| Uptrend (Stage 2) | Downtrend | Healthy Pullback / Normal | **Hold** (buy-the-dip condition) |
| Uptrend (Stage 2) | Downtrend | Distribution / Trend Failure | **Reduce** |
| Basing (Stage 1) | any | — | **Watchlist** (breakout condition) |
| Topping (Stage 3) | — | — | **Reduce** |
| Declining (Stage 4) | — | — | **Avoid** |
| Mixed / Unknown | — | — | **Wait** |

- `conditions_to_change` = concrete, e.g. *"close above 52-week high on >1.5× volume →
  Buy"*, *"weekly close below 150-DMA → Reduce"*. Reuse the invalidation/confirmation
  strings already in `build_rating` (L79-83) and `confirmation_levels`.
- Keep `build_rating`'s structural label as the **Long-term Trend rating** (relabel in
  UI, Phase 7) — the action is the new final word.

### 5b. Specific time horizons — extend `STAGE_PLAYBOOK` (`stage.py` L35-67)

Vague timelines ("months to years") → per-stage structured estimates. Add to each
playbook entry:

```python
"horizons": {
    "expected_pullback": "2–6 weeks",
    "trend_continuation": "6–12 months",
    "reassessment": "Weekly",
}
```

Fill per stage (Stage 1 pullback n/a; Stage 4 continuation = decline duration). These are
literature priors — one `# ponytail:` comment covers them.

### 5c. Wire

- `NarrativeResult` new fields: `action: str`, `action_conditions: list`,
  `action_driver: str`, `action_calibrated: bool`, `action_disclaimer: str`, `horizons: dict`.
- Populate `horizons` from `stage_result["playbook"]["horizons"]` (or neutral default
  when unclassified).
- `action_calibrated` is `False` for the whole of this plan; `action_disclaimer` carries
  the "heuristic — not backtested" string. Both flow through `asdict` to every consumer.

### Verification

- [ ] New `tests/narrative/test_action.py`, parametrized across the decision table above —
      at minimum the Stage-2-healthy-pullback row yields **Hold** (not Buy, not Avoid),
      and a Stage-2 stock in a Distribution correction yields **Reduce**.
- [ ] `action` ∈ the six-value vocabulary for every fixture.
- [ ] Every fixture returns `action_calibrated is False` and a non-empty `action_disclaimer`
      (the honesty contract is enforced by test, not just convention).
- [ ] `horizons` present and non-vague (no substring "months to years") in the composed output.

### Anti-pattern guards

- Action is *derived* from existing signals, not a fresh independent scoring pass — same
  discipline as `build_rating`'s docstring (L1-3).
- Do **not** present the action anywhere without its disclaimer. A grep guard in Phase 8
  checks that no render path emits the verb without the qualifier.

### Calibration gate (answers "what do you tear out if plan 08 says it's no better?")

This is the ordering the critique flagged: we are shipping an action verb *before* the
plan that validates it. That is acceptable **only** because everything here is built to be
cheaply reversible and clearly labelled provisional:

- **Nothing downstream depends on the action being *correct*** — Phases 1–4 (trend
  horizons, capped scores, stage-health, wave read, correction class) stand on their own
  as *descriptions* and remain useful regardless of plan 08's verdict. Only Phase 5's
  verb and Phase 7's "Recommended Action" slot are on trial.
- **Plan 08 exit criterion (record it now):** if the backtest shows `action` does **not**
  beat the raw stage label on expected value, the response is *not* a rewrite — it is
  (a) leave `action_calibrated = False` permanently, (b) demote the action from the
  primary slot to a secondary "heuristic view" line in Phase 7, and (c) keep the stage
  label as the headline. No Phase 1–4 field is touched.
- **Consider running plan 08's measurement harness against a stub action first.** If the
  action logic is trivial to stub, a minimal EV check *before* Phase 7's prominent card is
  the lazy hedge — it costs one throwaway backtest and tells you whether to invest in the
  summary card at all. Not blocking, but cheaper than building the card twice.

---

## Phase 6 — Recompose narrative text around the new structure

**Solves:** requirement 1 (no contradictory prose) + folds in 5/6/7 conclusions.

### `compose.py::compose_narrative()` (L33-61)

Extend the signature to accept `trend_status`, `action`, `correction`, `wave_read`, and
reorder the sentence template so it reads decision-first and never contradicts itself:

1. **Trend status line:** "Long-term {X}, intermediate {Y}, short-term {Z}." + the
   `conflict_note` when they diverge. (Directly prevents the "strong structure + 64%
   decline" contradiction — both facts now sit in one coherent sentence.)
2. Stage + maturity (existing L50-51).
3. Wave read: primary + alternate with confidence % (from `wave_read`).
4. If corrective: the correction classification + why.
5. Institutional read (existing `_institutional_read`).
6. Actionable trend-quality conclusion (Phase 4c note, not raw counts).
7. Most-likely scenario (existing) — now consistent with short-term trend by construction.
8. **Action line last:** "{action} — {driver}. This changes if: {conditions}."

### Verification

- [ ] End-to-end test: for a Stage-2 stock whose top scenario is a decline, the composed
      text contains both "Long-term Uptrend" and the decline scenario **without** asserting
      "strong structure" as the near-term call — the action line resolves it.
- [ ] No raw "N impulse legs and M corrective legs" substring in composed text.

---

## Phase 7 — Decision-first Summary Card (dashboard + CLI)

**Solves:** requirement 10 (redesign the first screen) and surfaces every field from
Phases 1-6.

### 7a. Dashboard `renderNarrative()` (`index.html` L609-654)

Add a **summary card per symbol** (a compact block above/replacing the current dense row)
answering, in this order, requirement 10's list:

1. Overall Rating (the structural/long-term label, relabeled "Long-term structure")
2. **Recommended Action** (big, primary) + `action_conditions` on hover. **When
   `action_calibrated` is false (always, in this plan) render a persistent inline
   qualifier next to the verb — e.g. a small "heuristic · not backtested" tag, not a
   hover-only tooltip.** The verb must never appear naked. This is the honesty contract's
   load-bearing surface: it is the difference between "Buy" reading as a validated signal
   and reading as a rule-of-thumb.
3. Stage & Stage Health (`stage_health.stage_health` + sub-stage/maturity)
4. Current Elliott Context (`wave_read.primary.label` + confidence %, alternates on hover)
5. Trend Status — Long / Intermediate / Short (three chips; **divergence highlighted, not
   hidden**). When the horizons disagree, the three chips + `conflict_note` are the point:
   the card must let the user see a strong long-term structure sitting *next to* a falling
   short-term at a glance. Do not let the single action verb visually dominate to the point
   that the divergence disappears — the chips carry the honest ambiguity the verb collapses.
6. Probability of Next Scenario (top scenario name + %)
7. Ideal Entry Zone (`entry` / playbook)
8. Invalidation Level (`invalidation_levels.description`)
9. Risk Rating (`risk_score`)
10. Confidence (`wave_confidence` as %, ≤95)

- Keep the existing detailed table below the card (progressive disclosure — matches the
  existing `<details>`/collapse pattern at L624). Reuse existing `esc()`, `fmt()`,
  `sortArrow`, `STAGE_LABELS`, and the `stageDetailsOpen`/`narrDetailsOpen` state pattern.
- Update the legend (L159-195): define Action vocabulary, the three trend horizons,
  the six Stage-Health metrics, and state plainly: **"All scores and the Recommended
  Action are uncalibrated heuristics — capped at 95, not backtested. The action is a
  rule of thumb, not a validated buy/sell signal."** (The 95-cap is cosmetic; say so.)
- Add the six stage-health metrics + action as sortable columns/filters (reuse the
  existing `onNarrSort`/filter machinery L604-607) so cross-stock comparison (req 4) works.

### 7b. CLI `cmd_narrative()` (`cli.py` L201-233)

Prepend a decision block per symbol before the narrative text:

```
ACTION: Hold  (heuristic · not backtested)   [Long-term Uptrend / Intermediate Sideways / Short-term Downtrend]
Stage 2B — Established Trend | Stage Health 78 | Confidence 71%
Wave: Likely corrective leg, down (primary 62%) | Alt: still-impulse (38%)
Entry: ... | Invalidation: ... | Risk 34
Change if: <conditions>
```

The `(heuristic · not backtested)` tag is driven by `action_calibrated` being false — same
source as the dashboard tag, so the two surfaces can never disagree.

Then the existing detail lines. Keep the capped scores.

### Verification

- [ ] `uv run python -m screener.cli narrative --symbols <one>` prints an ACTION line
      with one of the six verbs and the three trend horizons.
- [ ] Manual dashboard check: run a scan, load `/`, confirm the summary card shows all
      ten fields and that a Stage-2-in-pullback symbol reads coherently (no
      strong-structure-vs-decline contradiction). (Use the existing local server flow;
      note port-8765 conflict seen in prior sessions — kill stale PIDs first.)
- [ ] `uv run pytest -q` full suite green (was 280 passing before this plan).

### Anti-pattern guards

- Do not re-render and lose `<details open>` state — the prior session fixed this;
  preserve the `narrDetailsOpen`/`stageDetailsOpen` ontoggle pattern.

---

## Phase 8 — Final verification

1. `uv run pytest -q` — full suite green; new tests from Phases 1-6 included.
2. Anti-pattern greps (all must be empty):
   - `grep -rnE "compute_snapshot|\.rolling\(|import ta" screener/narrative/stage_health.py screener/narrative/correction.py screener/narrative/trend.py`
   - `grep -rn "100.0" screener/narrative/confluence.py` (only comments allowed)
   - composed narrative contains no `"impulse legs and"` raw-count substring (assert in an e2e test)
3. Score-ceiling invariant test: across randomized/extreme fixtures, no exposed score
   (confluence, evidence, narrative, structural_quality, wave confidence) is >95 or <5.
4. Contradiction invariant test: for any symbol, `trend_short` direction matches the
   top scenario's direction (they share `leg.direction` by construction) — assert it.
5. **Honesty invariant tests (the calibration critique, enforced):**
   - every `NarrativeResult` has `action_calibrated is False` and a non-empty
     `action_disclaimer` (nothing in this plan may claim calibration).
   - the composed narrative and the CLI action line both contain the "heuristic" /
     "not backtested" qualifier — assert the substring; grep guard that the action verb
     never appears in a render path without it.
   - a divergence fixture (long-term up, short-term down) still surfaces **both** the
     long-term-uptrend chip *and* the short-term-downtrend chip in the rendered card —
     the ambiguity is shown, not collapsed.
6. `uv run python -m screener.cli narrative --symbols <2-3 real symbols>` and one full
   dashboard scan — eyeball a Stage-2-in-pullback and a Stage-4 name for coherence, and
   confirm the action reads as a labelled heuristic, not a naked imperative.
7. Update `CHANGES_LOG.md` with the new fields and the config additions.

---

## Config summary (all additions in one place, `config.yaml` under `narrative:`)

```yaml
  confluence_max: 95
  health:            # 0-100 metric thresholds (reuse stage_analysis values where noted)
    # accumulation: rel_volume / obv / rs thresholds — mirror volume: block
    # base_quality: bb_squeeze + atr_pct + dist_to_52w_high
    # (fill during Phase 3 against the exact snapshot fields present)
  weights:           # per-evidence-factor contribution, sums are normalized in code
    rising_ma_slope: 0.25
    positive_relative_strength: 0.20
    timeframes_aligned: 0.15
    volume_expansion: 0.15
    stage_2: 0.15
    obv_rising: 0.10
    macd_bullish: 0.10
    impulse_leg_up: 0.10
```

## Dependency order

Phase 1 → 2 → (3, 4 parallel) → 5 → 6 → 7 → 8. Each phase is self-contained: it names its
files, the exact lines to touch, the copy-from pattern, and its own test gate.
