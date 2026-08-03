# Plan 05: Stage Analysis Picks (Stan Weinstein)

**Status:** Draft — ready for Phase 1 execution
**Precondition:** none blocking (additive only; touches `screener/indicators/engine.py`, `screener/core/features.py`, `screener/pipeline.py`, `screener/cli.py`, `config.yaml`, adds `screener/stage.py`; does not change `momentum`/`value` scoring or existing test baselines)
**Goal:** Classify every scanned stock into one of Stan Weinstein's four chart stages (1 Basing, 2 Advancing, 3 Topping, 4 Declining) using data the screener already computes, and surface **separate picks per stage** with stage-specific entry/exit rules and a holding timeline — as a new report, not a change to the existing momentum/value strategies.
**Source:** Direct read of `screener/strategies/base.py`, `screener/strategies/momentum.py`, `screener/strategies/value.py`, `screener/filters/trend.py`, `screener/indicators/engine.py`, `screener/core/features.py`, `screener/regime.py`, `screener/pipeline.py`, `screener/cli.py:1-160,762-892`, `config.yaml` (`strategies`, `trend`, `momentum` blocks), `tests/conftest.py:42-150`, and `REVIEW.md:31-37` ("Stan Weinstein — stage analysis" lens, written by a prior session, which already names the exact gap: *"Label every scanned stock with its stage (1–4) in the report."*).

---

## Phase 0: Diagnosis + confirmed scope

### What "we already have the data" actually means

Weinstein's stage analysis needs four ingredients — all already computed per symbol, nowhere combined:

| Weinstein ingredient | Already computed at |
|---|---|
| Price vs. a long moving average (he uses 30-week) | `snapshot["ema50"]`/`ema200"]` (`indicators/engine.py:208-210`) — no 150-session SMA yet, see Phase 1 |
| MA slope (rising/flat/falling) | not computed anywhere yet — see Phase 1 |
| Higher-highs/higher-lows structure | `filters/trend.py:43-63` `higher_highs_lows()` — reused as-is |
| Distance from 52-week high/low | `snapshot["dist_to_52w_high_pct"]`, `snapshot["high_52w"]`, `snapshot["low_52w"]` (`indicators/engine.py:228-229,250`) — reused as-is |
| Volume behavior | `snapshot["rel_volume"]`, `snapshot["obv_rising"]` (`indicators/engine.py:220-225`) — reused as-is |

So the only genuinely new computation is one SMA + its slope. Everything else is a re-read of fields the pipeline already produces for the momentum/value strategies. `REVIEW.md` independently confirms this: *"The momentum gate **is** Stage 2 detection... no explicit Stage 3 detection... would change: label every scanned stock with its stage."*

### Assumptions locked in (confirm before Phase 1 if any is wrong)

1. **"30-week MA" → 150-session SMA on the existing daily bars.** No weekly-resampling infra exists in this codebase (`grep resample` returns nothing) and building one is out of scope for a labeling feature — 150 trading days ≈ 30 weeks × 5 sessions is the standard daily-bar proxy used by most stage-analysis writeups. Marked as a `# ponytail:` approximation in code.
2. **Stage classification is a new standalone module (`screener/stage.py`), not a `Strategy` subclass.** The `Strategy` contract (`strategies/base.py`) is a single go/no-go veto-then-score pipeline; stage analysis instead partitions *every* scanned symbol into one of 4 mutually-exclusive buckets. `regime.py` (market-level classifier, not a strategy) is the closest existing precedent and this follows the same shape at the per-symbol level.
3. **This is additive-only.** Momentum/value strategies, their vetoes, and their tests are untouched. `REVIEW.md`'s further suggestion — *"refuse Stage 3 stocks in momentum mode outright"* — is listed as an optional Phase 5 below, not built by default, since it would change existing momentum pick counts and the user asked for **separate** picks, not a change to current ones.
4. **Thresholds are literature-standard heuristics, not backtested/calibrated.** Exact epsilons (what counts as "flat" slope, "near" the 52-week high) are judgment calls — called out explicitly in Phase 1 and left in `config.yaml` so they can be tuned/calibrated later the same way `trend.*`/`momentum.*` already are.

### Allowed APIs / reuse — nothing new to install

