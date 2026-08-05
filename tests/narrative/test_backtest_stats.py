"""Phase 6 tests (plan 10): purged embargoed split, Fama-MacBeth vs pooled
t-stat inflation, block bootstrap, BH-FDR, survivorship sensitivity."""

from __future__ import annotations

import numpy as np
import pandas as pd

from screener.config import load_config
from screener.narrative.backtest import (
    bh_fdr,
    block_bootstrap_ci,
    fama_macbeth,
    pooled_t_test,
    purge_and_split,
    survivorship_sensitivity,
)


def test_purging_removes_exactly_rows_whose_forward_window_crosses_embargo():
    cfg = load_config(
        overrides={"narrative_backtest": {"primary_horizon": 5, "embargo_days": 2, "holdout_frac": 0.3}}
    )
    base = pd.Timestamp("2024-01-01")
    rows = []
    for i in range(10):
        date = base + pd.Timedelta(days=i)
        exit_date = date + pd.Timedelta(days=2)
        rows.append({"date": str(date.date()), "exit_date_h5": str(exit_date.date())})

    train, holdout, meta = purge_and_split(rows, cfg)

    assert meta["n_dates"] == 10
    assert meta["n_train_dates"] == 7
    assert meta["n_holdout_dates"] == 3
    kept_dates = {r["date"] for r in train}
    expected_kept = {str((base + pd.Timedelta(days=i)).date()) for i in (0, 1, 2, 3)}
    assert kept_dates == expected_kept
    assert meta["n_purged"] == 3
    assert len(holdout) == 3


def test_fama_macbeth_is_not_inflated_by_cross_sectional_correlation_but_pooled_is():
    """A value that is CONSTANT within each date (the market-factor case —
    every name shares it) has only `T` true independent observations. A
    pooled t-stat that treats every (date, symbol) row as independent
    inflates significance by ~sqrt(N); Fama-MacBeth (one observation per
    date) does not."""
    rng = np.random.default_rng(42)
    n_dates, n_per_date = 10, 50
    date_effects = rng.normal(0.1, 1.0, n_dates)

    pooled_values = []
    for effect in date_effects:
        pooled_values.extend([effect] * n_per_date)

    fm = fama_macbeth(list(date_effects), lags=1)
    pooled = pooled_t_test(pooled_values)

    assert fm["t_stat"] is not None and pooled["t_stat"] is not None
    assert abs(pooled["t_stat"]) > 3 * abs(fm["t_stat"])


def test_block_bootstrap_widens_ci_on_autocorrelated_data_vs_naive_iid():
    rng = np.random.default_rng(3)
    n = 200
    x = np.zeros(n)
    for t in range(1, n):
        x[t] = 0.85 * x[t - 1] + rng.normal(0, 1.0)

    naive_lo, naive_hi = block_bootstrap_ci(list(x), block_len=1, n_boot=400, seed=1)
    block_lo, block_hi = block_bootstrap_ci(list(x), block_len=15, n_boot=400, seed=1)

    assert (block_hi - block_lo) > (naive_hi - naive_lo)


def test_bh_fdr_controls_false_discoveries_under_null():
    pvals = [0.9, 0.5, 0.3]
    _adjusted, rejected = bh_fdr(pvals, alpha=0.10)
    assert not any(rejected)


def test_bh_fdr_rejects_a_clear_signal_among_nulls():
    pvals = [0.001, 0.5, 0.9]
    adjusted, rejected = bh_fdr(pvals, alpha=0.10)
    assert rejected[0] is True
    assert adjusted[0] <= 0.10
    assert not rejected[1] and not rejected[2]


def test_survivorship_sensitivity_produces_a_wider_interval_than_the_point_estimate():
    point = 5.0
    out = survivorship_sensitivity(point, years=10)
    assert out["high_pct"] - out["low_pct"] > 0
    # bounding assumption biases the interval downward from the (survivorship-
    # inflated) point estimate — it is a caveat, not a confirmation.
    assert out["high_pct"] < point
