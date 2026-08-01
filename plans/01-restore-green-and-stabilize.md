# Plan 01: Restore Green and Stabilize

**Status:** Ready to execute  
**Precondition:** 13 tests failing (167 passing)  
**Goal:** All tests green; new engines parked safely; no behavioral regressions  
**Source:** CHANGES_REVIEW.md — implements the recommended sequencing from §4

---

## Phase 0: Fact Gathering (DONE — this session)

**Findings:**

### Root causes mapped to failing tests

| Test(s) | Count | Root cause | File(s) |
|---------|-------|-----------|---------|
| test_platform × 4, test_consolidation × 1 | 5 | `platform.py:124` appends rejection dicts (no `score` key) then sorts by `c["score"]["total"]` at line 132 | `screener/platform.py` |
| test_regime_value × 2 | 2 | `pipeline.py:113` hardcodes `"mode": "orchestrated"` instead of `"momentum"`/`"value"` | `screener/pipeline.py` |
| test_golden_ranking × 4, test_quick_wins × 1 | 5 | `MarketRegimeIntelligence` classifies the bull fixture as `"Rotation"` (breadth=None, ret21≤5% path), which activates the value strategy → TCS (value fixture) enters momentum scan results; also `regime["label"]` is now `"Rotation"` not `"bull"` | `screener/core/market_regime_intelligence.py`, `screener/pipeline.py` |
| test_regime_value × 2 (also) | — | Same Rotation→mode mismatch as above | — |
| test_daytrade::test_sizing_math | 1 | `assert 25 == 250` — likely pre-existing; investigate separately before touching | TBD |

**Allowed APIs / patterns:**
- `assess_regime(benchmark, breadth, sector_rs, cfg)` exists in `screener/regime.py` — the tested 7-class function still imported at pipeline.py:23
- `MarketRegime` dataclass in `screener/core/market_regime_intelligence.py` — can wrap old dict into it
- `build_strategies(cfg)` in `screener/strategies/base.py` — returns only real strategies: `momentum`, `value`, `breakout`, `swing`, `trend_following`, `mean_reversion`, `intraday`
- Real strategies registered: `momentum`, `value` (others exist as files but may not be in build_strategies)

**Anti-patterns to avoid:**
- Do NOT touch golden fixture data (`GOLDEN_SCORES`, `GOLDEN_COMPONENTS` in test_golden_ranking.py) — let code fix make them pass
- Do NOT delete any of the new engine files (fusion, learning, decision, orchestrator, market_regime_intelligence) — they will be evidence-gated in Phase 2
- Do NOT change test files except test_daytrade investigation

---

## Phase 1: Fix the 12 deterministic failures

**Goal:** 12 tests green with minimal diffs to 2 files.  
**Verify:** `python -m pytest tests/test_platform.py tests/test_consolidation.py tests/test_regime_value.py tests/test_golden_ranking.py tests/test_quick_wins.py -v`

### Fix 1.1 — `screener/platform.py:124` (1-line fix)

**Problem:** `if cand:` accepts rejection dicts (truthy non-None); line 132 crashes on `c["score"]["total"]`.

**Fix:** Change the acceptance gate to require `"status" == "candidate"`:
```python
# BEFORE (line 124):
if cand:

# AFTER:
if cand and cand.get("status") == "candidate":
```

This is the entire fix for the 5 KeyError failures. One line.

**Verify:** `python -m pytest tests/test_platform.py tests/test_consolidation.py -v` — all 5 should pass.

---

### Fix 1.2 — `screener/pipeline.py` regime detection (restore `assess_regime`)

**Problem:** Lines 96–120 call `MarketRegimeIntelligence.assess()` which classifies the bull fixture as "Rotation" (because breadth is None and short-term return is borderline). This breaks golden tests, regime/mode tests, and the partial-scan guard.

**Fix:** Replace `MarketRegimeIntelligence` call with the existing `assess_regime` from `.regime` (already imported at line 23). Wrap the old dict result into `MarketRegime` so the orchestrator (downstream) can still consume it.

