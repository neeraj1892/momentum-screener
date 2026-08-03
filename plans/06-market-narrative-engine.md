# Plan 06: Market Narrative Engine

**Status:** Draft — ready for Phase 1 execution
**Precondition:** none blocking (additive only; new top-level package `screener/narrative/`; touches `screener/data/provider.py`, `screener/data/yfinance_provider.py`, `screener/core/features.py`, `screener/pipeline.py`, `screener/cli.py`, `screener/web/state.py`, `screener/web/app.py`, `screener/web/static/index.html`, `config.yaml`, `tests/conftest.py`; does not change `momentum`/`value`/`stage` scoring, vetoes, or existing test baselines)
**Goal:** Produce, per scanned symbol, a coherent multi-timeframe technical narrative — what phase the stock is in, how it got there, what buyers/sellers are likely doing, supporting vs. contradicting evidence, multiple probability-weighted scenarios, and a decision-support rating — as a new independent analysis layer. Not a replacement for Elliott Wave counting as gospel: this ships a **heuristic** wave/structure labeling (confirmed with the user), not a fully rule-validated Elliott Wave engine. Intraday is out of scope for v1 (confirmed with the user) — monthly → weekly → daily only.
**Source:** Direct read of `screener/indicators/engine.py`, `screener/filters/trend.py`, `screener/data/provider.py`, `screener/data/yfinance_provider.py`, `screener/regime.py`, `screener/core/regime_engine.py`, `screener/core/features.py`, `screener/pipeline.py:43-260`, `screener/core/fusion.py`, `screener/core/decision_engine.py`, `screener/scoring/*`, `screener/tqs/domain.py`, `screener/tqs/confidence.py`, `screener/tqs/quant/recalibrate.py`, `screener/tqs/engine.py`, `screener/web/state.py`, `screener/web/app.py`, `screener/web/static/index.html`, `TQS_DESIGN.md`, `RECOMMENDATION_ARCHITECTURE.md`, `screener/stage.py` (direct precedent), `plans/05-stage-analysis-picks.md` (direct precedent), `tests/conftest.py`. Four parallel fact-finding passes over this codebase confirmed every claim below — no invented APIs.

---

## Phase 0: Diagnosis + confirmed scope

### What already exists vs. what's genuinely new

| Ingredient the spec needs | Status |
|---|---|
| RSI, MACD, ADX, ATR, OBV, Bollinger, VWAP, relative strength, 52w high/low, SMA150+slope | **Exists** — `compute_snapshot()`, `indicators/engine.py:193` |
| Weinstein 4-stage classification | **Exists** — `screener/stage.py`, reused as-is |
| Market-level regime/trend classifier (precedent for "bucket everyone, not a Strategy") | **Exists** — `MarketRegimeEngine.classify()`, `core/regime_engine.py:44` |
| Sector/benchmark relative strength | **Exists** — `regime.py:60` `compute_sector_rs`, `indicators/engine.py:176` `relative_strength` |
| Evidence-score / confidence-dimension / block-rank machinery | **Exists** — `screener/tqs/quant/recalibrate.py:79` `evidence_score()`, `screener/tqs/domain.py:34-40` `BlockResult`, `screener/tqs/confidence.py` pluggable `register_dimension()` — reuse, don't reinvent |
| Weekly/monthly OHLCV bars | **Does not exist** — `YFinanceProvider._ohlcv` never passes `interval=`, only daily bars are ever fetched or cached (`data/yfinance_provider.py:69`) |
| Daily→weekly/monthly resampling | **Does not exist** — the only `resample()` call in the repo resamples a backtest equity curve (`backtest/engine.py:338`), not OHLCV bars |
| Zigzag/pivot detection with a reversal-% threshold | **Does not exist** — `swing_points()` (`filters/trend.py:30`) is a naive fixed-order local-extremum scan on **close only**, no threshold, no high/low usage, and is a **known noise source** (commit `3e5410a` had to stop `stage.py` from trusting it for Stage-4 detection) |
| Elliott Wave / wave-count / Fibonacci-retracement code | **Does not exist anywhere** — confirmed by exhaustive `grep -rni "elliott\|wave_count\|fibonacci\|zigzag"` across the whole repo, zero hits |
| Generic multi-signal evidence/confidence combinator on the live scan path | **Does not exist** — `core/fusion.py` combines *strategy candidates for one symbol* (not weighted signals), is gated behind the off-by-default `cfg.experimental.strategy_orchestration` flag, and its "confidence" is a sum of per-strategy weights, not evidence-count-derived |
| Narrative/scenario text generation | **Does not exist** — closest analog is `stage.py`'s static `STAGE_PLAYBOOK` dict (canned text keyed by stage number), not confluence-driven |

