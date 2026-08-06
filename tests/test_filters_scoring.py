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


def test_risk_vetoes_pledge_veto_names_level_and_as_of(cfg, uptrend, benchmark):
    """Plan 11 review remediation step 22e/decision 5: before this,
    filters/risk.py::risk_vetoes never consulted shareholding.csv at all
    -- the pledge veto reached only the Reco Analyzer, so a 40%-pledged
    promoter stock could still be a top momentum pick. `shareholding_row`
    is optional and defaults to None, so every existing call site is
    unaffected unless it opts in."""
    snap = compute_snapshot(uptrend, benchmark, cfg)
    row = {"promoter_pct": 60.0, "pledged_pct": 40.0, "as_of": "2026-06-30"}
    vetoes = risk_vetoes(uptrend, snap, cfg, shareholding_row=row)
    pledge_reasons = [v for v in vetoes if "pledge" in v]
    assert len(pledge_reasons) == 1
    assert "40%" in pledge_reasons[0]
    assert "2026-06-30" in pledge_reasons[0]


def test_risk_vetoes_no_pledge_veto_when_below_threshold_or_absent(cfg, uptrend, benchmark):
    snap = compute_snapshot(uptrend, benchmark, cfg)
    low_row = {"promoter_pct": 60.0, "pledged_pct": 5.0, "as_of": "2026-06-30"}
    assert not [v for v in risk_vetoes(uptrend, snap, cfg, shareholding_row=low_row) if "pledge" in v]
    assert not [v for v in risk_vetoes(uptrend, snap, cfg, shareholding_row=None) if "pledge" in v]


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


def test_low_institutional_holding_scores_below_neutral(cfg):
    """Regression: institutional_holding's check used fail_zero=False, so
    it could only score 100 (>=15%) or 50 (neutral) — never fail, a free
    upward bias regardless of how low the actual holding was."""
    neutral = float(cfg.fundamentals.missing_field_score)
    fund = {"institutional_holding": 0.02}
    score, _pos, concerns = fundamental_score(fund, "Chemicals", cfg)
    assert score < neutral
    assert any("institutional holding" in c for c in concerns)


def test_fundamental_missing_is_neutral(cfg):
    s, _, _ = fundamental_score({}, "Chemicals", cfg)
    assert s == float(cfg.fundamentals.missing_field_score)


def test_financials_skip_debt_check(cfg):
    f = {"debt_to_equity_pct": 700.0}
    s_fin, _, concerns = fundamental_score(f, "Financial Services", cfg)
    _, _, concerns_nonfin = fundamental_score(f, "Chemicals", cfg)
    assert not concerns and concerns_nonfin


def test_bank_industry_uses_sector_relative_roe_threshold(cfg):
    """Plan 11 step 30: a genuinely threshold-crossing case, not just "it
    runs" — 13% ROE scores neutral (doesn't clear) the generic 15% bar but
    scores full marks against the bank-specific 12% bar."""
    fund = {"roe": 0.13}
    score_generic, pos_generic, _ = fundamental_score(fund, "Chemicals", cfg)
    score_bank, pos_bank, _ = fundamental_score(fund, "Financial Services", cfg)
    assert not any("ROE" in p for p in pos_generic)
    assert any("ROE 13%" in p for p in pos_bank)
    assert score_bank > score_generic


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


def test_quarterly_earnings_summary_prefers_total_revenue_over_decoy():
    """Plan 11 review remediation step 13: this find_row closure shares
    derived.py's needle-precedence bug per its own docstring ("copied
    from" there) -- a decoy cost-of-revenue row must not win over the real
    Total Revenue row."""
    qf = {
        "Reconciled Cost Of Revenue": {"2026-06-30": 9999.0, "2025-06-30": 9999.0},
        "Total Revenue": {"2026-06-30": 1200.0, "2025-06-30": 1000.0},
        "Net Income": {"2026-06-30": 200.0, "2025-06-30": 150.0},
    }
    qr = quarterly_earnings_summary(qf)
    assert qr["revenue_yoy_pct"] == 20.0


def test_quarterly_earnings_summary_labels_qoq_fallback_explicitly(cfg):
    """Plan 11 step 33: when no true year-ago comparable quarter exists,
    the QoQ fallback must be labelled "qoq", never silently presented as
    "yoy" — the prior silent-mislabel bug this replaces."""
    qf = {
        # Only two quarters, both within the same year — no true
        # year-ago (same month, year-1) comparable exists.
        "Total Revenue": {"2026-06-30": 1100.0, "2026-03-31": 1000.0},
        "Net Income": {"2026-06-30": 210.0, "2026-03-31": 200.0},
    }
    qr = quarterly_earnings_summary(qf)
    assert qr["revenue_basis"] == "qoq"
    assert qr["profit_basis"] == "qoq"
    assert qr["revenue_yoy_pct"] == 10.0
    assert "prior quarter" in qr["summary"]
    assert "a year ago" not in qr["summary"]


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


