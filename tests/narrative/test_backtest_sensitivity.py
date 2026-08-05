"""Phase 5 step 38a tests (plan 11): parameter-sensitivity sweeps produce a
plateau-vs-spike verdict.

`_classify_sensitivity` is tested directly against hand-constructed
per-grid-value results — this is where "you control which threshold values
would show an effect" from the acceptance criterion is actually exercised;
`parameter_sensitivity_sweep` itself is additionally exercised end-to-end
against real synthetic OHLCV to prove it runs and returns the right shape
(one point per grid value, wired to a real config threshold), without
asserting a specific plateau/spike verdict from the live narrative engine —
that verdict depends on the engine's actual response to a threshold on
random synthetic data, which is not something a unit test should pin down
without becoming flaky. See CLAUDE.md's plan-review notes for that judgment
call."""

from __future__ import annotations

from screener.config import load_config
from screener.narrative.backtest import (
    _classify_sensitivity,
    parameter_sensitivity_sweep,
)

from tests.conftest import make_ohlcv


def test_classify_sensitivity_reports_plateau_when_effect_persists_across_the_grid():
    points = [
        {"value": 20, "mean": 3.0, "p_value": 0.01, "n_dates": 30},
        {"value": 25, "mean": 3.2, "p_value": 0.02, "n_dates": 30},
        {"value": 30, "mean": 2.8, "p_value": 0.03, "n_dates": 30},
    ]
    assert _classify_sensitivity(points, alpha=0.10) == "plateau"


def test_classify_sensitivity_reports_spike_when_only_the_chosen_value_shows_an_effect():
    points = [
        {"value": 20, "mean": 0.1, "p_value": 0.9, "n_dates": 30},
        {"value": 25, "mean": 3.2, "p_value": 0.01, "n_dates": 30},
        {"value": 30, "mean": -0.2, "p_value": 0.8, "n_dates": 30},
    ]
    assert _classify_sensitivity(points, alpha=0.10) == "spike"


def test_classify_sensitivity_reports_insufficient_data_below_3_usable_points():
    points = [{"value": 20, "mean": 3.0, "p_value": 0.01, "n_dates": 30}]
    assert _classify_sensitivity(points, alpha=0.10) == "insufficient_data"


def test_parameter_sensitivity_sweep_runs_end_to_end_and_returns_one_point_per_grid_value():
    cfg = load_config(
        overrides={
            "narrative_backtest": {
                "years": 2, "horizons": [20], "primary_horizon": 20,
                "sample_every_days": 20, "exploratory_every_days": 40,
                "warmup_bars": 260, "embargo_days": 20,
            },
            "providers": {"nse": {"enabled": False}},
        }
    )
    histories = {"AAA": make_ohlcv(days=340, seed=11, daily_drift=0.0012)}
    bench = make_ohlcv(days=340, seed=1, daily_drift=0.0005)

    grid = [20, 25, 30]
    result = parameter_sensitivity_sweep(histories, bench, cfg, "momentum.adx_min", grid)

    assert result["param_path"] == "momentum.adx_min"
    assert result["grid"] == grid
    assert len(result["points"]) == len(grid)
    assert [p["value"] for p in result["points"]] == grid
    assert result["verdict"] in {"plateau", "spike", "mixed", "insufficient_data"}
    # sweeping the config must not mutate the original cfg
    assert int(cfg.momentum.adx_min) == 25
