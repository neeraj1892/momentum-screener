import pandas as pd
import pytest

from screener.data.provider import MarketDataProvider
from screener.monitor import evaluate_position, load_positions
from tests.conftest import (
    make_downtrend,
    make_healthy_pullback,
    make_ohlcv,
    make_topping,
    make_uptrend,
)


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


def test_target_reached_is_book_half(cfg, bench):
    """Step 20: T1 reached for the first time (no partials recorded yet)
    books half and trails the remainder, rather than a full BOOK exit."""
    df = make_uptrend(seed=7)
    close = float(df["close"].iloc[-1])
    pos = _pos(entry_price=close * 0.90, stop=close * 0.5, target=close * 0.95)
    r = evaluate_position(pos, StubProvider(df), bench, cfg)
    assert r["verdict"] == "BOOK HALF"


def test_target_reached_with_partial_already_booked_is_hold_and_trails(cfg, bench):
    """Once a partial exists, a subsequent target-still-reached read trails
    the remainder instead of repeating BOOK HALF."""
    df = make_uptrend(seed=7)
    close = float(df["close"].iloc[-1])
    pos = _pos(entry_price=close * 0.90, stop=close * 0.5, target=close * 0.95)
    pos["partials"] = [{"type": "t1", "qty_pct": 50}]
    r = evaluate_position(pos, StubProvider(df), bench, cfg)
    assert r["verdict"] == "HOLD"
    assert any("trail" in x for x in r["reasons"])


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


def test_healthy_pullback_holds_with_trail_never_exit(cfg, bench):
    """Plan 11 step 20 acceptance: a bar the narrative engine's own
    correction classifier calls a 'Healthy Pullback' must never be forced
    to EXIT by monitor.py's structural-break check, even though it closes
    below the 50-EMA (the old, too-broad EMA-alignment rule would have
    called this 'trend structure broken')."""
    df = make_healthy_pullback()
    close = float(df["close"].iloc[-1])
    # small, recent gain (R well below 1) so no other verdict pre-empts HOLD
    pos = _pos(entry_price=close * 0.99, days_ago=3, stop=close * 0.85,
               target=close * 1.5)
    r = evaluate_position(pos, StubProvider(df), bench, cfg)
    assert r["verdict"] == "HOLD"
    assert any("Healthy Pullback" in x or "healthy" in x.lower() for x in r["reasons"])
    assert any("trail" in x for x in r["reasons"])


def test_plus_1r_moves_stop_to_entry(cfg, bench):
    df = make_ohlcv(days=400, daily_drift=0.0007, daily_vol=0.010, seed=2)
    close = float(df["close"].iloc[-1])
    entry = close * 0.85
    stop = close * 0.80
    pos = _pos(entry_price=entry, days_ago=10, stop=stop, target=close * 3)
    r = evaluate_position(pos, StubProvider(df), bench, cfg)
    assert r["verdict"] == "MOVE STOP TO ENTRY"
    assert r["r_multiple"] is not None and r["r_multiple"] >= 1.0


def test_r_multiple_and_mfe_mae_reported(cfg, bench):
    df = make_uptrend(seed=7)
    close = float(df["close"].iloc[-1])
    pos = _pos(entry_price=close * 0.98, stop=close * 0.90, target=close * 1.10)
    r = evaluate_position(pos, StubProvider(df), bench, cfg)
    assert "r_multiple" in r and "mfe_pct" in r and "mae_pct" in r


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


# --------------------------------------------- two books (plan 11 step 25/26) ---

def test_load_positions_book_defaults_to_trading_for_old_format(tmp_path):
    """Backward compatibility: a pre-Phase-3 positions.yaml with no `book`
    key (and no `qty`, matching a genuinely old-format file) must still
    load, with an implicit book="trading" — the R-based momentum ladder
    unchanged for every position that predates the two-book split."""
    f = tmp_path / "positions.yaml"
    f.write_text("""
positions:
  - symbol: INFY
    entry_price: 1500
    entry_date: 2026-06-01
    stop_loss: 1400
    target: 1700
""")
    ps = load_positions(f)
    assert ps[0]["book"] == "trading"


def test_core_book_never_time_expired_or_ladder_exit(cfg, bench):
    """Step 25 acceptance: a core-book position held far longer than any
    trading-book holding-period clock, in a healthy Stage 2 advance, must
    never receive an EXIT/BOOK verdict from the 30-day-style clock or the
    momentum ladder — it goes through stage_trail (step 26) instead."""
    df = make_uptrend(seed=7)
    close = float(df["close"].iloc[-1])
    pos = _pos(entry_price=close * 0.5, days_ago=299, stop=close * 0.3)
    pos["book"] = "core"
    r = evaluate_position(pos, StubProvider(df), bench, cfg)
    assert r["book"] == "core"
    assert r["verdict"] not in ("EXIT", "BOOK")
    assert "sessions_remaining" not in r  # never touched the trading ladder
    assert r["sessions_held"] > int(cfg.targets.holding_days_max)
    assert "months_held" in r


def test_core_book_downtrend_is_exit(cfg, bench):
    """EXIT for the core book fires only on a weekly close below the
    150-day MA or a Stage 4 classification — a clean downtrend fixture
    satisfies both."""
    df = make_downtrend(seed=9)
    close = float(df["close"].iloc[-1])
    pos = _pos(entry_price=close * 1.2, days_ago=50, stop=close * 0.3)
    pos["book"] = "core"
    r = evaluate_position(pos, StubProvider(df), bench, cfg)
    assert r["verdict"] == "EXIT"


def test_core_book_stage2_hold_reports_stage_trail_stop(cfg, bench):
    df = make_uptrend(seed=7)
    close = float(df["close"].iloc[-1])
    pos = _pos(entry_price=close * 0.5, days_ago=100, stop=close * 0.3)
    pos["book"] = "core"
    r = evaluate_position(pos, StubProvider(df), bench, cfg)
    assert r["verdict"] == "HOLD"
    assert r["stage"] == 2
    assert "stage_trail_stop" in r


def test_core_book_stage3_with_distribution_is_reduce(cfg, bench):
    """Stage 3 (topping) combined with distribution evidence -> REDUCE, not
    EXIT — the core book trims into weakness rather than exiting on the
    first sign of topping."""
    df = make_topping(seed=1)
    tail = df.tail(26)
    chg = tail["close"].pct_change()
    down_idx = tail.index[chg < -0.002]
    df.loc[down_idx, "volume"] *= 6  # force distribution-day evidence
    close = float(df["close"].iloc[-1])
    pos = _pos(entry_price=close * 0.8, days_ago=200, stop=close * 0.3)
    pos["book"] = "core"
    r = evaluate_position(pos, StubProvider(df), bench, cfg)
    assert r["verdict"] == "REDUCE"
    assert r["stage"] == 3