### Decisions confirmed with the user before writing this plan

1. **Wave labeling is heuristic, not rule-validated.** Build a proper %-threshold zigzag (fixing the known `swing_points` noise problem) and label legs impulse/corrective using ratio + alternation heuristics. Output is explicitly caveated as an approximation — no claim of a single "correct" Elliott count, no exhaustive rule-engine (wave-3-never-shortest, wave-4-never-overlaps, etc.). A full rule-validated engine was explicitly rejected as out of scope: it's a multi-week research problem with no guaranteed payoff, and the spec's own "Future Integration" section already treats this whole feature as unproven pending historical evidence.
2. **No intraday in v1.** Monthly → weekly → daily only. Intraday isn't fetched anywhere in this codebase today; adding a new intraday data path is a separate effort the spec marks optional.
3. **New top-level package: `screener/narrative/`.** Sibling to `screener/tqs/` and `screener/recoanalyzer/`, per the confirmed dependency shape (self-contained analysis subsystems live at the top level, `screener/core/` is reserved for engines every strategy depends on). Not nested under `tqs/` (a specific probability-calibration engine) or `core/`.
4. **Reuse TQS's evidence/confidence primitives, don't rebuild them.** `evidence_score()`, `BlockResult`, and `confidence.register_dimension()` already exist and do exactly what the spec's "Evidence Engine" and "Decision Support confidence" ask for. Register the narrative engine's evidence blocks through these rather than writing a parallel combinator.
5. **Additive-only, independent of scoring**, per the spec's own instruction: no change to `momentum.py`/`value.py`/`stage.py` scoring or vetoes, no automatic influence on recommendation ranking in this plan.

### Allowed APIs / reuse — nothing new to install

- `compute_snapshot(df, benchmark, cfg)` — `indicators/engine.py:193` — full indicator surface, callable per-timeframe once resampled bars exist.
- `classify_stage(df, snapshot, cfg)` — `stage.py:56` — Weinstein stage, reused as one evidence input, not recomputed.
- `MarketRegimeEngine.classify()` — `core/regime_engine.py:44` — architectural precedent: deterministic classifier + derived confidence/persistence, "bucket everyone" shape to mirror.
- `compute_sector_rs`, `compute_breadth` — `regime.py:60,46` — group-relative-strength inputs for the "institutional behavior" narrative.
- `evidence_score(branks, weights)` — `tqs/quant/recalibrate.py:79` — reuse for the Evidence Score field.
- `BlockResult` — `tqs/domain.py:34-40` — reuse as the shape for each narrative evidence block (bullish/bearish groupings).
- `Confidence` / `register_dimension()` / `build_confidence()` — `tqs/confidence.py:14,20,27,41,45` — register a new `"narrative_structural"` or similar dimension rather than writing a new confidence combinator.
- Feature registration two-liner — `core/features.py:46-69` (`FEATURE_REQUIREMENTS`) + `:180-182` (gated call in `compute_symbol`) — exact pattern `stage` used, copy verbatim for `narrative`.
- Per-symbol compute loop (no new pass) — `pipeline.py:242-260`.
- `ScanResult` dataclass — `pipeline.py:43-55` — add a field next to `stage_buckets`.
- CLI subcommand pattern — `cli.py:821-829` (`sg = sub.add_parser("stage", ...)`) + `cmd_stage` `cli.py:156-192`.
- `StateStore.set_stage_buckets` — `web/state.py:127-130` — template for `set_narrative`.
- `StateOut.stage_buckets` — `web/app.py:85` — template field; insertion point `web/app.py:203` inside `run_scan_background`.
- `renderStage()` / `STAGE_LABELS` JS — `web/static/index.html:435-467` — template for `renderNarrative()`.
- Test fixtures — `tests/conftest.py`: `make_uptrend`, `make_downtrend`, `make_basing`, `make_topping`, `make_value_setup`, `make_bull_benchmark`, `make_bear_benchmark`, `cfg` — reused for wave/scenario test shapes; new fixtures only where a genuinely new price shape is needed (multi-leg impulse-correction sequence).