def test_earnings_surprise_flags_a_miss_vs_trailing_trend():
    """Plan 11 step 33: a steady 4-quarter uptrend followed by a sharp
    drop must read as a large negative surprise vs. the trend
    extrapolation — a self-referential baseline, not street consensus."""
    from screener.fundamentals.engine import earnings_surprise

    qf = {
        "Net Income": {
            "2025-06-30": 100.0,
            "2025-09-30": 110.0,
            "2025-12-31": 120.0,
            "2026-03-31": 130.0,
            "2026-06-30": 60.0,  # sharp miss vs. the steady +10/quarter trend
        }
    }
    out = earnings_surprise(qf)
    assert out is not None
    assert out["actual"] == 60.0
    assert out["expected_from_trend"] == pytest.approx(140.0, abs=0.01)
    assert out["surprise_pct"] < -50
    assert "self-referential" in out["basis"]


def test_earnings_surprise_none_with_thin_history():
    from screener.fundamentals.engine import earnings_surprise

    assert earnings_surprise(None) is None
    assert earnings_surprise({"Net Income": {"2026-06-30": 100.0}}) is None


def test_price_reaction_measures_1d_and_5d_after_results():
    from screener.fundamentals.engine import price_reaction

    idx = pd.bdate_range("2026-06-01", periods=20)
    closes = [100.0] * 10 + [90.0, 88.0, 87.0, 86.0, 85.0] + [85.0] * 5
    df = pd.DataFrame({"close": closes}, index=idx)
    results_date = str(idx[10].date())  # the day closes drop to 90
    out = price_reaction(df, results_date)
    assert out["reaction_1d_pct"] == pytest.approx((90.0 / 100.0 - 1) * 100, abs=0.01)
    assert out["reaction_5d_pct"] == pytest.approx((85.0 / 100.0 - 1) * 100, abs=0.01)


def test_price_reaction_none_when_date_not_covered():
    from screener.fundamentals.engine import price_reaction

    idx = pd.bdate_range("2026-06-01", periods=5)
    df = pd.DataFrame({"close": [100.0] * 5}, index=idx)
    # date after the last bar in df -> no session to react on
    assert price_reaction(df, "2030-01-01") is None
    # date before the first bar in df -> no PRIOR session to measure from
    assert price_reaction(df, "2020-01-01") is None


def test_composite_deterministic_and_ordered(cfg, uptrend, downtrend, benchmark):
    up_snap = compute_snapshot(uptrend, benchmark, cfg)
    down_snap = compute_snapshot(downtrend, benchmark, cfg)
    s1 = composite_score(uptrend, up_snap, {}, "", cfg)
    s2 = composite_score(uptrend, up_snap, {}, "", cfg)
    sd = composite_score(downtrend, down_snap, {}, "", cfg)
    assert s1 == s2  # reproducible
    assert s1["total"] > sd["total"]  # uptrend outranks downtrend
    assert 0 <= s1["total"] <= 100


def test_composite_score_redistributes_weight_when_fundamentals_unavailable(
    cfg, uptrend, benchmark
):
    """Regression: fund={} (backtest/calibration simulations -- point-in-time
    fundamentals aren't fetchable from free sources) used to silently plug
    a constant neutral value in at full configured weight, landing the
    total on a different scale than a live scan's real-fundamentals score.
    Its weight must instead redistribute pro-rata to the other components."""
    snap = compute_snapshot(uptrend, benchmark, cfg)
    fund = {
        "pe": 18.0, "roe": 0.18, "profit_margin": 0.12,
        "operating_cash_flow": 1e9, "eps_growth": 0.08, "revenue_growth": 0.07,
        "debt_to_equity_pct": 30.0, "institutional_holding": 0.25,
    }
    with_fund = composite_score(uptrend, snap, fund, "", cfg)
    without_fund = composite_score(uptrend, snap, {}, "", cfg)

    assert with_fund["fundamentals_available"] is True
    assert without_fund["fundamentals_available"] is False
    assert without_fund["weights"]["fundamentals"] == 0.0
    assert without_fund["factor_contributions"]["fundamentals"] == 0.0
    assert sum(without_fund["weights"].values()) == pytest.approx(1.0)

    w = cfg.scoring.weights
    other = ["trend", "momentum", "volume", "relative_strength", "risk"]
    remaining = sum(float(w[k]) for k in other)
    for k in other:
        expected = float(w[k]) + float(w[k]) / remaining * float(w.fundamentals)
        assert without_fund["weights"][k] == pytest.approx(expected)