- `sma()`, already in `indicators/engine.py:22-23` — reused for the 150-session MA, no new dependency.
- `higher_highs_lows()`, `filters/trend.py:43-63` — reused as-is for structure confirmation.
- `Config.get(key, default)` (`config.py:35-37`) — new `stage_analysis:` YAML block needs **zero** `Config` class changes (confirmed: arbitrary nested YAML keys are picked up automatically).
- `tests/conftest.py` fixtures `make_uptrend`, `make_downtrend`, `make_value_setup` (`conftest.py:68-108`) — reused for Stage 2 / Stage 4 / (partial) Stage 1 tests; only two genuinely new fixtures needed (basing, topping — Phase 6).

**Anti-patterns to avoid:** no weekly-bar resampling pipeline (not built anywhere, out of scope); no new `Strategy` subclass (wrong contract — a strategy returns one candidate-or-None, stage analysis buckets everyone); no duplicate universe-loading loop in a new pipeline function — stage is computed inside the histories/features loop `pipeline.py` already runs (`pipeline.py:240-249`), not a second pass over the universe; no changes to `momentum.py`/`value.py` vetoes or scoring in this plan.

---

## Phase 1: Stage classifier core

**Goal:** A pure function that takes a symbol's existing snapshot + price history and returns a stage label, the evidence for it, and the stage's playbook (entry/exit/timeline).

### 1.1 — `screener/indicators/engine.py` — add the one new input: 150-session MA + its slope

In `compute_snapshot()` (`engine.py:193-251`), after the existing `ema200` line, add:

```python
snap["sma150"] = float(sma(close, 150).iloc[-1]) if len(close) >= 150 else float("nan")
sma150_series = sma(close, 150)
lookback = cfg.stage_analysis.slope_lookback_days if cfg.get("stage_analysis") else 25
if len(sma150_series.dropna()) > lookback:
    prior = float(sma150_series.iloc[-lookback - 1])
    snap["sma150_slope_pct"] = (
        (snap["sma150"] - prior) / prior * 100 if prior else 0.0
    )
else:
    snap["sma150_slope_pct"] = float("nan")
```

Reuses `sma()` already imported in this file — no new import.

**Verify:** `uv run python -c "from screener.indicators.engine import compute_snapshot; print('ok')"` (import sanity); full check happens via Phase 6 tests.

### 1.2 — `config.yaml` — new `stage_analysis` block

Add near the `trend:` block (`config.yaml:144-149`):

```yaml
stage_analysis:
  enabled: true
  ma_period: 150                # ~30 weeks of daily bars
  slope_lookback_days: 25       # ~5 weeks, for rising/falling/flat classification
  slope_flat_eps_pct: 0.5       # |slope| below this over the lookback = "flat"
  near_high_pct: 10             # within this % of the 52w high counts as "near high"
  near_low_pct: 12              # within this % of the 52w low counts as "near low"
```

**Verify:** `uv run python -c "from screener.config import load_config; c=load_config(); print(c.stage_analysis.ma_period)"` → prints `150`.

### 1.3 — new file `screener/stage.py`