**Exact changes in `screener/pipeline.py`:**

```python
# REMOVE lines 101-119 (MarketRegimeIntelligence block):
#   regime_engine = MarketRegimeIntelligence(cfg)
#   market_regime = regime_engine.assess(benchmark, breadth, result.sector_rs)
#   if regime_override: ...
#   result.regime = { "label": ..., "mode": "orchestrated", "vol_regime": "Normal", ... }

# REPLACE WITH the old assess_regime call + MarketRegime wrapper:

old_regime = assess_regime(benchmark, breadth, result.sector_rs, cfg)

if regime_override:
    old_regime = dict(old_regime)
    old_regime["label"] = regime_override.lower()
    old_regime["mode"] = "momentum" if regime_override.lower() in ("bull", "caution") else "value"

result.regime = old_regime

# Build MarketRegime dataclass for the orchestrator (which still expects it)
from .core.market_regime_intelligence import MarketRegime
market_regime = MarketRegime(
    regime=old_regime.get("trend_regime", old_regime.get("label", "Sideways")),
    confidence=float(old_regime.get("confidence", 0.7)),
    transition_probability=0.3,
    expected_persistence=20,
    notes=old_regime.get("notes", []),
)
```

**Key effect:** `result.regime["mode"]` is now `"momentum"` or `"value"` (from `assess_regime`). `result.regime["label"]` is now `"bull"` (not `"Rotation"`). `vol_regime` is properly computed by `assess_regime`. TCS won't enter momentum scan because orchestrator will get "bull" regime which maps to momentum/growth only — and since "growth" doesn't exist, only "momentum" runs. 

**Anti-pattern guard:** Do NOT call `MarketRegimeIntelligence` here. It stays importable but is not used in the pipeline until Phase 2 evidence-gates it.

**Verify:**
```
python -m pytest tests/test_regime_value.py tests/test_quick_wins.py tests/test_golden_ranking.py -v
```

---

### Fix 1.3 — `screener/pipeline.py` caution haircut vocabulary

**Problem:** Line 183 checks `result.regime.get("label") in ["Correction", "Choppy", "High Volatility", "Distribution"]` — the 12-class MarketRegimeIntelligence vocabulary. After Fix 1.2, `assess_regime` returns 7-class labels. Verify what `assess_regime` returns for caution and adjust the check.

**Action:** Read `screener/regime.py` and `screener/core/regime_engine.py` to confirm what label strings `assess_regime` uses for caution-equivalent regimes. Then update line 183 to match.

Likely fix (based on 7-class engine):
```python
# BEFORE:
if result.regime.get("label") in ["Correction", "Choppy", "High Volatility", "Distribution"]:

# AFTER (verify labels first):
if result.regime.get("label") in ("caution",):  # or whatever the 7-class uses
```

**Verify:** `python -m pytest -v -k "not test_daytrade"` — all 12 should now pass.

---

### Fix 1.4 — `screener/core/fusion.py:58` — deep copy (prevent score mutation)

**Problem:** `base = data["base_candidate"].copy()` is shallow. `base["score"]["total"] *= boost` mutates the original candidate's score dict (shared reference). This corrupts scores silently when the fusion engine runs.

**Fix:**
```python
import copy
# line 58:
base = copy.deepcopy(data["base_candidate"])
```

Not strictly required for test green (fusion still runs in the new pipeline path), but prevents silent data corruption that would affect any production runs using the new path.

**Verify:** No test regression; scores stable.

---

## Phase 2: Investigate `test_daytrade::test_sizing_math`

**Goal:** Understand if this is a pre-existing bug, a side effect of the new changes, or a changed constant.

**Action:**
1. Read `tests/test_daytrade.py` — find `test_sizing_math`, note what it asserts (`assert 25 == 250` direction).
2. Grep for the sizing function: `grep -r "sizing_math\|size_position\|25\|250" screener/core/risk.py screener/` to find where the value comes from.
3. Check git log for any changes to the sizing function. If it was changed as part of the batch, revert to the pre-change value. If pre-existing, document it and file separately.

