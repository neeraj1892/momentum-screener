"""Phase 5 step 36 tests (plan 11): the within-date permutation test is
demonstrably more conservative than the old pooled max-min-over-3-verbs
scheme on a fixture with cross-sectional structure; the 3 primary
hypotheses in `edge_report` each ship a block-bootstrap CI, a
survivorship-sensitivity bound, and a regime breakdown."""

from __future__ import annotations

import numpy as np
import pandas as pd

from screener.config import load_config
from screener.narrative.backtest import (
    _permutation_test_stage2,
    _pooled_permutation_test_stage2,
    edge_report,
)

CFG = load_config(overrides={"narrative_backtest": {"permutation_runs": 500, "permutation_seed": 11}})
H = int(CFG.narrative_backtest.primary_horizon)


def _dated(base, offset_days):
    return str((pd.Timestamp(base) + pd.Timedelta(days=offset_days)).date())


def test_old_pooled_maxmin_over_rejects_relative_to_new_within_date_buy_vs_hold():
    """Every date shares a common shock affecting Buy, Hold, AND Reduce
    alike; Buy and Hold are drawn from the IDENTICAL distribution every
    date (the true Buy-vs-Hold spread is exactly zero), while Reduce is
    genuinely, consistently ~6 points worse — a real effect, but one that
    has nothing to do with whether Buy beats Hold. The OLD pooled
    max-min-over-3-verbs statistic is dominated by the (real but
    irrelevant) Reduce effect and reports a large, 'significant' spread
    for a hypothesis it isn't even testing; the new within-date,
    Buy-vs-Hold-only test correctly finds no effect."""
    rng = np.random.default_rng(4)
    cost_key = f"cost_adj_rel_return_pct_h{H}"
    rows = []
    for d in range(15):
        date = _dated("2024-01-01", d * 5)
        shock = rng.normal(0, 5.0)
        for _k in range(8):
            rows.append({"date": date, "stage": 2, "action": "Buy", cost_key: shock + rng.normal(0, 1.0)})
            rows.append({"date": date, "stage": 2, "action": "Hold", cost_key: shock + rng.normal(0, 1.0)})
            rows.append({"date": date, "stage": 2, "action": "Reduce", cost_key: shock - 6.0 + rng.normal(0, 1.0)})

    pooled = _pooled_permutation_test_stage2(rows, cost_key, CFG)
    within = _permutation_test_stage2(rows, cost_key, CFG)

    assert pooled["p_value"] is not None and within["p_value"] is not None
    assert pooled["p_value"] < 0.05          # "significant" — for the wrong reason (Reduce, not Buy vs Hold)
    assert within["p_value"] > 0.05           # correctly finds no genuine Buy-vs-Hold effect
    assert within["p_value"] > pooled["p_value"]


def test_within_date_permutation_is_significant_when_buy_genuinely_beats_hold():
    """Sanity check: the new scheme still detects a real, within-date
    Buy-vs-Hold effect (it is more conservative, not powerless)."""
    rng = np.random.default_rng(8)
    cost_key = f"cost_adj_rel_return_pct_h{H}"
    rows = []
    for d in range(15):
        date = _dated("2024-01-01", d * 5)
        shock = rng.normal(0, 3.0)
        for _k in range(8):
            rows.append({"date": date, "stage": 2, "action": "Buy", cost_key: shock + 6.0 + rng.normal(0, 1.0)})
            rows.append({"date": date, "stage": 2, "action": "Hold", cost_key: shock + rng.normal(0, 1.0)})

    within = _permutation_test_stage2(rows, cost_key, CFG)
    assert within["p_value"] is not None and within["p_value"] < 0.05


def test_edge_report_primaries_carry_ci_survivorship_bound_and_regime_breakdown():
    edge_cfg = load_config(overrides={"narrative_backtest": {"min_resolved": 10, "min_independent_dates": 3}})
    eh = int(edge_cfg.narrative_backtest.primary_horizon)
    rows = []
    dates = [f"2024-01-{d:02d}" for d in range(1, 11)]
    for di, date in enumerate(dates):
        # regime is a per-DATE classification (every row sampled on the
        # same date shares it, as build_dataset stamps it) — the last 2
        # dates are deliberately a thin regime bucket.
        regime = "Bear" if di >= 8 else "Bull"
        for i in range(6):
            perfect = i % 2 == 0
            rel = 5.0 if perfect else -5.0
            rows.append(
                {
                    "date": date,
                    "regime": regime,
                    "stage": 2,
                    "action": "Buy" if perfect else "Hold",
                    "risk_score": 50.0 + i,
                    "evidence_factors": {"perfect": perfect},
                    "health": {},
                    f"rel_return_pct_h{eh}": rel,
                    f"cost_adj_rel_return_pct_h{eh}": rel,
                    f"outperformed_h{eh}": rel > 0,
                    f"max_drawdown_pct_h{eh}": -5.0,
                }
            )

    report = edge_report(rows, edge_cfg)
    for name in ("stage_separation", "action_within_stage2", "risk_vs_drawdown"):
        primary = report["primary"][name]
        assert "block_bootstrap_ci" in primary
        assert "survivorship_sensitivity" in primary
        assert "by_regime" in primary

    assert "permutation" in report["primary"]["action_within_stage2"]
    assert report["primary"]["action_within_stage2"]["by_regime"]["Bear"]["insufficient_dates"] is True
    assert "n_specifications_explored" in report["header"]
    assert "multiple_comparisons_note" in report["header"]
