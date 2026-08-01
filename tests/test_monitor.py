import pandas as pd
import pytest

from screener.data.provider import MarketDataProvider
from screener.monitor import evaluate_position, load_positions
from tests.conftest import make_downtrend, make_ohlcv, make_uptrend


class StubProvider(MarketDataProvider):
    name = "stub"

    def __init__(self, df):
        self.df = df

    def get_ohlcv(self, symbol, lookback_days):
        return self.df

    def get_benchmark_ohlcv(self, lookback_days):
        return make_ohlcv(daily_drift=0.0004, daily_vol=0.008, seed=1)

    def get_fundamentals(self, symbol):
        return {}


def _pos(entry_price, days_ago=10, stop=None, target=None):
    return {"symbol": "TEST", "entry_price": entry_price,
            "entry_date": pd.Timestamp("2026-07-31") - pd.tseries.offsets.BDay(days_ago),
            "stop_loss": stop, "target": target}


@pytest.fixture
def bench():
    return make_ohlcv(daily_drift=0.0004, daily_vol=0.008, seed=1)


def test_stop_breach_is_exit(cfg, bench):
    df = make_uptrend(seed=7)
    close = float(df["close"].iloc[-1])
    pos = _pos(entry_price=close * 1.10, stop=close * 1.05)  # stop above price
    r = evaluate_position(pos, StubProvider(df), bench, cfg)
    assert r["verdict"] == "EXIT"
    assert any("stop" in x for x in r["reasons"])


def test_broken_trend_is_exit(cfg, bench):
    df = make_downtrend(seed=9)
    close = float(df["close"].iloc[-1])
    pos = _pos(entry_price=close, stop=close * 0.5)  # stop far away
    r = evaluate_position(pos, StubProvider(df), bench, cfg)
    assert r["verdict"] == "EXIT"
    assert any("trend" in x for x in r["reasons"])


def test_target_reached_is_book(cfg, bench):
    df = make_uptrend(seed=7)
    close = float(df["close"].iloc[-1])
    pos = _pos(entry_price=close * 0.90, stop=close * 0.5, target=close * 0.95)
    r = evaluate_position(pos, StubProvider(df), bench, cfg)
    assert r["verdict"] == "BOOK"


def test_healthy_position_is_hold_or_warn(cfg, bench):
    df = make_uptrend(seed=7)
    close = float(df["close"].iloc[-1])
    pos = _pos(entry_price=close * 0.98, stop=close * 0.90, target=close * 1.10)
    r = evaluate_position(pos, StubProvider(df), bench, cfg)
    # uptrend fixture ends RSI-hot, so WARN is acceptable; never EXIT/BOOK
    assert r["verdict"] in ("HOLD", "WARN")
    assert r["pnl_pct"] > 0


def test_expired_holding_period(cfg, bench):
    df = make_uptrend(seed=7)
    close = float(df["close"].iloc[-1])
    pos = _pos(entry_price=close * 0.99, days_ago=45, stop=close * 0.5,
               target=close * 2)
    r = evaluate_position(pos, StubProvider(df), bench, cfg)
    assert r["verdict"] in ("EXIT", "BOOK")
    assert any("expired" in x for x in r["reasons"])


def test_load_positions(tmp_path):
    f = tmp_path / "positions.yaml"
    f.write_text("""
positions:
  - symbol: reliance
    entry_price: 2900
    entry_date: 2026-07-15
""")
    ps = load_positions(f)
    assert ps[0]["symbol"] == "RELIANCE"
    assert ps[0]["stop_loss"] is None