def test_composite_score_backtest_and_calibrate_agree_when_both_omit_fundamentals(
    cfg, uptrend, benchmark
):
    """Plan 11 review remediation step 26: the old version hand-constructed
    three calls with byte-identical arguments (`None, None, None` vs
    `universe_rs_values=None` vs all-omitted) and asserted they matched --
    an f(x)==f(x)==f(x) tautology that can never fail. `backtest/engine.py`
    and `calibration.py` both call `composite_score` with `fund={}`,
    `industry=""` and no sector/delivery data, by design (fundamentals
    genuinely aren't available in either replay) -- they must agree with
    each other on the SAME window. `momentum.py`'s real scan call, by
    contrast, DOES pass real fund/industry/sector data when available, so
    it must diverge once that data is non-trivial -- proving the richer
    scan-path inputs actually reach the scorer, not just that the pure
    function is deterministic."""
    snap = compute_snapshot(uptrend, benchmark, cfg)

    # Verbatim degenerate call shape both backtest/engine.py:211 and
    # calibration.py:75 use.
    backtest_style = composite_score(uptrend, snap, {}, "", cfg, universe_rs_values=None)
    calibrate_style = composite_score(uptrend, snap, {}, "", cfg)
    assert backtest_style == calibrate_style

    # momentum.py's real scan call shape (strategies/momentum.py:82-90),
    # with genuinely present fundamentals/industry/sector data -- must
    # move the score away from the degenerate calls above.
    scan_style = composite_score(
        uptrend, snap,
        {"pe": 18.0, "roe": 0.18, "profit_margin": 0.12, "operating_cash_flow": 1e9,
         "eps_growth": 0.08, "revenue_growth": 0.07, "debt_to_equity_pct": 30.0,
         "institutional_holding": 0.25},
        "Information Technology", cfg, sector_rs_pct=5.0,
    )
    assert scan_style != calibrate_style


def test_trade_plan_geometry(cfg, uptrend, benchmark):
    snap = compute_snapshot(uptrend, benchmark, cfg)
    plan = build_trade_plan(uptrend, snap, cfg)
    assert (
        plan["stop_loss"] < plan["current_price"] < plan["target_1"] <= plan["target_2"]
    )
    assert 5.0 <= plan["expected_upside_pct"] <= 10.0
    assert plan["risk_pct"] > 0
    assert plan["buy_zone"][0] < plan["buy_zone"][1]


def test_trade_plan_entry_is_buy_stop_trigger_when_not_yet_broken_out(cfg, benchmark):
    """Plan 11 step 21 acceptance: when price hasn't cleared the breakout
    level yet, the plan's real entry is a buy-stop AT that level (not
    today's close), and R:R is computed off the trigger price."""
    df = make_uptrend(seed=7).copy()
    high20 = float(df["high"].tail(20).max())
    new_close = high20 * 0.95
    df.iloc[-1, df.columns.get_loc("close")] = new_close
    df.iloc[-1, df.columns.get_loc("low")] = min(float(df["low"].iloc[-1]), new_close)
    snap = compute_snapshot(df, benchmark, cfg)
    plan = build_trade_plan(df, snap, cfg)

    assert plan["already_triggered"] is False
    assert plan["entry"] == plan["breakout_confirmation"]
    assert "trigger_valid_until" in plan
    expected_risk_pct = round((plan["entry"] - plan["stop_loss"]) / plan["entry"] * 100, 2)
    assert plan["risk_pct"] == expected_risk_pct
    assert plan["risk_pct"] != round((plan["current_price"] - plan["stop_loss"]) / plan["current_price"] * 100, 2)


def test_trade_plan_entry_is_immediate_once_already_broken_out(cfg, uptrend, benchmark):
    """Plan 11 review remediation step 26: the whole body used to be
    wrapped in `if snap["close"] >= plan["breakout_confirmation"]:`, which
    is False for the deterministic `uptrend` fixture -- zero assertions
    ever executed. `uptrend` is a seeded, deterministic fixture whose
    close IS its own 20-day high (it's a smooth, continuous grind with no
    pullback for the breakout level to sit above), so this is asserted
    unconditionally rather than gated behind a condition that can silently
    stop testing anything."""
    snap = compute_snapshot(uptrend, benchmark, cfg)
    plan = build_trade_plan(uptrend, snap, cfg)
    # breakout_confirmation is rounded for display; already_triggered is
    # computed from the unrounded close/20-day-high, so compare with a
    # tolerance covering that rounding rather than the rounded field itself.
    assert snap["close"] >= plan["breakout_confirmation"] - 0.01
    assert plan["already_triggered"] is True
    assert plan["entry"] == plan["current_price"]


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


def test_volume_score_rewards_rising_delivery_trend_over_falling(cfg, benchmark):
    """Plan 11 step 34: delivery % is now a 5d/20d TREND, not just a
    single day's reading — additive to (not a replacement for) the level
    check above."""
    df = make_ohlcv(seed=31)
    snap = compute_snapshot(df, benchmark, cfg)
    s_rising, r_rising = volume_score(df, snap, cfg, delivery_trend="rising")
    s_flat, _ = volume_score(df, snap, cfg, delivery_trend="flat")
    s_falling, r_falling = volume_score(df, snap, cfg, delivery_trend="falling")
    assert s_rising > s_flat > s_falling
    assert any("delivery" in r for r in r_rising)
    assert any("delivery" in r for r in r_falling)


def test_volume_score_delivery_trend_none_is_no_op(cfg, benchmark):
    df = make_ohlcv(seed=31)
    snap = compute_snapshot(df, benchmark, cfg)
    score_omitted, reasons_omitted = volume_score(df, snap, cfg)
    score_flat, reasons_flat = volume_score(df, snap, cfg, delivery_trend="flat")
    assert score_omitted == pytest.approx(score_flat)
    assert reasons_omitted == reasons_flat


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
