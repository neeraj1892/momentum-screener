import numpy as np
import pandas as pd

from screener.backtest.engine import Trade, compute_metrics, run_backtest
from tests.conftest import make_downtrend, make_ohlcv, make_uptrend


def _trade(sym, entry, exit_, days=10, reason="target"):
    d0 = pd.Timestamp("2026-01-05")
    return Trade(sym, d0, entry, d0 + pd.Timedelta(days=days), exit_, reason)


def test_metrics_math():
    trades = [_trade("A", 100, 108), _trade("B", 100, 96, reason="stop"),
              _trade("C", 100, 105)]
    equity = pd.Series(np.linspace(1.0, 1.1, 300),
                       index=pd.bdate_range("2025-01-01", periods=300))
    m = compute_metrics(trades, equity)
    assert m["trades"] == 3
    assert m["win_rate_pct"] == round(2 / 3 * 100, 1)
    assert m["avg_gain_pct"] == round((8 + 5) / 2, 2)
    assert m["avg_loss_pct"] == -4.0
    assert m["profit_factor"] == round(13 / 4, 2)
    assert m["expectancy_pct"] == round((8 - 4 + 5) / 3, 2)
    assert m["max_drawdown_pct"] <= 0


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


def test_backtest_deterministic(cfg):
    histories = {"UPA": make_uptrend(days=450, seed=201),
                 "UPB": make_uptrend(days=450, seed=202)}
    bench = make_ohlcv(days=450, seed=203)
    m1 = run_backtest(histories, bench, cfg)
    m2 = run_backtest({k: v.copy() for k, v in histories.items()}, bench.copy(), cfg)
    assert m1["trade_log"] == m2["trade_log"]
