import numpy as np
import pandas as pd
import pytest

from screener.data.provider import MarketDataProvider
from screener.indicators.engine import compute_snapshot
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


def test_swing_position_expires_on_its_own_window_not_the_global_default(cfg):
    """Plan 11 review remediation step 28: `strategies.{momentum,swing}.
    max_hold_days` (monitor.py's `_max_hold_days`, plan 11 step 20) had
    zero test coverage across the 600-test suite. `strategies.swing.
    max_hold_days` is 15 in config.yaml, vs the global
    `targets.holding_days_max` of 30 -- held 20 sessions, a swing position
    must expire (15 < 20) while an otherwise-identical position with no
    recorded strategy (falling back to the global default) must not
    (20 < 30)."""
    bench = make_ohlcv(daily_drift=0.0004, daily_vol=0.008, seed=1)
    df = make_ohlcv(daily_drift=0.0003, daily_vol=0.006, seed=5)
    entry_date = df.index[-21]
    entry_price = float(df["close"].loc[entry_date])

    swing_pos = {
        "symbol": "TEST", "entry_price": entry_price, "entry_date": entry_date,
        "stop_loss": entry_price * 0.7, "target": entry_price * 2.0,
        "strategy": "swing",
    }
    r_swing = evaluate_position(swing_pos, StubProvider(df), bench, cfg)
    assert r_swing["sessions_held"] == 20
    assert r_swing["verdict"] in ("EXIT", "BOOK")
    assert any("expired" in x and "max 15" in x for x in r_swing["reasons"])

    default_pos = dict(swing_pos, strategy=None)
    r_default = evaluate_position(default_pos, StubProvider(df), bench, cfg)
    assert r_default["sessions_held"] == 20
    assert r_default["verdict"] == "HOLD"
    assert not any("expired" in x for x in r_default["reasons"])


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


def test_core_book_short_history_reports_none_trail_stop_not_nan(cfg, bench):
    """Plan 11 review remediation step 15: `snapshot.get("sma150") or 0.0`
    doesn't guard NaN (NaN is truthy), so `max(nan, x)` used to propagate
    NaN into stage_trail_stop for any core-book position on a stock listed
    under ~150 sessions (~7 months) -- and a JSON-serialized NaN crashes
    /api/refresh with a 500. A 120-bar history has no 150-day MA yet."""
    df = make_uptrend(days=120, seed=7)
    close = float(df["close"].iloc[-1])
    pos = _pos(entry_price=close * 0.9, days_ago=60, stop=close * 0.3)
    pos["book"] = "core"
    r = evaluate_position(pos, StubProvider(df), bench, cfg)
    assert r["stage_trail_stop"] is None
    import json

    json.dumps(r)  # must not raise -- None serializes fine, NaN does not


def _stage2_advance_with_pullbacks(seed: int = 11):
    """A ~2-year Stage-2 advance built from 5 rise-then-pullback-to-20EMA
    cycles, followed by a topping tail -- the fixture plan 11 required but
    never got (plan 11 review remediation step 27). The closest prior
    tests used a flat 400-bar fixture with zero EMA touches and evaluated
    only the single final bar; this one has genuine healthy pullbacks and
    is walked forward day by day."""
    rng = np.random.default_rng(seed)
    closes = [100.0]
    for _cycle in range(5):
        for _ in range(65):  # rise leg
            closes.append(closes[-1] * (1 + rng.normal(0.006, 0.004)))
        for _ in range(25):  # pullback leg, toward the 20-EMA
            closes.append(closes[-1] * (1 + rng.normal(-0.004, 0.003)))
    for _ in range(150):  # topping tail
        closes.append(closes[-1] * (1 + rng.normal(0.0002, 0.006)))
    closes = np.array(closes[1:])
    days = len(closes)
    idx = pd.bdate_range(end="2026-07-31", periods=days)
    spread = np.abs(rng.normal(0.004, 0.0015, days))
    df = pd.DataFrame(
        {
            "open": np.concatenate([[closes[0]], closes[:-1]]),
            "high": closes * (1 + spread),
            "low": closes * (1 - spread),
            "close": closes,
            "volume": 1_000_000 * np.exp(rng.normal(0, 0.2, days)),
        },
        index=idx,
    )
    bench = make_ohlcv(daily_drift=0.0004, daily_vol=0.008, seed=1, days=days)
    return df, bench


def test_core_book_stage2_advance_never_exits_until_stage3(cfg):
    """Walk a genuine 2-year Stage-2 advance (5 healthy pullbacks to the
    20-EMA) in 10-day steps: the core book must record zero EXIT verdicts
    for as long as it stays in Stage 2, stopping the walk at the first
    Stage-3 reading (this seed's advance holds Stage 2 through day ~500,
    flipping to Stage 3 by day 509) rather than asserting anything about
    the noisy topping zone beyond it."""
    from screener.stage import classify_stage

    df, bench = _stage2_advance_with_pullbacks()
    entry_date = df.index[0] - pd.tseries.offsets.BDay(1)
    entry_price = float(df["close"].iloc[0]) * 0.5
    stage3_first_seen = None

    for end in range(259, 525, 10):  # 259 -> enough bars for a 150-day MA
        window = df.iloc[: end + 1]
        bench_window = bench.iloc[: end + 1]
        snap = compute_snapshot(window, bench_window, cfg)
        stage = classify_stage(window, snap, cfg)
        if stage is None:
            continue
        if stage["stage"] == 3:
            stage3_first_seen = end
            break
        assert stage["stage"] == 2, f"unexpected stage {stage['stage']} at day {end}"

        pos = {"symbol": "TEST", "entry_price": entry_price, "entry_date": entry_date,
               "stop_loss": entry_price * 0.3, "book": "core"}
        r = evaluate_position(pos, StubProvider(window), bench_window, cfg)
        assert r["verdict"] != "EXIT", f"unexpected EXIT at day {end}"

    assert stage3_first_seen is not None, "fixture never reached Stage 3 -- adjust cycle lengths"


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