```python
"""Stage analysis (Stan Weinstein) — classifies every scanned symbol into
one of 4 chart stages using indicators the screener already computes.

Not a Strategy: this partitions the whole scanned universe into 4 buckets
rather than returning a single candidate-or-None. See plans/05 Phase 0 for
why. Thresholds are literature-standard heuristics, not backtest-calibrated
(unlike momentum's `calibration.py`) — see STAGE_ANALYSIS assumption #4.
"""
from __future__ import annotations

from .filters.trend import higher_highs_lows

STAGE_LABELS = {
    1: "Stage 1 — Basing",
    2: "Stage 2 — Advancing",
    3: "Stage 3 — Topping",
    4: "Stage 4 — Declining",
}

STAGE_PLAYBOOK = {
    1: {
        "entry": "No position yet — add to watchlist, wait for a Stage 2 "
                 "breakout above the flattening 150-day line on rising volume.",
        "exit": "n/a (no position recommended in Stage 1).",
        "timeline": "Basing typically runs weeks to several months; "
                     "re-scan weekly for the breakout trigger.",
    },
    2: {
        "entry": "Buy on breakout above base resistance with volume "
                 "expansion (see momentum trade plan below if this symbol "
                 "also cleared the momentum strategy's gates).",
        "exit": "Trail the stop below the rising 150-day line or the last "
                "swing low; exit in full once Stage 3 signs appear.",
        "timeline": "Advances typically run months to multiple years; "
                     "re-check weekly, don't exit on the first pullback "
                     "to the rising average.",
    },
    3: {
        "entry": "No new buys.",
        "exit": "Existing holders: tighten the stop to breakeven / last "
                "swing low and scale out into strength.",
        "timeline": "Topping/distribution phases often run 1-3 months "
                     "before resolving into Stage 4.",
    },
    4: {
        "entry": "Avoid — this is a long-only screener, no short entries.",
        "exit": "If still holding, exit into any bounce toward the "
                "falling 150-day line.",
        "timeline": "Declines often run as long as the preceding advance; "
                     "wait for Stage 1 basing to re-form before re-engaging.",
    },
}


def classify_stage(df, snapshot: dict, cfg) -> dict | None:
    """Returns {stage, label, reasons, playbook} or None if history is too
    short to compute a reliable 150-session MA + slope."""
    sc = cfg.stage_analysis if cfg.get("stage_analysis") else None
    if sc is None or not bool(sc.enabled):
        return None

    sma150 = snapshot.get("sma150")
    slope = snapshot.get("sma150_slope_pct")
    if sma150 is None or sma150 != sma150 or slope is None or slope != slope:
        return None

    close = snapshot["close"]
    flat_eps = float(sc.slope_flat_eps_pct)
    above_ma = close > sma150
    rising = slope > flat_eps
    falling = slope < -flat_eps

    hh, hl = higher_highs_lows(df["close"], int(cfg.trend.swing_lookback))
    structure_up = hh or hl

    reasons = [f"price {'above' if above_ma else 'below'} 150-session MA",
               f"MA slope {slope:+.2f}% over {int(sc.slope_lookback_days)} sessions"]
    if structure_up:
        reasons.append("higher highs" if hh else "higher lows")

    # ponytail: 4-leaf decision tree, literature priors not fitted thresholds;
    # recalibrate against realized outcomes (like calibration.py does for
    # momentum) if false-classification rate turns out to matter.
    if not above_ma:
        stage = 4 if (falling and not structure_up) else 1
    else:
        stage = 2 if (rising and structure_up) else 3

    dist_high = snapshot.get("dist_to_52w_high_pct")
    if dist_high is not None and dist_high <= float(sc.near_high_pct):
        reasons.append(f"within {sc.near_high_pct}% of the 52-week high")

    return {
        "stage": stage,
        "label": STAGE_LABELS[stage],
        "reasons": reasons,
        "playbook": STAGE_PLAYBOOK[stage],
        "sma150": round(sma150, 2),
        "sma150_slope_pct": round(slope, 2),
    }
```

**Verify:** none yet at this phase (unit tests land in Phase 6); confirm it imports: `uv run python -c "from screener.stage import classify_stage; print('ok')"`.

---

## Phase 2: Wire into the standardized feature layer

**Goal:** `stage` becomes a standard `FeatureSet` entry, computed once per symbol, the same way `ema_alignment`/`momentum_indicators` already are — so it's available to the pipeline (Phase 3) and to any strategy later (Phase 5, optional) with no plumbing changes.

### 2.1 — `screener/core/features.py:45-67` — register the feature

Add to `FEATURE_REQUIREMENTS`:

```python
    "stage": frozenset({"eod_prices"}),
```

(Same capability as `snapshot`/`ema_alignment` — no new provider dependency.)

### 2.2 — `screener/core/features.py:134-214` — compute it in `compute_symbol()`

After the `"sector_strength"` line in the `features` dict (`features.py:176`), add:

```python
        from ..stage import classify_stage
        features["stage"] = classify_stage(df, snap, self.cfg) if "stage" in self.available else None
```