**Anti-patterns to avoid:** no weekly-bar fetch added to `YFinanceProvider` without a resampling fallback (`interval="1wk"` from `yfinance` is unreliable for NSE tickers historically in this ecosystem — resample daily bars locally instead, it's deterministic and reuses data already cached); no rebuilding `swing_points()` in place (it's used elsewhere, e.g. `stage.py`, `higher_highs_lows` — leave it untouched, add a **new** zigzag function instead); no new `Strategy` subclass; no second universe-loading pass in `pipeline.py`; no parallel evidence-combinator reinventing `tqs/confidence.py`; no automatic wiring into `momentum.py`/`value.py`/recommendation ranking; no LLM/network calls for narrative text — it must stay a deterministic, testable template composition like `STAGE_PLAYBOOK`, not a generative call.

---

## Phase 1: Multi-timeframe data foundation

**Goal:** Get monthly/weekly/daily OHLCV bars for a symbol from the daily bars already fetched — no new provider dependency, no new network calls.

### 1.1 — new file `screener/narrative/resample.py`

```python
"""Daily -> weekly/monthly OHLCV resampling. Pure pandas, no new dependency.
No weekly/monthly bar-fetching exists in this codebase (only daily, see
plans/06 Phase 0) — this derives them locally from cached daily bars."""
from __future__ import annotations
import pandas as pd

_RULES = {"weekly": "W-FRI", "monthly": "ME"}

def resample_ohlcv(df: pd.DataFrame, timeframe: str) -> pd.DataFrame:
    rule = _RULES[timeframe]
    agg = {"open": "first", "high": "max", "low": "min", "close": "last", "volume": "sum"}
    out = df.resample(rule).agg(agg).dropna(how="any")
    return out
```

Reuses the same `resample()` API already used for equity curves at `backtest/engine.py:338`, applied to OHLCV columns instead — no new pandas concept introduced.

**Verify:** `uv run python -c "from screener.narrative.resample import resample_ohlcv; print('ok')"`; a one-off script check that `resample_ohlcv(df, 'weekly')` row count ≈ `len(df) / 5` and `'monthly'` ≈ `len(df) / 21`.

### 1.2 — `config.yaml` — new `narrative` block

```yaml
narrative:
  enabled: true
  min_daily_bars: 400          # ~19 months, enough for a monthly view with history
  zigzag_pct: 5.0               # minimum % reversal to register a new zigzag pivot
  timeframes: [monthly, weekly, daily]
```

**Verify:** `uv run python -c "from screener.config import load_config; c=load_config(); print(c.narrative.zigzag_pct)"` → `5.0`.

---

## Phase 2: Zigzag pivot detector (fixes the known `swing_points` noise problem)

**Goal:** A %-threshold zigzag over high/low (not close-only), tagged with date and pivot type — the actual missing ingredient for wave-leg detection. Does not touch `filters/trend.py::swing_points` (still used elsewhere) — this is a new, separate, stricter detector.

### 2.1 — `screener/narrative/zigzag.py`

```python
"""%-threshold zigzag pivot detector. Distinct from filters/trend.py's
swing_points (close-only, fixed-order, no threshold, known noisy per the
stage.py fix in commit 3e5410a) — this uses high/low and a minimum reversal
% so a single noisy bar can't flip a pivot."""
from __future__ import annotations
from dataclasses import dataclass
import pandas as pd

@dataclass
class Pivot:
    date: pd.Timestamp
    price: float
    kind: str  # "high" | "low"

def find_zigzag(df: pd.DataFrame, pct_threshold: float) -> list[Pivot]:
    """Walk high/low bars; register a new pivot only once price reverses
    pct_threshold % from the running extreme since the last confirmed pivot."""
    ...
```

Algorithm: track a running direction (`up`/`down`, seeded from the first `pct_threshold`-sized move), running extreme price + date; on each bar, if price extends the extreme in the current direction, update the extreme; if price reverses by ≥ `pct_threshold`% from the extreme, confirm the extreme as a `Pivot` and flip direction. Standard zigzag construction — no new theory, just a %-threshold state machine.

