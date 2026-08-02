import pandas as pd
import pytest

from screener.filters.risk import risk_quality_score, risk_vetoes
from screener.filters.trend import ema_alignment, higher_highs_lows, trend_score
from screener.fundamentals.engine import (
    corrected_eps_growth,
    fundamental_score,
    quarterly_earnings_summary,
)
from screener.indicators.engine import compute_snapshot
from screener.scoring.recommender import build_trade_plan, confidence_score
from screener.scoring.scorer import (
    composite_score,
    relative_strength_score,
    volume_score,
)
from tests.conftest import make_ohlcv, make_uptrend


def test_ema_alignment_uptrend_vs_downtrend(cfg, uptrend, downtrend, benchmark):
    up_snap = compute_snapshot(uptrend, benchmark, cfg)
    down_snap = compute_snapshot(downtrend, benchmark, cfg)
    assert ema_alignment(up_snap)[0] is True
    ok, fails = ema_alignment(down_snap)
    assert ok is False and fails


def test_higher_highs_lows(uptrend, downtrend):
    hh, hl = higher_highs_lows(uptrend["close"])
    assert hh and hl
    hh_d, hl_d = higher_highs_lows(downtrend["close"])
    assert not (hh_d and hl_d)


def test_trend_score_ordering(cfg, uptrend, downtrend, benchmark):
    up = trend_score(uptrend, compute_snapshot(uptrend, benchmark, cfg), cfg)[0]
    down = trend_score(downtrend, compute_snapshot(downtrend, benchmark, cfg), cfg)[0]
    assert up > down


def test_trend_score_rewards_squeeze_breakout(cfg, uptrend, benchmark):
    snap = compute_snapshot(uptrend, benchmark, cfg)
    breakout = dict(snap, bb_squeeze=True, bb_percent_b=0.9)
    no_squeeze = dict(snap, bb_squeeze=False, bb_percent_b=0.9)
    s_breakout, reasons = trend_score(uptrend, breakout, cfg)
    s_plain = trend_score(uptrend, no_squeeze, cfg)[0]
    assert s_breakout > s_plain
    assert "breaking out of a recent volatility squeeze" in reasons


def test_parabolic_veto(cfg, benchmark):
    df = make_ohlcv(seed=21)
    # manufacture a vertical 50% move in the last 20 sessions
    df.iloc[-20:, df.columns.get_loc("close")] = df["close"].iloc[-21] * (
        1 + pd.Series(range(1, 21)).values * 0.025
    )
    df["high"] = df[["high", "close"]].max(axis=1)
    df["low"] = df[["low", "close"]].min(axis=1)
    snap = compute_snapshot(df, benchmark, cfg)
    vetoes = risk_vetoes(df, snap, cfg)
    assert any("parabolic" in v or "extended" in v for v in vetoes)


def test_fundamental_score_good_vs_bad(cfg):
    good = {
        "roe": 0.22,
        "debt_to_equity_pct": 20.0,
        "operating_cash_flow": 1e9,
        "eps_growth": 0.15,
        "revenue_growth": 0.12,
        "profit_margin": 0.14,
        "institutional_holding": 0.3,
    }
    bad = {
        "roe": 0.03,
        "debt_to_equity_pct": 180.0,
        "operating_cash_flow": -1e8,
        "eps_growth": -0.2,
        "revenue_growth": -0.1,
        "profit_margin": -0.05,
        "institutional_holding": 0.02,
    }
    g, gp, _ = fundamental_score(good, "Chemicals", cfg)
    b, _, bc = fundamental_score(bad, "Chemicals", cfg)
    assert g > 80 and b < 30 and gp and bc


def test_fundamental_missing_is_neutral(cfg):
    s, _, _ = fundamental_score({}, "Chemicals", cfg)
    assert s == float(cfg.fundamentals.missing_field_score)


def test_financials_skip_debt_check(cfg):
    f = {"debt_to_equity_pct": 700.0}
    s_fin, _, concerns = fundamental_score(f, "Financial Services", cfg)
    _, _, concerns_nonfin = fundamental_score(f, "Chemicals", cfg)
    assert not concerns and concerns_nonfin


def test_quarterly_earnings_summary_yoy():
    qf = {
        "Total Revenue": {"2026-06-30": 1200.0, "2025-06-30": 1000.0},
        "Net Income": {"2026-06-30": 200.0, "2025-06-30": 150.0},
        "Diluted EPS": {"2026-06-30": 2.75, "2025-06-30": 1.0},
    }
    qr = quarterly_earnings_summary(qf)
    assert qr["revenue_yoy_pct"] == 20.0
    assert qr["eps_yoy_pct"] == 175.0
    assert "up" in qr["summary"]


def test_quarterly_earnings_summary_none_when_no_data():
    assert quarterly_earnings_summary(None) is None
    assert quarterly_earnings_summary({}) is None


def test_corrected_eps_growth_overrides_when_available():
    fund = {"eps_growth": 0.02, "pe": 18.0}
    qr = {"eps_yoy_pct": 175.0}
    out = corrected_eps_growth(fund, qr)
    assert out["eps_growth"] == 1.75
    assert out["pe"] == 18.0
    assert fund["eps_growth"] == 0.02  # original left untouched


def test_corrected_eps_growth_unchanged_without_quarterly_data():
    fund = {"eps_growth": 0.02}
    assert corrected_eps_growth(fund, None) is fund
    assert corrected_eps_growth(fund, {"eps_yoy_pct": None}) is fund


