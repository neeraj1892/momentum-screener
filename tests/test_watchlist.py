import pandas as pd
import pytest

from screener.data.provider import MarketDataProvider
from screener.watchlist import evaluate_watch, evaluate_watchlist


class StubProvider(MarketDataProvider):
    name = "stub"

    def __init__(self, df):
        self.df = df

    def get_ohlcv(self, symbol, lookback_days):
        return self.df

    def get_benchmark_ohlcv(self, lookback_days):
        raise NotImplementedError

    def get_fundamentals(self, symbol):
        return {}


def _df(last_close: float, days: int = 60):
    idx = pd.bdate_range(end="2026-07-31", periods=days)
    closes = [last_close] * days
    closes[-1] = last_close
    return pd.DataFrame(
        {
            "open": closes,
            "high": [c * 1.01 for c in closes],
            "low": [c * 0.99 for c in closes],
            "close": closes,
            "volume": [1_000_000] * days,
        },
        index=idx,
    )


def test_triggered_cross_above(cfg):
    df = _df(105.0)
    entry = {"symbol": "test", "trigger": 100.0, "trigger_type": "cross_above"}
    r = evaluate_watch(entry, StubProvider(df), cfg)
    assert r["status"] == "TRIGGERED"
    assert r["symbol"] == "TEST"


def test_triggered_cross_below(cfg):
    df = _df(95.0)
    entry = {"symbol": "TEST", "trigger": 100.0, "trigger_type": "cross_below"}
    r = evaluate_watch(entry, StubProvider(df), cfg)
    assert r["status"] == "TRIGGERED"


def test_approaching_within_pct(cfg):
    df = _df(99.5)  # 0.5% below a 100 trigger, within the 1% default band
    entry = {"symbol": "TEST", "trigger": 100.0}
    r = evaluate_watch(entry, StubProvider(df), cfg)
    assert r["status"] == "APPROACHING"


def test_invalidated_stop_breached_before_trigger(cfg):
    df = _df(88.0)
    entry = {"symbol": "TEST", "trigger": 100.0, "stop": 90.0}
    r = evaluate_watch(entry, StubProvider(df), cfg)
    assert r["status"] == "INVALIDATED"


def test_expired_past_invalidate_by(cfg):
    df = _df(80.0)  # far from trigger and stop, but the deadline has passed
    entry = {
        "symbol": "TEST", "trigger": 100.0, "stop": 70.0,
        "invalidate_by": "2020-01-01",
    }
    r = evaluate_watch(entry, StubProvider(df), cfg)
    assert r["status"] == "EXPIRED"


def test_expired_wins_over_a_crossed_trigger(cfg):
    """Plan 11 review remediation step 24b: the old precedence checked
    `crossed` before `invalidate_by`, so an EXPIRED entry that also
    happened to cross its trigger still fired TRIGGERED (and its desktop
    notification) — a stale watch silently outliving its own cancel-by
    date."""
    df = _df(105.0)  # crosses the 100 trigger...
    entry = {
        "symbol": "TEST", "trigger": 100.0,
        "invalidate_by": "2020-01-01",  # ...but the deadline already passed
    }
    r = evaluate_watch(entry, StubProvider(df), cfg)
    assert r["status"] == "EXPIRED"


def test_invalidated_wins_when_close_satisfies_both_conditions(cfg):
    """An (unusual, but not forbidden) config with `stop` set above
    `trigger` for a cross_above watch creates a close band where both
    `crossed` and `invalidated` are true from the same close -- the old
    precedence checked `crossed` first and would have reported TRIGGERED
    here."""
    df = _df(102.0)  # 100 <= 102 <= 105: both crossed and "invalidated"
    entry = {"symbol": "TEST", "trigger": 100.0, "stop": 105.0}
    r = evaluate_watch(entry, StubProvider(df), cfg)
    assert r["status"] == "INVALIDATED"


def test_watching_default(cfg):
    df = _df(80.0)
    entry = {"symbol": "TEST", "trigger": 100.0, "stop": 70.0}
    r = evaluate_watch(entry, StubProvider(df), cfg)
    assert r["status"] == "WATCHING"


def test_volume_not_confirming_reads_as_approaching(cfg):
    df = _df(105.0)
    entry = {
        "symbol": "TEST", "trigger": 100.0, "volume_multiple": 50.0,
    }  # unreachable volume multiple on flat synthetic volume
    r = evaluate_watch(entry, StubProvider(df), cfg)
    assert r["status"] == "APPROACHING"


def test_evaluate_watchlist_survives_one_bad_entry(cfg):
    df = _df(105.0)

    class FlakyProvider(StubProvider):
        def get_ohlcv(self, symbol, lookback_days):
            if symbol == "BAD":
                raise RuntimeError("no data")
            return self.df

    entries = [
        {"symbol": "TEST", "trigger": 100.0},
        {"symbol": "BAD", "trigger": 100.0},
    ]
    results = evaluate_watchlist(entries, FlakyProvider(df), cfg)
    assert results[0]["status"] == "TRIGGERED"
    assert results[1]["status"] == "ERROR"