**Verify:** unit test with a hand-built 3-leg synthetic series (up 10%, down 7%, up 12%) confirms exactly 3 pivots at the expected turning points, and confirms a single 1-bar noise spike smaller than `pct_threshold` does NOT register a pivot (the exact failure mode `swing_points` had).

---

## Phase 3: Heuristic wave/leg labeling

**Goal:** Turn a zigzag's pivot sequence into labeled legs (impulse vs. corrective, by relative size + alternation heuristic) and identify the current (incomplete) leg — the "Primary Wave" / "Alternate Wave" structured fields the spec asks for, explicitly heuristic.

### 3.1 — `screener/narrative/waves.py`

```python
"""Heuristic wave-leg labeling — NOT a rule-validated Elliott Wave engine
(confirmed scope decision, plans/06 Phase 0). Labels each zigzag leg as
'impulse' (larger, trend-aligned move) or 'corrective' (smaller countertrend
move) using relative leg-size and alternation, and computes each leg's
Fibonacci ratio to the prior leg purely as a descriptive/evidence field —
not as a rule the count must satisfy."""
from __future__ import annotations
from dataclasses import dataclass
from .zigzag import Pivot

@dataclass
class WaveLeg:
    start: Pivot
    end: Pivot
    direction: str      # "up" | "down"
    kind: str           # "impulse" | "corrective"  (heuristic label)
    pct_move: float
    fib_ratio_to_prior: float | None

def label_legs(pivots: list[Pivot]) -> list[WaveLeg]:
    ...

def primary_wave_label(legs: list[WaveLeg]) -> str:
    """e.g. 'Likely impulse leg, up (heuristic)' for the most recent leg."""
    ...
```

Heuristic: a leg is `"impulse"` if its `abs(pct_move)` is in the top half of the trailing N legs and moves in the dominant trend direction (from `MarketRegimeEngine`/SMA150 slope, already computed); otherwise `"corrective"`. `fib_ratio_to_prior` = `abs(pct_move) / abs(prior_leg.pct_move)` — reported, not enforced.

**Verify:** `uv run pytest tests/narrative/test_waves.py -v` — feed `make_uptrend()` through zigzag→label_legs, assert the most recent leg is labeled `"impulse"`/`"up"`; feed a corrective pullback shape, assert `"corrective"`.

---

## Phase 4: Multi-timeframe structural consistency

**Goal:** Compute the wave/stage view independently for monthly, weekly, and daily bars, then check whether they agree; if not, name the dominant timeframe and reduce confidence — directly per the spec's "Multi-Timeframe Confluence" section.

### 4.1 — `screener/narrative/confluence.py`

```python
"""Cross-timeframe agreement check. 'Structural consistency' per the spec:
a Weekly impulse leg should generally contain a complete Daily structure in
the same direction; Monthly trend shouldn't contradict Daily unless a
regime transition is plausibly underway."""
from __future__ import annotations

def check_consistency(views: dict[str, "TimeframeView"]) -> dict:
    """Returns {consistent: bool, dominant_timeframe: str, notes: list[str],
    confluence_score: float 0-100}."""
    ...
```

Logic: compare `direction` of the current leg (Phase 3) and `stage` (via `classify_stage` run on each resampled df) across monthly/weekly/daily. All three same direction/stage bucket → high confluence score, `dominant_timeframe = "weekly"` (Weinstein's own preferred timeframe — documented rationale, not arbitrary). Disagreement → `consistent=False`, dominant timeframe = the *longer* of the two disagreeing timeframes (monthly beats weekly beats daily, per the spec's own hierarchy), a human-readable note explaining the disagreement, and `confluence_score` scaled down proportionally to the number of disagreeing timeframes.

**Verify:** `uv run pytest tests/narrative/test_confluence.py -v` — all-agree case scores high; deliberately constructed disagreement case scores lower and names the correct dominant timeframe.

---

## Phase 5: Historical wave/stage context

**Goal:** Don't analyze only the latest leg — expose the full leg history already produced by Phase 2/3 (prior completed impulses/corrections) plus prior Weinstein stage transitions, so the current read sits inside the larger history, per the spec's "Historical Wave Context" section.