**Verify:** `python -m pytest tests/test_daytrade.py -v`

---

## Phase 3: Evidence-gate new engines (flag defaulting off)

**Goal:** New engines stay in the codebase but cannot affect production behavior until explicitly enabled.  
**Precondition:** Phase 1 green (all 12 non-daytrade tests passing).

### 3.1 Add `experimental.strategy_orchestration` config key

In `screener/config.py` (or wherever config schema lives), add:
```yaml
experimental:
  strategy_orchestration: false   # gates: orchestrator, fusion, decision engine
```

### 3.2 Wrap new engines in the flag in `pipeline.py`

After `result.regime = old_regime` and ranking, add:

```python
if cfg.get("experimental", {}).get("strategy_orchestration", False):
    # new orchestrator / fusion / decision path (phases 3-4 of roadmap)
    learning_engine = AdaptiveLearningEngine(cfg)
    all_strategies = build_strategies(cfg)
    orchestrator = StrategyOrchestrator(cfg, all_strategies, learning_engine)
    active_strategies = orchestrator.select_strategies(market_regime)
    # ... new path ...
else:
    # original path — already runs above
    pass
```

The current pipeline already runs the new engines unconditionally (lines 136-226). Move lines 136-226 inside the `if cfg.experimental.strategy_orchestration:` branch. The existing pre-orchestrator code path (Pass 3 old-style analysis) must be restored in the `else` branch.

**Verify:** `python -m pytest -v` — all tests green with flag off (default). Manually test with flag `true` to confirm new path still executes without crashing.

---

## Phase 4: Fix new engines before re-enabling (separate context)

These fixes are NOT needed for green but must be done before the flag is turned on in any real environment. Each is a separate PR / chat context.

### 4.1 Fix `orchestrator.py` — phantom strategies

**Problem:** `select_strategies` maps to `growth`, `breakout`, `trend_following`, `mean_reversion`, `intraday`, `defensive`, `quality`, `deep_value`. Most don't exist in `build_strategies`. In "Sideways" and "High Volatility" regimes, zero real strategies are selected → empty scan.

**Fix:** Reduce mapping to only real strategies. Until others are implemented, default to `momentum` + `value`:
```python
mapping = {
    "Strong Bull":      {"momentum": 0.7, "breakout": 0.5},
    "Bull":             {"momentum": 0.7, "breakout": 0.4},
    "Early Bull":       {"momentum": 0.5, "value": 0.3},
    "Sideways":         {"value": 0.6, "momentum": 0.3},
    "Choppy":           {"value": 0.5, "momentum": 0.3},
    "Rotation":         {"value": 0.5, "momentum": 0.5},
    "High Volatility":  {"value": 0.6},
    "Distribution":     {"value": 0.6},
    "Correction":       {"value": 0.7},
    "Bear":             {"value": 0.9},
    "Capitulation":     {"value": 0.9},
    "Recovery":         {"momentum": 0.5, "value": 0.4},
}
```

Only add a strategy to the mapping when its class exists in `build_strategies` return value.

### 4.2 Fix `fusion.py` — remove agreement boost

**Problem:** `boost = 1.0 + (0.1 * (num_strategies - 1))` — invented constant, double-counts correlated signals, inflates scores post-grading (grade/score now disagree).

**Fix:** Remove the boost entirely. Multi-strategy agreement is informational metadata (keep `fused_strategies` list on the candidate) but must not mutate `score["total"]`.

```python
# Remove lines 70-73:
#   num_strategies = len(data["strategies"])
#   if num_strategies > 1:
#       boost = 1.0 + (0.1 * (num_strategies - 1))
#       base["score"]["total"] *= boost

# Just keep metadata:
base["fused_strategies"] = data["strategies"]
```

