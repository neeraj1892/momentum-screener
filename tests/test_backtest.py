import numpy as np
import pandas as pd

from screener.backtest.engine import (
    Trade,
    bootstrap_ci,
    compute_metrics,
    permutation_test,
    run_backtest,
)
from tests.conftest import make_downtrend, make_ohlcv, make_uptrend


def _trade(sym, entry, exit_, days=10, reason="target"):
    d0 = pd.Timestamp("2026-01-05")
    return Trade(sym, d0, entry, d0 + pd.Timedelta(days=days), exit_, reason)


def test_metrics_math():
    trades = [
        _trade("A", 100, 108),
        _trade("B", 100, 96, reason="stop"),
        _trade("C", 100, 105),
    ]
    equity = pd.Series(
        np.linspace(1.0, 1.1, 300), index=pd.bdate_range("2025-01-01", periods=300)
    )
    m = compute_metrics(trades, equity)
    assert m["trades"] == 3
    assert m["win_rate_pct"] == round(2 / 3 * 100, 1)
    assert m["avg_gain_pct"] == round((8 + 5) / 2, 2)
    assert m["avg_loss_pct"] == -4.0
    assert m["profit_factor"] == round(13 / 4, 2)
    assert m["expectancy_pct"] == round((8 - 4 + 5) / 3, 2)
    assert m["max_drawdown_pct"] <= 0
    assert m["calmar"] == float("inf")  # monotonic equity -> zero drawdown
    assert m["ulcer_index"] == 0.0
    assert "permutation_p_value" in m
    assert "permutation_significant" in m
    assert "bootstrap_mean_return_low_pct" in m
    assert "bootstrap_mean_return_high_pct" in m


def test_calmar_and_ulcer_with_real_drawdown():
    # Equity rises to 1.2, drops to 0.9 (a real -25% drawdown), recovers to 1.1.
    values = (
        list(np.linspace(1.0, 1.2, 100))
        + list(np.linspace(1.2, 0.9, 50))
        + list(np.linspace(0.9, 1.1, 150))
    )
    equity = pd.Series(values, index=pd.bdate_range("2025-01-01", periods=300))
    m = compute_metrics([], equity)
    assert m["max_drawdown_pct"] < -20  # the 1.2 -> 0.9 leg
    assert m["calmar"] == round(m["cagr_pct"] / abs(m["max_drawdown_pct"]), 2)
    assert m["ulcer_index"] > 0
    assert "significance_note" in m


def test_permutation_test_and_bootstrap_ci_deterministic():
    rets = np.array([8.0, -4.0, 5.0, -2.0, 6.0])
    p1 = permutation_test(rets)
    p2 = permutation_test(rets)
    assert p1 == p2
    b1 = bootstrap_ci(rets)
    b2 = bootstrap_ci(rets)
    assert b1 == b2


def test_permutation_test_detects_real_edge():
    rets = np.array([8.0, 6.0, 7.0, 9.0, 5.0])
    p = permutation_test(rets)
    assert p["p_value"] < 0.1


def test_permutation_test_and_bootstrap_ci_degenerate():
    for rets in (np.array([]), np.array([5.0])):
        p = permutation_test(rets)
        assert p["p_value"] is None
        assert "too few trades" in p["note"]
        b = bootstrap_ci(rets)
        assert b["low"] is None and b["high"] is None
        assert "too few trades" in b["note"]


def test_backtest_runs_and_trades_uptrends(cfg):
    histories = {
        "UPA": make_uptrend(days=500, seed=101),
        "UPB": make_uptrend(days=500, seed=102),
        "DOWN": make_downtrend(days=500, seed=103),
    }
    bench = make_ohlcv(days=500, daily_drift=0.0004, daily_vol=0.008, seed=104)
    m = run_backtest(histories, bench, cfg)
    assert isinstance(m["trades"], int)
    # Downtrending stock must never be bought (EMA gate).
    assert all(t["symbol"] != "DOWN" for t in m["trade_log"])


def test_equity_curve_captures_stop_out_day_loss():
    """Regression: positions used to be deleted (on exit) before the
    mark-equity loop ran, so the exit day's P&L -- often the worst day,
    e.g. a stop-out -- never entered the equity series, and drawdown was
    computed on a curve that silently skipped its biggest loss. Scripted
    fixture: a single position, a scripted -20%-in-one-day stop-out.
    Confirmed against the pre-fix code: same fixture produced max_dd=-2.47%
    (the crash day invisible to the curve); this must show the real loss."""
    from screener.config import load_config
    from screener.backtest.engine import run_backtest

    rng = np.random.default_rng(11)
    days = 320
    idx = pd.bdate_range("2024-01-02", periods=days)
    rets = rng.normal(0.0012, 0.008, days)
    close = 100 * np.exp(np.cumsum(rets))
    high = close * 1.006
    low = close * 0.994
    open_ = np.concatenate([[100.0], close[:-1]])
    volume = np.full(days, 2_000_000.0)
    df = pd.DataFrame(
        {"open": open_, "high": high, "low": low, "close": close, "volume": volume},
        index=idx,
    )

    crash_day = 280
    prev_close = close[crash_day - 1]
    col = df.columns.get_loc
    df.iloc[crash_day, col("open")] = prev_close * 0.80
    df.iloc[crash_day, col("low")] = prev_close * 0.75
    df.iloc[crash_day, col("high")] = prev_close * 0.82
    df.iloc[crash_day, col("close")] = prev_close * 0.80

    bench = df.copy()
    cfg = load_config(
        overrides={
            "backtest": {"positions": 1, "rebalance_every_days": 1},
            "providers": {"nse": {"enabled": False}},
        }
    )
    m = run_backtest({"X": df}, bench, cfg)

    stopped = [t for t in m["trade_log"] if t["reason"] == "stop"]
    assert stopped and stopped[0]["return_pct"] < -15.0
    # The pre-fix code produced max_drawdown_pct of only -2.47% on this
    # exact fixture (the stop-out day was invisible to the curve).
    assert m["max_drawdown_pct"] <= -15.0


def test_backtest_deterministic(cfg):
    histories = {
        "UPA": make_uptrend(days=450, seed=201),
        "UPB": make_uptrend(days=450, seed=202),
    }
    bench = make_ohlcv(days=450, seed=203)
    m1 = run_backtest(histories, bench, cfg)
    m2 = run_backtest({k: v.copy() for k, v in histories.items()}, bench.copy(), cfg)
    assert m1["trade_log"] == m2["trade_log"]