### 5.1 — no new detection code; assemble what Phases 2-4 already computed

`label_legs()` (Phase 3) already returns every historical leg, not just the current one — `waves.py`'s output *is* the historical context. This phase is pure assembly:

```python
# screener/narrative/history.py
def summarize_history(legs: list["WaveLeg"]) -> dict:
    """{completed_cycles: int, longest_impulse_pct: float,
    longest_correction_pct: float, avg_fib_ratio: float | None,
    trend_quality_note: str}"""
    ...
```

`trend_quality_note`: a short deterministic sentence templated from the leg stats (e.g. "3 completed impulse legs since the last basing period, averaging 18% each — a persistent, higher-quality uptrend" vs. "choppy, alternating legs with no clear dominant direction over the lookback").

**Verify:** `uv run pytest tests/narrative/test_history.py -v` — feed a multi-cycle synthetic series, assert `completed_cycles` and `longest_impulse_pct` match hand-computed values.

---

## Phase 6: Evidence engine (reuses TQS primitives)

**Goal:** Bullish/bearish evidence lists with a derived Evidence Score — built on TQS's existing `evidence_score()`/`BlockResult`, not a new combinator.

### 6.1 — `screener/narrative/evidence.py`

```python
"""Evidence Score reuses tqs/quant/recalibrate.py::evidence_score() and the
BlockResult shape (tqs/domain.py) rather than a new weighted-sum engine."""
from __future__ import annotations
from ..tqs.domain import BlockResult
from ..tqs.quant.recalibrate import evidence_score

BULLISH_CHECKS = [
    ("stage_2", lambda ctx: ctx.stage == 2),
    ("rising_ma_slope", lambda ctx: ctx.snapshot.get("sma150_slope_pct", 0) > 0),
    ("volume_expansion", lambda ctx: ctx.snapshot.get("rel_volume", 1) > 1.2),
    ("obv_rising", lambda ctx: ctx.snapshot.get("obv_rising")),
    ("positive_relative_strength", lambda ctx: ctx.snapshot.get("rs_63d", 0) > 0),
    ("macd_bullish", lambda ctx: ctx.snapshot.get("macd_bullish")),
    ("timeframes_aligned", lambda ctx: ctx.confluence["consistent"]),
]
BEARISH_CHECKS = [
    ("stage_3_or_4", lambda ctx: ctx.stage in (3, 4)),
    ("falling_ma_slope", lambda ctx: ctx.snapshot.get("sma150_slope_pct", 0) < 0),
    ("weak_volume_on_advance", lambda ctx: ctx.leg.direction == "up" and ctx.snapshot.get("rel_volume", 1) < 0.8),
    ("negative_relative_strength", lambda ctx: ctx.snapshot.get("rs_63d", 0) < 0),
    ("timeframes_disagree", lambda ctx: not ctx.confluence["consistent"]),
]

def build_evidence(ctx) -> dict:
    """Returns {bullish: list[str], bearish: list[str], evidence_score: float}"""
    ...
```

Each check is a one-line named predicate over already-computed fields (snapshot, stage, leg, confluence) — no new indicators. `evidence_score()` from TQS turns the pass/fail ranks into the 0-100 score, exactly the function's existing contract.

**Verify:** `uv run pytest tests/narrative/test_evidence.py -v` — feed a clearly bullish synthetic (uptrend + volume expansion), assert `bullish` non-empty and outweighs `bearish`; feed a clearly bearish one, assert the reverse.

---

## Phase 7: Confidence (registers a new TQS dimension)

**Goal:** Wave/structural confidence via `tqs/confidence.py::register_dimension()` — not a new confidence system.

### 7.1 — `screener/narrative/confidence.py`

```python
from ..tqs.confidence import register_dimension

def _structural_confidence(ctx) -> float:
    """0-1: blends confluence_score (Phase 4) and leg-count sufficiency
    (more confirmed legs = more confidence in the current label)."""
    ...

register_dimension("narrative_structural", _structural_confidence)
```

**Verify:** `uv run python -c "from screener.narrative import confidence; from screener.tqs.confidence import build_confidence; print('registered ok')"`.

---

## Phase 8: Scenario engine