def test_composite_deterministic_and_ordered(cfg, uptrend, downtrend, benchmark):
    up_snap = compute_snapshot(uptrend, benchmark, cfg)
    down_snap = compute_snapshot(downtrend, benchmark, cfg)
    s1 = composite_score(uptrend, up_snap, {}, "", cfg)
    s2 = composite_score(uptrend, up_snap, {}, "", cfg)
    sd = composite_score(downtrend, down_snap, {}, "", cfg)
    assert s1 == s2  # reproducible
    assert s1["total"] > sd["total"]  # uptrend outranks downtrend
    assert 0 <= s1["total"] <= 100


def test_trade_plan_geometry(cfg, uptrend, benchmark):
    snap = compute_snapshot(uptrend, benchmark, cfg)
    plan = build_trade_plan(uptrend, snap, cfg)
    assert (
        plan["stop_loss"] < plan["current_price"] < plan["target_1"] <= plan["target_2"]
    )
    assert 5.0 <= plan["expected_upside_pct"] <= 10.0
    assert plan["risk_pct"] > 0
    assert plan["buy_zone"][0] < plan["buy_zone"][1]


def test_confidence_bounds(cfg, uptrend, benchmark):
    snap = compute_snapshot(uptrend, benchmark, cfg)
    score = composite_score(uptrend, snap, {}, "", cfg)
    plan = build_trade_plan(uptrend, snap, cfg)
    conf = confidence_score(score, snap, plan)
    assert 0 <= conf <= 100


def test_risk_quality_prefers_calm(cfg, benchmark):
    calm = make_uptrend(seed=31)
    wild = make_ohlcv(daily_drift=0.002, daily_vol=0.035, seed=31)
    calm_s = risk_quality_score(calm, compute_snapshot(calm, benchmark, cfg), cfg)[0]
    wild_s = risk_quality_score(wild, compute_snapshot(wild, benchmark, cfg), cfg)[0]
    assert calm_s > wild_s


def test_volume_score_rewards_above_vwap_over_below(cfg, benchmark):
    df = make_ohlcv(seed=31)
    snap = compute_snapshot(df, benchmark, cfg)
    close = snap["close"]

    above = dict(
        snap,
        vwap=close - 1,
        vwap_upper1=close - 0.5,
        vwap_upper2=close + 1,
        vwap_lower1=close - 2,
        vwap_lower2=close - 3,
    )
    stretched = dict(
        snap,
        vwap=close - 5,
        vwap_upper1=close - 3,
        vwap_upper2=close - 1,
        vwap_lower1=close - 7,
        vwap_lower2=close - 9,
    )
    below = dict(
        snap,
        vwap=close + 1,
        vwap_upper1=close + 2,
        vwap_upper2=close + 3,
        vwap_lower1=close + 0.5,
        vwap_lower2=close - 1,
    )

    s_above = volume_score(df, above, cfg)[0]
    s_stretched = volume_score(df, stretched, cfg)[0]
    s_below = volume_score(df, below, cfg)[0]
    assert s_above > s_stretched > s_below


def test_volume_score_delivery_pct_no_op_when_absent(cfg, benchmark):
    """delivery_pct omitted (the default: no provider supplies it) must
    reproduce the exact pre-existing score — no regression for the common
    case where the nse provider is disabled."""
    df = make_ohlcv(seed=31)
    snap = compute_snapshot(df, benchmark, cfg)
    score_omitted, reasons_omitted = volume_score(df, snap, cfg)
    score_none, reasons_none = volume_score(df, snap, cfg, None)
    assert score_omitted == pytest.approx(score_none)
    assert reasons_omitted == reasons_none


def test_volume_score_rewards_high_delivery_over_low(cfg, benchmark):
    df = make_ohlcv(seed=31)
    snap = compute_snapshot(df, benchmark, cfg)
    s_high, r_high = volume_score(df, snap, cfg, 75.0)
    s_mid, _ = volume_score(df, snap, cfg, 45.0)
    s_low, r_low = volume_score(df, snap, cfg, 15.0)
    assert s_high > s_mid > s_low
    assert any("delivery" in r for r in r_high)
    assert any("delivery" in r for r in r_low)


def test_relative_strength_score_percentile_rank_against_universe(cfg):
    """IBD-style RS percentile: 4 of the 5 universe values (-5, 0, 5, 10) are
    <= 10, so RS=10 lands at the 80th percentile — deterministic, hand-checked
    math, not a vague "score increased" assertion."""
    universe = [-5.0, 0.0, 5.0, 10.0, 20.0]
    snap = {"rs_21d": 10.0, "rs_63d": 10.0}
    score, reasons = relative_strength_score(
        snap, cfg, universe_rs_values={21: universe, 63: universe}
    )
    assert score == pytest.approx(80.0)
    assert any("percentile" in r for r in reasons)


def test_relative_strength_score_backward_compatible_without_universe(cfg):
    """universe_rs_values omitted (or None) must reproduce the pre-existing
    fixed clamp-curve formula exactly, for both callers that never opt in
    (recoanalyzer) and small ad-hoc scans below the percentile-rank
    universe-size threshold."""
    from screener.core.utils import clamp

    for rs in (-20.0, -10.0, -5.0, -1.0, 0.0, 1.0, 5.0, 10.0, 20.0, 40.0):
        expected = clamp(60 + rs * (6 if rs <= 0 else 4))
        snap = {"rs_21d": rs, "rs_63d": rs}
        score_omitted, _ = relative_strength_score(snap, cfg)
        score_none, _ = relative_strength_score(snap, cfg, None, None)
        assert score_omitted == pytest.approx(expected)
        assert score_none == pytest.approx(expected)