**Verify:** `uv run pytest tests/ -k features -q` (existing feature tests keep passing — this only adds a new key, doesn't change any existing one).

---

## Phase 3: Bucket picks by stage in the scan pipeline

**Goal:** `screener stage` gets its picks from the exact same histories/features loop `run_scan` already runs — no second universe-loading pass.

### 3.1 — `screener/pipeline.py:43-55` — add a field to `ScanResult`

```python
    stage_buckets: dict[int, list[dict]] = field(default_factory=dict)
```

### 3.2 — `screener/pipeline.py:240-249` — bucket while features are already being computed

Inside the existing non-orchestrated loop (this is the only path in production — `orchestration_enabled` is an experimental flag, off by default per `config.yaml:strategies`), right after `features_by_symbol[sym] = features`:

```python
            stage = features.get("stage")
            if stage:
                result.stage_buckets.setdefault(stage["stage"], []).append({
                    "symbol": sym, "name": name, "industry": industry,
                    **stage,
                })
```

### 3.3 — `screener/pipeline.py:284-291` — attach the real momentum trade plan to Stage 2 picks that also cleared momentum's gates

After `combined` is built, before `result.candidates = combined`:

```python
        momentum_by_symbol = {c["symbol"]: c for c in candidates_by_mode.get("momentum", [])}
        for entry in result.stage_buckets.get(2, []):
            m = momentum_by_symbol.get(entry["symbol"])
            if m:
                entry["momentum_trade_plan"] = m["trade_plan"]
```

No new scoring — this is a dict lookup against candidates the pipeline already computed this run.

**Verify:** `uv run pytest tests/test_pipeline.py -q` (or the equivalent existing pipeline test file — confirm exact name via `uv run pytest --collect-only -q | grep -i pipeline`) stays green; new coverage added in Phase 6.

---

## Phase 4: `screener stage` CLI command

**Goal:** A new subcommand that prints picks grouped by stage with the playbook (entry/exit/timeline) for each group — modeled on `cmd_scan`/`_print_pick` (`cli.py:33-153`), reusing the same provider/config plumbing.

### 4.1 — `screener/cli.py` — new `cmd_stage`

Add after `cmd_scan` (`cli.py:154`):

```python
def cmd_stage(args) -> int:
    cfg = load_config(args.config)
    provider = _provider(cfg, refresh=args.refresh)
    result = run_scan(provider, cfg, symbols=args.symbols, regime_override=args.regime)

    from .stage import STAGE_LABELS

    for stage_num in (2, 1, 3, 4):  # advancing first (actionable), then watchlist, then caution
        picks = sorted(
            result.stage_buckets.get(stage_num, []),
            key=lambda e: e["sma150_slope_pct"], reverse=True,
        )
        print(f"\n{'=' * 70}\n{STAGE_LABELS[stage_num]}  ({len(picks)} symbols)\n{'=' * 70}")
        pb = picks[0]["playbook"] if picks else None
        if pb:
            print(f"Entry    : {pb['entry']}")
            print(f"Exit     : {pb['exit']}")
            print(f"Timeline : {pb['timeline']}")
        for p in picks[: int(args.top)]:
            print(f"\n  {p['symbol']:<12} {p['name']:<30} [{p['industry']}]")
            print(f"    150d MA Rs {p['sma150']}  slope {p['sma150_slope_pct']:+.2f}%")
            print("    " + "; ".join(p["reasons"]))
            if p.get("momentum_trade_plan"):
                plan = p["momentum_trade_plan"]
                print(f"    Momentum trade plan: buy {plan['buy_zone']}, "
                      f"stop {plan['stop_loss']}, targets {plan['target_1']}/{plan['target_2']}")
    return 0
```

### 4.2 — `screener/cli.py:775-780` (subparser section) — register it

```python
    sg = sub.add_parser("stage", help="stage analysis (Weinstein): picks grouped by chart stage 1-4")
    sg.add_argument("--symbols", nargs="*", help="restrict to these symbols")
    sg.add_argument("--regime", help="override the automatically detected market regime")
    sg.add_argument("--top", type=int, default=10, help="max symbols printed per stage")
    sg.set_defaults(func=cmd_stage)
```

**Verify:** `uv run python -m screener stage --symbols TCS INFY WIPRO` runs end-to-end and prints 4 stage sections without a traceback.

---

## Phase 5 (optional — do not build without explicit go-ahead): gate momentum on stage

`REVIEW.md`'s Weinstein lens suggests refusing Stage 3 candidates in momentum mode outright. This plan deliberately leaves `momentum.py` untouched — it would shrink today's momentum pick count and change calibrated behavior (`config.yaml` marks momentum "calibrated (see `calibrate`)"). If wanted later: add one veto line in `strategies/momentum.py` after the trend gate (`momentum.py:54-63`) checking `features.get("stage", {}).get("stage") == 3` → reject with reason `"Stage 3 (topping) — momentum strategy declines new entries here"`, then re-run `calibrate` since it changes which trades are counted.

---

## Phase 6: Tests

**Goal:** Prove the classifier is deterministic and correctly separates the four stages; prove pipeline bucketing partitions symbols without overlap.

### 6.1 — `tests/conftest.py` — two new fixtures (same style as existing `make_uptrend`/`make_downtrend`, `conftest.py:68-108`)

```python
def make_basing(days: int = 400, seed: int = 31) -> pd.DataFrame:
    """Prior decline, now flat/choppy near the lows — Stage 1."""
    rng = np.random.default_rng(seed)
    decline = rng.normal(-0.0025, 0.012, days - 120)
    base = rng.normal(0.0001, 0.006, 120)  # flat drift, low vol
    rets = np.concatenate([decline, base])
    close = 500 * np.exp(np.cumsum(rets))
    idx = pd.bdate_range(end="2026-07-31", periods=days)
    spread = np.abs(rng.normal(0.005, 0.002, days))
    return pd.DataFrame({
        "open": np.concatenate([[500], close[:-1]]),
        "high": close * (1 + spread), "low": close * (1 - spread),
        "close": close, "volume": 1_000_000 * np.exp(rng.normal(0, 0.3, days)),
    }, index=idx)


def make_topping(days: int = 400, seed: int = 33) -> pd.DataFrame:
    """Prior uptrend, now flat/choppy near the highs — Stage 3."""
    rng = np.random.default_rng(seed)
    up = rng.normal(0.0016, 0.010, days - 100)
    top = rng.normal(0.0000, 0.007, 100)  # stalling at highs
    rets = np.concatenate([up, top])
    close = 500 * np.exp(np.cumsum(rets))
    idx = pd.bdate_range(end="2026-07-31", periods=days)
    spread = np.abs(rng.normal(0.005, 0.002, days))
    return pd.DataFrame({
        "open": np.concatenate([[500], close[:-1]]),
        "high": close * (1 + spread), "low": close * (1 - spread),
        "close": close, "volume": 1_000_000 * np.exp(rng.normal(0, 0.3, days)),
    }, index=idx)
```

### 6.2 — new `tests/test_stage.py`

```python
from screener.config import load_config
from screener.indicators.engine import compute_snapshot
from screener.stage import classify_stage
from .conftest import make_uptrend, make_downtrend, make_basing, make_topping, make_bull_benchmark


def _classify(df, cfg):
    snap = compute_snapshot(df, make_bull_benchmark(len(df)), cfg)
    return classify_stage(df, snap, cfg)


def test_uptrend_is_stage_2():
    cfg = load_config()
    assert _classify(make_uptrend(), cfg)["stage"] == 2


def test_downtrend_is_stage_4():
    cfg = load_config()
    assert _classify(make_downtrend(), cfg)["stage"] == 4


def test_basing_is_stage_1():
    cfg = load_config()
    assert _classify(make_basing(), cfg)["stage"] == 1


def test_topping_is_stage_3():
    cfg = load_config()
    assert _classify(make_topping(), cfg)["stage"] == 3


def test_short_history_returns_none():
    cfg = load_config()
    assert _classify(make_uptrend(days=100), cfg) is None
```

**Verify:** `uv run pytest tests/test_stage.py -v` — all 5 pass.

### 6.3 — pipeline-level bucketing test (add to whichever existing pipeline test module covers `run_scan`, found via `uv run pytest --collect-only -q | grep -i pipeline`)

Assert: every symbol appears in **exactly one** `result.stage_buckets[...]` list (or none, if history too short) — no double-counting across stages.

---

## Phase 7 (Final): Verification

1. `uv run pytest -q` — full suite green, same pass count as today plus the new stage tests (no existing test's expected value changes, since nothing in `momentum.py`/`value.py`/existing `ScanResult` fields was touched).
2. `uv run python -m screener stage` — live run against the real universe, confirm all 4 stage sections print, Stage 2 entries show a momentum trade plan when one exists.
3. `grep -n "classify_stage\|stage_buckets" screener/strategies/momentum.py screener/strategies/value.py` → **no output** (confirms Phase 5 was correctly skipped/not auto-applied).
4. Anti-pattern check: `grep -n "def run_stage_scan\|def load_stage_universe" screener/` → no output (confirms no duplicate universe-loading pass was introduced).
