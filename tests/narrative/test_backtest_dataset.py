"""Phase 2 config invariants + Phase 3 replay-harness tests (plan 10)."""

from __future__ import annotations

import numpy as np
import pandas as pd
import pytest

from screener.config import load_config
from screener.indicators.engine import compute_snapshot
from screener.narrative import analyze_narrative
from screener.narrative.backtest import build_dataset

from tests.conftest import make_ohlcv


# ---------------------------------------------------------------------------
# Phase 2 — config invariants
# ---------------------------------------------------------------------------

def test_narrative_backtest_config_loads():
    cfg = load_config()
    assert int(cfg.narrative_backtest.primary_horizon) == 60


def test_headline_cadence_never_overlaps_the_primary_horizon():
    cfg = load_config()
    nb = cfg.narrative_backtest
    assert int(nb.sample_every_days) >= int(nb.primary_horizon), (
        "sample_every_days must stay >= primary_horizon or headline windows overlap"
    )
    assert int(nb.embargo_days) >= int(nb.primary_horizon), (
        "embargo_days must stay >= primary_horizon or holdout leaks into train"
    )
    # This invariant is meaningless unless the gate actually samples at this
    # cadence (previously build_dataset always used exploratory_every_days
    # regardless of caller, so the config comment was aspirational, not
    # enforced). Derived-lags at this cadence must be 1 (non-overlapping).
    from screener.narrative.backtest import _nw_lags_for_cadence

    assert _nw_lags_for_cadence(int(nb.primary_horizon), int(nb.sample_every_days)) == 1


def test_gate_dataset_samples_at_sample_every_days_not_exploratory_cadence():
    """Regression: there used to be only ONE dataset, built at the dense
    `exploratory_every_days` cadence, fed to both the exploratory report AND
    the holdout gate — so the gate's Fama-MacBeth ran over the same
    overlapping windows the config's non-overlap comment claimed to
    prevent. build_dataset(cadence_days=sample_every_days) must produce
    rows spaced >= primary_horizon apart per symbol, and strictly fewer
    rows than the default exploratory cadence."""
    cfg = load_config(
        overrides={
            "narrative_backtest": {
                "years": 2, "horizons": [20], "primary_horizon": 20,
                "sample_every_days": 20, "exploratory_every_days": 5,
                "warmup_bars": 260, "embargo_days": 20,
            },
            "providers": {"nse": {"enabled": False}},
        }
    )
    histories = {"AAA": make_ohlcv(days=340, seed=11, daily_drift=0.0012)}
    bench = make_ohlcv(days=340, seed=1, daily_drift=0.0005)

    nb = cfg.narrative_backtest
    gating_rows = build_dataset(histories, bench, cfg, cadence_days=int(nb.sample_every_days))
    exploratory_rows = build_dataset(histories, bench, cfg)

    dates = sorted(pd.Timestamp(r["date"]) for r in gating_rows)
    gaps = [(b - a).days for a, b in zip(dates, dates[1:])]
    assert gaps and min(gaps) >= int(nb.primary_horizon)
    assert len(gating_rows) < len(exploratory_rows)


# ---------------------------------------------------------------------------
# Phase 3 — build_dataset
# ---------------------------------------------------------------------------

_SMALL_NB_OVERRIDE = {
    "narrative_backtest": {
        "years": 2,
        "horizons": [10, 20],
        "primary_horizon": 20,
        "sample_every_days": 20,
        "exploratory_every_days": 40,
        "warmup_bars": 260,
        "embargo_days": 20,
        "min_resolved": 1,
        "min_independent_dates": 1,
        "permutation_runs": 10,
        "bootstrap_blocks": 10,
    },
    "providers": {"nse": {"enabled": False}},
}


@pytest.fixture
def small_cfg():
    return load_config(overrides=_SMALL_NB_OVERRIDE)


@pytest.fixture
def two_symbol_histories():
    return {
        "AAA": make_ohlcv(days=340, seed=11, daily_drift=0.0012),
        "BBB": make_ohlcv(days=340, seed=13, daily_drift=-0.0008),
    }


@pytest.fixture
def bench(small_cfg):
    return make_ohlcv(days=340, seed=1, daily_drift=0.0005)


def test_build_dataset_one_row_per_symbol_per_sampled_date(small_cfg, two_symbol_histories, bench):
    rows = build_dataset(two_symbol_histories, bench, small_cfg)
    assert rows
    seen = set()
    for r in rows:
        key = (r["symbol"], r["date"])
        assert key not in seen, "duplicate (symbol, date) row"
        seen.add(key)
        assert r["symbol"] in two_symbol_histories