**Goal:** Multiple probability-weighted scenarios (not a single prediction), probabilities summing to ~100%, each with supporting evidence, invalidation, and expected path — directly per spec.

### 8.1 — `screener/narrative/scenarios.py`

```python
"""Always emits >=2 scenarios; probabilities sum to ~100. Derived
deterministically from stage + wave direction + confluence — no ML model,
no randomness (repo-wide: Math.random()/nondeterminism is avoided in
scoring paths, e.g. calibration.py's evidence-based EV)."""
from __future__ import annotations
from dataclasses import dataclass

@dataclass
class Scenario:
    name: str
    probability: float          # 0-100
    supporting_evidence: list[str]
    invalidation: str
    expected_path: str

def build_scenarios(ctx) -> list[Scenario]:
    """Primary scenario = continuation of the dominant-timeframe leg
    direction; Alternate = the confluence-implied risk case (e.g. Stage 3
    distribution if evidence is mixed); base rates come from evidence_score
    and confluence_score, not invented numbers — e.g.
    primary_prob = 50 + (evidence_score - 50) * 0.6, clamped [15, 85],
    remaining probability split among alternates."""
    ...
```

**Verify:** `uv run pytest tests/narrative/test_scenarios.py -v` — assert `len(scenarios) >= 2`, assert `abs(sum(s.probability for s in scenarios) - 100) < 1`, assert every scenario has non-empty `invalidation`.

---

## Phase 9: Decision support rating

**Goal:** One final actionable rating from the spec's fixed vocabulary, with a rationale — derived from evidence/confluence/structural-quality, not a new independent judgment call.

### 9.1 — `screener/narrative/rating.py`

```python
RATINGS = [
    "Very Strong Technical Structure", "Strong Technical Structure",
    "Constructive", "Neutral", "Weakening", "Distribution",
    "High Risk", "Avoid",
]

def build_rating(ctx) -> dict:
    """Deterministic thresholds on (evidence_score, confluence_score,
    stage) -> one of RATINGS, plus {why, top_contributing_evidence,
    confidence_reducers, what_would_improve, invalidation}."""
    ...
```

Thresholds table (evidence_score × stage): e.g. stage 2 + evidence_score ≥ 75 + confluence consistent → "Very Strong Technical Structure"; stage 3/4 + evidence_score ≤ 30 → "Avoid"; documented as a literature-heuristic table in `config.yaml`'s `narrative:` block, same spirit as `stage_analysis`'s thresholds (Plan 05 precedent — tunable, not backtested yet).

**Verify:** `uv run pytest tests/narrative/test_rating.py -v` — table-driven test over a matrix of (stage, evidence_score, consistent) → expected rating.

---

## Phase 10: Narrative composition (the actual prose)

**Goal:** Assemble every prior phase's structured output into the connected story the spec demands — template-driven, deterministic, testable (not a generative/LLM call).

### 10.1 — `screener/narrative/compose.py`

```python
"""Template composition, same philosophy as stage.py's STAGE_PLAYBOOK: canned,
deterministic sentence templates filled from structured fields. No network/LLM
call — must stay unit-testable and reproducible."""
from __future__ import annotations

def compose_narrative(result: "NarrativeResult") -> str:
    """Produces the connected story: phase + how it arrived + likely
    institutional behavior (from volume/OBV/relative-strength fields only —
    fii_dii_flows/institutional_ownership are NOT confirmed populated
    anywhere in this codebase, see Phase 0 fact-finding, so this narrative
    does not depend on them) + trend strengthening/weakening + who's in
    control + supporting/contradicting evidence + most likely next +
    invalidation. One paragraph per section, assembled from f-strings over
    already-computed fields — no new inference beyond what Phases 1-9
    already derived."""
    ...
```

**Verify:** `uv run pytest tests/narrative/test_compose.py -v` — assert every required section (phase, evidence, next, invalidation) appears as a non-empty string for both a bullish and bearish fixture; snapshot-style test on one fixed input to catch accidental wording regressions.

---

## Phase 11: The structured/machine-readable contract

**Goal:** One dataclass tying Phases 1-10 together — the "Future Integration" fields the spec explicitly asks for.

### 11.1 — `screener/narrative/__init__.py`

