"""Plan-11 review remediation step 14: `build_trade_plan` must derive the
stop floor, resistance-distance upside, and entry zone from ONE basis --
`entry` (the buy-stop trigger when a breakout hasn't confirmed yet, else
today's close) -- not `close`. The old close-basis made
`target_2 = entry * high_52w / close`, mathematically guaranteed ABOVE the
very resistance level supposed to cap it, whenever entry > close.

Real OHLCV fixtures in this repo's healthy-uptrend family are, by
construction, already trading at/near their own 52-week high (that's what
makes them qualify as momentum candidates in the first place) --
resistance_dist_pct comes out negative or near-zero, which takes the
"open sky" branch (no resistance cap at all, by design) rather than the
resistance branch this step targets. To exercise the resistance branch
deterministically, these tests take a real snapshot from a genuine
pending-breakout fixture and then override just `high_52w` to a known
multiple of the (already-computed) entry price -- everything else
(atr, stop inputs, zigzag pivot) stays the real, organically-computed
value.
"""
from __future__ import annotations

from screener.indicators.engine import compute_snapshot
from screener.scoring.recommender import build_trade_plan
from tests.conftest import make_ohlcv, make_uptrend

# rounding both target_2 and high_52w to 2dp before comparing can make a
# genuinely-capped target_2 print as up to ~0.01 above an unrounded
# high_52w -- this tolerance absorbs that, not a real violation.
_ROUNDING_TOL = 0.01


def _pending_breakout_snapshot(cfg, high_52w_multiple: float | None = None):
    """A real pending-breakout fixture (entry = 20-day high, above today's
    close) with a real computed snapshot. If `high_52w_multiple` is given,
    overrides just `snap["high_52w"]` to `entry * high_52w_multiple` --
    every other field (atr, close, etc.) stays organic."""
    bench = make_ohlcv(daily_drift=0.0005, daily_vol=0.008, seed=1)
    df = make_uptrend(seed=7).copy()
    high20 = float(df["high"].tail(20).max())
    new_close = high20 * 0.95
    df.iloc[-1, df.columns.get_loc("close")] = new_close
    df.iloc[-1, df.columns.get_loc("low")] = min(float(df["low"].iloc[-1]), new_close)
    snap = compute_snapshot(df, bench, cfg)
    if high_52w_multiple is not None:
        snap = dict(snap)
        snap["high_52w"] = high20 * high_52w_multiple
    return df, snap, high20


def test_pending_breakout_target2_capped_at_high_52w_on_the_resistance_branch(cfg):
    """5% overhead resistance, comfortably inside the ATR-projection ceiling
    (~12% for this fixture) so the resistance branch actually binds."""
    df, snap, entry = _pending_breakout_snapshot(cfg, high_52w_multiple=1.05)
    plan = build_trade_plan(df, snap, cfg)
    assert plan["already_triggered"] is False
    assert plan["entry"] == round(entry, 2)
    resistance_dist_pct = (snap["high_52w"] / entry - 1) * 100
    assert resistance_dist_pct >= 1.0  # resistance branch, not open-sky
    assert plan["target_2"] <= snap["high_52w"] + _ROUNDING_TOL


def test_pending_breakout_buy_zone_contains_entry(cfg):
    df, snap, entry = _pending_breakout_snapshot(cfg, high_52w_multiple=1.05)
    plan = build_trade_plan(df, snap, cfg)
    lo, hi = plan["buy_zone"]
    assert lo <= plan["entry"] <= hi


def test_pending_breakout_risk_pct_floor_measured_from_entry(cfg):
    df, snap, entry = _pending_breakout_snapshot(cfg, high_52w_multiple=1.05)
    plan = build_trade_plan(df, snap, cfg)
    min_stop_floor_pct = float(cfg.risk.min_stop_floor_pct) if cfg.get("risk") else 3.0
    assert plan["risk_pct"] >= min_stop_floor_pct - 1e-6
    assert plan["entry"] > plan["current_price"]  # basis actually differs here
    assert plan["risk_pct"] == round(
        (plan["entry"] - plan["stop_loss"]) / plan["entry"] * 100, 2
    )


def test_resistance_distance_branch_boundary_stays_internally_consistent(cfg):
    """Caveat: two prior re-baselines sat on knife-edge branch cutoffs in
    this exact code path (resistance_dist_pct's `< 1.0` open-sky cutoff).
    Sweep high_52w across that boundary (relative to entry) and assert the
    plan never breaks its own invariants on either side -- below 1.0 the
    resistance cap deliberately does NOT apply (open sky), at/above it
    does."""
    for multiple in (0.995, 1.000, 1.005, 1.008, 1.010, 1.012, 1.05):
        df, snap, entry = _pending_breakout_snapshot(cfg, high_52w_multiple=multiple)
        plan = build_trade_plan(df, snap, cfg)
        assert plan["stop_loss"] < plan["entry"]
        assert plan["target_1"] <= plan["target_2"]
        assert plan["buy_zone"][0] <= plan["entry"] <= plan["buy_zone"][1]
        resistance_dist_pct = (snap["high_52w"] / entry - 1) * 100
        if resistance_dist_pct >= 1.0:
            assert plan["target_2"] <= snap["high_52w"] + _ROUNDING_TOL