def test_rows_without_a_full_forward_window_are_absent(small_cfg, two_symbol_histories, bench):
    rows = build_dataset(two_symbol_histories, bench, small_cfg)
    max_h = max(int(x) for x in small_cfg.narrative_backtest.horizons)
    for sym, df in two_symbol_histories.items():
        last_valid_date = df.index[len(df) - max_h - 2]
        for r in rows:
            if r["symbol"] == sym:
                assert pd.Timestamp(r["date"]) <= last_valid_date


def test_fwd_return_matches_hand_computed_value(small_cfg, two_symbol_histories, bench):
    rows = build_dataset(two_symbol_histories, bench, small_cfg)
    row = next(r for r in rows if r["symbol"] == "AAA")
    df = two_symbol_histories["AAA"]
    date = pd.Timestamp(row["date"])
    pos = df.index.get_loc(date)
    h = int(small_cfg.narrative_backtest.primary_horizon)
    entry = float(df.iloc[pos + 1]["open"])
    exit_close = float(df.iloc[pos + 1 + h]["close"])
    expected = round((exit_close / entry - 1) * 100.0, 4)
    assert row[f"fwd_return_pct_h{h}"] == pytest.approx(expected)


def test_breakout_signal_fires_on_a_constructed_new_high_bar(small_cfg, bench):
    df = make_ohlcv(340, seed=21, daily_drift=0.0002, daily_vol=0.006)
    col = df.columns.get_loc
    bi = 260  # first sample position for this config (warmup_bars=260)
    date = bench.index[bi]
    assert df.index[bi] == date  # symbol and bench share the same calendar

    # Match compute_snapshot's high_52w window exactly: prior 252 bars,
    # excluding today (iloc[-253:-1] of the window ending at `bi`).
    baseline_high = float(df["high"].iloc[bi - 252 : bi].max())
    df.iloc[bi, col("close")] = baseline_high * 1.10
    df.iloc[bi, col("high")] = baseline_high * 1.11
    df.iloc[bi - 4 : bi + 1, col("volume")] *= 3.0  # rel_volume surge

    rows = build_dataset({"BREAK": df}, bench, small_cfg)
    row = next(r for r in rows if r["symbol"] == "BREAK" and r["date"] == str(date.date()))
    assert row["breakout_signal"] is True


def test_row_features_are_byte_identical_to_direct_analyze_narrative_call(
    small_cfg, two_symbol_histories, bench
):
    rows = build_dataset(two_symbol_histories, bench, small_cfg)
    row = next(r for r in rows if r["symbol"] == "AAA")
    df = two_symbol_histories["AAA"]
    date = pd.Timestamp(row["date"])
    pos = df.index.get_loc(date)
    bi = bench.index.get_loc(date)

    window = df.iloc[: pos + 1]
    bench_window = bench.iloc[: bi + 1]
    snap = compute_snapshot(window, bench_window, small_cfg)
    direct = analyze_narrative("AAA", window, bench_window, snap, small_cfg)

    assert row["stage"] == direct.stage
    assert row["action"] == direct.action
    assert row["rating"] == direct.rating
    assert row["risk_score"] == direct.risk_score
    assert row["risk_category"] == direct.risk_category
    assert row["health"] == direct.stage_health
    assert row["trend_short"] == direct.trend_short
    expected_corr = direct.correction.get("classification") if direct.correction else None
    assert row["correction_class"] == expected_corr


# ---------------------------------------------------------------------------
# Phase 5 step 37 — regime stamping (point-in-time, one call per date)
# ---------------------------------------------------------------------------

def test_row_regime_matches_a_direct_point_in_time_classification(small_cfg, two_symbol_histories, bench):
    """Every row sampled on a given date must carry the SAME regime label
    (it depends only on the shared benchmark calendar up to and including
    that date — never on anything after it, and never on the symbol)."""
    from screener.core.regime_engine import MarketRegimeEngine

    rows = build_dataset(two_symbol_histories, bench, small_cfg)
    row = rows[0]
    date = pd.Timestamp(row["date"])
    bi = bench.index.get_loc(date)
    bench_window = bench.iloc[: bi + 1]
    expected = MarketRegimeEngine(small_cfg).classify(bench_window).get("trend_regime")
    assert row["regime"] == expected

    same_date_rows = [r for r in rows if r["date"] == row["date"]]
    assert len(same_date_rows) > 1
    assert {r["regime"] for r in same_date_rows} == {expected}