```python
from dataclasses import dataclass, field

@dataclass
class NarrativeResult:
    symbol: str
    stage: int | None
    primary_wave: str
    alternate_wave: str | None
    wave_confidence: float
    dominant_timeframe: str
    structural_consistency: bool
    confluence_score: float
    structural_quality: float
    narrative_score: float
    evidence_score: float
    risk_score: float
    bullish_evidence: list[str]
    bearish_evidence: list[str]
    scenarios: list[dict]
    rating: str
    rating_rationale: dict
    narrative_text: str
    invalidation_levels: dict
    confirmation_levels: dict

def analyze_narrative(symbol: str, histories: dict, snapshot: dict, cfg) -> NarrativeResult | None:
    """Top-level entry point: resample (Phase 1) -> zigzag (Phase 2) ->
    label legs (Phase 3) -> per-timeframe views -> consistency (Phase 4) ->
    history summary (Phase 5) -> evidence (Phase 6) -> confidence (Phase 7)
    -> scenarios (Phase 8) -> rating (Phase 9) -> compose (Phase 10).
    Returns None if cfg.narrative.enabled is False or history is shorter
    than cfg.narrative.min_daily_bars — same not-a-Strategy, return-None
    contract as classify_stage."""
    ...
```

`risk_score`/`structural_quality`/`narrative_score` are declared here as explicit composite fields for future scoring integration (per spec) even though this plan does not wire them into any strategy — e.g. `structural_quality = confluence_score` weighted by leg-count sufficiency, `narrative_score` = a simple mean of evidence_score/confluence_score/structural_quality, `risk_score` = 100 − narrative_score, all computed, not left as TODOs, since the spec requires them to already be machine-readable now.

**Verify:** `uv run python -c "from screener.narrative import analyze_narrative; print('ok')"`; a full end-to-end test feeding `make_uptrend()` + benchmark through `analyze_narrative` returns a `NarrativeResult` with every field populated and no exception.

---

## Phase 12: Pipeline/feature wiring

**Goal:** Same two-line registration pattern `stage` used — no new pass over the universe.

### 12.1 — `screener/core/features.py:46-69` — register the feature

```python
    "narrative": frozenset({"eod_prices"}),
```

### 12.2 — `screener/core/features.py` `compute_symbol()` — one gated call, same spot `stage` was added

```python
        from ..narrative import analyze_narrative
        features["narrative"] = (
            analyze_narrative(symbol, ctx.histories, snap, self.cfg)
            if "narrative" in self.available else None
        )
```

