import pytest

from screener.strategies.momentum import MomentumStrategy
from screener.validation import build_validation_artifact, simulate_strategy
from tests.conftest import make_bull_benchmark, make_uptrend


def test_simulate_strategy_momentum_produces_records_and_is_deterministic(cfg):
    hist = {"AAA": make_uptrend(days=500, seed=71), "BBB": make_uptrend(days=500, seed=72)}
    bench = make_bull_benchmark(days=500)
    strat = MomentumStrategy(cfg)
    r1 = simulate_strategy(hist, bench, cfg, strat)
    r2 = simulate_strategy({k: v.copy() for k, v in hist.items()}, bench.copy(), cfg, strat)
    assert r1 == r2
    for r in r1:
        assert set(r) == {
            "symbol", "date", "resolved_date", "strategy", "band",
            "hit_t1", "hit_t2", "stopped", "ret_pct",
        }
        assert r["strategy"] == "momentum"


def test_build_validation_artifact_shape(cfg):
    hist = {"AAA": make_uptrend(days=500, seed=71), "BBB": make_uptrend(days=500, seed=72)}
    bench = make_bull_benchmark(days=500)
    artifact = build_validation_artifact(hist, bench, cfg, "momentum")
    assert artifact["strategy"] == "momentum"
    assert "gate" in artifact and isinstance(artifact["gate"]["passed"], bool)
    assert artifact["gate"]["reason"]
    assert "holdout" in artifact and "bootstrap_ci_pct" in artifact["holdout"]
    assert "band_fdr" in artifact and len(artifact["band_fdr"]["bands"]) == 4
    # tiny synthetic universe: nowhere near the evidence floor -> gate withholds judgment honestly
    assert artifact["gate"]["passed"] is False


def test_validate_unknown_strategy_raises(cfg):
    with pytest.raises(ValueError):
        build_validation_artifact({}, make_bull_benchmark(), cfg, "not_a_real_strategy")


def test_validate_strategy_swing_runs_even_though_disabled_in_config(cfg):
    """The harness must instantiate strategies directly from the registry,
    not via build_strategies() (which skips config-disabled strategies) —
    validating a strategy BEFORE it's enabled is the whole point."""
    hist = {"AAA": make_uptrend(days=500, seed=71)}
    bench = make_bull_benchmark(days=500)
    artifact = build_validation_artifact(hist, bench, cfg, "swing")
    assert artifact["strategy"] == "swing"