### 4.3 Fix `decision_engine.py` — restore mode passthrough

**Problem:** Picks classified by `candidate.get("mode", "momentum")` which defaults to "momentum" for any candidate without explicit mode. Candidates from the new orchestrator path have `mode="orchestrated"` — they all fall into the momentum bucket.

**Fix:** Read mode from the candidate's own `mode` key (set by each strategy's `evaluate()`). If "orchestrated" appears, it means the orchestrator overwrote it — don't set it.

Remove any code that sets `"mode": "orchestrated"`. Each strategy's candidate already has the right `mode` ("momentum" from `MomentumStrategy`, "value" from `ValueStrategy`).

### 4.4 Restore evidence attachment

**Problem:** `pipeline.py:191` gates `attach_evidence` on `c.get("mode") == "momentum"`. After 4.3, this will work again when candidates carry their real mode.

**No change needed** — the check is correct once mode is restored.

### 4.5 `learning.py` — declare uncalibrated state honestly

**Problem:** `get_adaptive_weight_multiplier` always returns 1.0 (history never populated) but looks like it's doing something.

**Fix:** Make this explicit like TQS does:
```python
def get_adaptive_weight_multiplier(self, strategy_name: str, regime: str) -> float:
    if not self.performance_history:
        return 1.0  # ponytail: no-op until record_performance is called; see learning.py
    # ... rest of logic ...
```

This is already the behavior; just make it legible. The CHANGES_REVIEW note: "say 'not calibrated'" applies more to UX than internals — leave UX for when a caller actually surfaces this.

---

## Phase 5: Regime — extend the 7-class engine (separate context)

**Goal:** One regime system. `MarketRegimeIntelligence` is replaced by an extension of `MarketRegimeEngine` from `screener/core/regime_engine.py` that adds confidence, transition probability, and persistence fields without replacing the underlying 7-class classification.

**Action:**
1. Read `screener/core/regime_engine.py` in full.
2. Add `RegimeDetail` dataclass with extra fields to its output.
3. Update `MarketRegimeIntelligence.assess()` to delegate to `MarketRegimeEngine.classify()` for the regime label, then derive the extra fields from the existing evidence.
4. Delete or stub `market_regime_intelligence.py`'s own classification logic.
5. Update golden tests if regime detail fields change (with cited evidence per roadmap §5).

---

## Verification Checklist (end of Phase 1)

- [ ] `python -m pytest tests/test_platform.py -v` — 4/4 pass
- [ ] `python -m pytest tests/test_consolidation.py -v` — relevant test passes
- [ ] `python -m pytest tests/test_regime_value.py -v` — 2/2 pass
- [ ] `python -m pytest tests/test_golden_ranking.py -v` — 4/4 pass
- [ ] `python -m pytest tests/test_quick_wins.py -v` — partial-scan guard passes
- [ ] `python -m pytest -v -k "not test_daytrade"` — 12 previously failing tests now pass
- [ ] `python -m pytest -v` — overall count improves from 167→179 passing (or better)

---

## Files touched (Phase 1 only)

| File | Change | Lines affected |
|------|--------|---------------|
| `screener/platform.py` | Fix 1.1: candidate filter | ~1 line |
| `screener/pipeline.py` | Fix 1.2: restore `assess_regime`; Fix 1.3: caution vocabulary | ~20 lines |
| `screener/core/fusion.py` | Fix 1.4: deep copy | ~2 lines |

Total: ~3 files, ~23 lines changed. All new engine files untouched.

---

## What is deliberately NOT in this plan

- No changes to scoring logic, feature engine, importer, or TQS
- No changes to golden fixture data (tests must pass without updating them)
- No refactoring of passing code
- Fusion agreement boost removal deferred to Phase 4 (not needed for green)
- `DecisionEngine` mode fix deferred to Phase 4 (gated by Phase 3 flag)
- `MarketRegimeIntelligence` 12-class logic not deleted yet (Phase 5 will replace it)