(`ctx.histories` — confirm the exact `FeatureContext` field name that gives access to a symbol's own full daily df at this point, since `analyze_narrative` needs the raw df to resample, not just the snapshot; if not already present on `FeatureContext`, pass `df` directly the same way `classify_stage(df, snap, self.cfg)` does at `features.py:181`.)

### 12.3 — `screener/pipeline.py:43-55` — new `ScanResult` field

```python
    narrative_index: dict[str, dict] = field(default_factory=dict)
```

### 12.4 — `screener/pipeline.py:242-260` — populate inside the existing loop, same spot as `stage_buckets`

```python
            narrative = features.get("narrative")
            if narrative:
                result.narrative_index[sym] = narrative.__dict__
```

**Verify:** `uv run pytest tests/ -k "features or pipeline" -q` — existing tests stay green (additive dict key only); new coverage in Phase 14.

---

## Phase 13: `screener narrative` CLI command

**Goal:** Mirrors `cmd_stage` exactly.

### 13.1 — `screener/cli.py` — new `cmd_narrative`, modeled on `cmd_stage` (`cli.py:156-192`)

Prints, per requested symbol: stage + dominant timeframe + rating, then the narrative prose, then bullish/bearish evidence bullets, then each scenario with probability/invalidation, then confirmation/invalidation levels.

### 13.2 — subparser registration, same shape as `cli.py:821-829`

```python
    ng = sub.add_parser("narrative", help="market narrative engine: multi-timeframe technical story per symbol")
    ng.add_argument("--symbols", nargs="*", help="restrict to these symbols")
    ng.add_argument("--regime", help="override the automatically detected market regime")
    ng.set_defaults(func=cmd_narrative)
```

**Verify:** `uv run python -m screener narrative --symbols TCS INFY` runs end-to-end, prints a narrative block per symbol, no traceback.

---

## Phase 14: Dashboard wiring

**Goal:** Same pattern as Stage Analysis's dashboard wiring (already shipped, commits `78122c1`/`b8815c5`) — reuse the exact plumbing.

### 14.1 — `screener/web/state.py` — mirror `set_stage_buckets` (`state.py:127-130`)

```python
def set_narrative(self, narrative_index: dict) -> None:
    with self._lock:
        self._data["narrative_index"] = narrative_index
        self._save()
```

Add `"narrative_index": {}` to `_load()`'s defaults (`state.py:40-52`).

### 14.2 — `screener/web/app.py` — mirror the `stage_buckets` field + insertion point

- `StateOut.narrative_index: dict = {}` next to `stage_buckets` (`app.py:85`).
- `state.set_narrative(result.narrative_index)` next to `app.py:203`, inside `run_scan_background`.

No new route — rides the existing generic `GET /api/state` (`app.py:226-231`).

### 14.3 — `screener/web/static/index.html` — mirror `renderStage`/`STAGE_LABELS` (`index.html:435-467`)

New `<div id="narrative"></div>` placed the same way Stage Analysis was placed (always-visible `<h2>`, per the recent `b8815c5` UX fix — not a collapsible `<details>`), a `renderNarrative(narrative_index)` function following the identical fetch-from-`s.narrative_index` → build HTML string → single `innerHTML` assignment pattern, called from `load()` next to `renderStage(...)`.

**Verify:** same live-verification loop used for Stage Analysis — start the dashboard, trigger `/api/scan`, poll `/api/state`, confirm `narrative_index` is populated and the HTML section renders without a JS console error.

---

## Phase 15: Tests

**Goal:** Prove each new module deterministically does what it claims, and that the full pipeline wires through without regressing existing behavior.

### 15.1 — `tests/conftest.py` — new fixtures (only where existing ones don't already produce the right shape)

Existing `make_uptrend`/`make_downtrend`/`make_basing`/`make_topping` already cover single-leg Stage 2/4/1/3 shapes and are reused directly for most narrative tests. One genuinely new fixture is needed:

```python
def make_multi_leg_cycle(days: int = 800, seed: int = 55) -> pd.DataFrame:
    """Alternating impulse/corrective legs (up 15%, down 6%, up 20%, down 8%,
    up 12%) for testing zigzag/wave-leg/history-summary logic against a
    known leg count and known leg sizes."""
    ...
```

### 15.2 — one test file per new module, under `tests/narrative/`

`test_resample.py`, `test_zigzag.py`, `test_waves.py`, `test_confluence.py`, `test_history.py`, `test_evidence.py`, `test_scenarios.py`, `test_rating.py`, `test_compose.py`, `test_narrative_end_to_end.py` (the full `analyze_narrative()` call), plus a pipeline-level test asserting every scanned symbol appears in `result.narrative_index` (or is absent if history too short) with no exception — same shape as Plan 05's Phase 6.3 stage-bucketing test.

**Verify:** `uv run pytest tests/narrative/ -v` — all pass; `uv run pytest -q` — full suite green, same pass count as today plus the new narrative tests.

---

## Phase 16 (Final): Verification

1. `uv run pytest -q` — full suite green, no existing test's expected value changes (nothing in `momentum.py`/`value.py`/`stage.py`/existing `ScanResult` fields touched).
2. `uv run python -m screener narrative` — live run against the real universe; confirm narrative prose, evidence lists, scenarios (summing to ~100%), and a rating print for a handful of real symbols without a traceback.
3. `grep -rn "narrative" screener/strategies/momentum.py screener/strategies/value.py screener/scoring/scorer.py` → **no output** (confirms this stayed independent of scoring, per the spec's explicit instruction).
4. Anti-pattern check: `grep -n "def run_narrative_scan\|def load_narrative_universe" screener/` → no output (confirms no duplicate universe-loading pass was introduced).
5. `grep -n "yf.download.*interval" screener/data/` → confirms weekly/monthly bars came from local resampling (Phase 1), not a new live-fetch interval, per the confirmed scope decision.
6. Live dashboard check: scan → `/api/state` → confirm `narrative_index` populated → confirm the "Market narrative" section renders, same live-verification loop already proven for Stage Analysis.
</content>
