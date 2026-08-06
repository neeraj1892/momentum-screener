"""Tests for the institutional-review Immediate roadmap changes."""

import numpy as np
import pandas as pd
import pytest

from screener.config import load_config
from screener.core.dataquality import check_ohlcv
from screener.core.outcomes import walk_levels
from screener.earnings import earnings_within, flag_pick, load_earnings
from screener.regime import assess_regime
from screener.scoring.plan import assemble_plan
from tests.conftest import (
    make_bear_benchmark,
    make_bull_benchmark,
    make_ohlcv,
    make_uptrend,
)

# ------------------------------------------------------- one regime engine ---


def test_assess_regime_is_a_mapper_over_the_7class_engine(cfg):
    r = assess_regime(make_bull_benchmark(), cfg)
    assert r["label"] == "bull" and "trend_regime" in r and "vol_regime" in r
    assert r["trend_regime"] in ("Strong Bull", "Bull")
    b = assess_regime(make_bear_benchmark(), cfg)
    assert b["label"] == "bear" and b["mode"] == "value"
    c = assess_regime(make_bull_benchmark(), cfg, breadth_pct=25.0)
    assert c["label"] == "caution"  # downgraded one notch


# ------------------------------------------------------------ plan builder ---


def test_assemble_plan_schema_and_honesty(uptrend):
    plan = assemble_plan(
        uptrend,
        current_price=100.0,
        stop=96.0,
        raw_upside=3.0,
        band_min=5.0,
        band_max=10.0,
        hold_min=20,
        hold_max=30,
        buy_zone=(99.0, 101.0),
        entry=100.5,
        entry_type="test",
    )
    assert plan["upside_below_band"] is True
    assert plan["expected_upside_pct"] == 3.0  # never lifted to 5
    assert plan["target_2"] == round(100.5 * 1.03, 2)
    assert plan["entry"] == 100.5 and plan["entry_type"] == "test"
    assert plan["exit_window"][0] < plan["exit_window"][1]
    capped = assemble_plan(
        uptrend,
        current_price=100.0,
        stop=96.0,
        raw_upside=14.0,
        band_min=5.0,
        band_max=10.0,
        hold_min=20,
        hold_max=30,
        buy_zone=(99, 101),
    )
    assert capped["expected_upside_pct"] == 10.0
    assert "entry" not in capped


# --------------------------------------------------------- outcome walker ---


def test_walk_levels_pessimistic_and_t1_tracking():
    idx = pd.bdate_range("2026-06-01", periods=3)
    df = pd.DataFrame(
        {
            "open": 100.0,
            "high": [101, 106, 111],
            "low": [99, 95, 99],
            "close": 100.0,
            "volume": 1e6,
        },
        index=idx,
    )
    # bar 2 crosses both stop (95) and target — stop wins (pessimistic)
    r = walk_levels(df, stop=96.0, t1=105.0, t2=105.0)
    assert r["status"] == "stop" and r["exit_date"] == "2026-06-02"
    # without a stop, T1 then T2
    r2 = walk_levels(df, stop=None, t1=105.0, t2=110.0)
    assert r2["status"] == "t2" and r2["t1_date"] == "2026-06-02"
    assert r2["exit_date"] == "2026-06-03"


# ------------------------------------------------------- data quality gate ---


def test_dataquality_clean_and_dirty():
    clean = make_uptrend()
    assert check_ohlcv(clean) == []
    dirty = clean.copy()
    dirty.iloc[-5, dirty.columns.get_loc("close")] = float("nan")
    assert any("missing closes" in p for p in check_ohlcv(dirty))
    gapped = clean.drop(clean.index[100:140])
    assert any("gap" in p for p in check_ohlcv(gapped))
    wild = clean.copy()
    wild.iloc[-3, wild.columns.get_loc("close")] = wild["close"].iloc[-4] * 1.9
    assert any(">40%" in p for p in check_ohlcv(wild))


def test_platform_excludes_bad_data(cfg):
    from screener.platform import QuantPlatform
    from tests.test_platform import SYMS, StubProvider

    stub = StubProvider()
    bad = stub.data["RELIANCE"].copy()
    bad.iloc[-10, bad.columns.get_loc("close")] = float("nan")
    stub.data["RELIANCE"] = bad
    cfg2 = load_config(overrides={"universe": {"refresh_constituents": False}})
    report = QuantPlatform(cfg2, provider_override=stub).run(symbols=SYMS)
    dq = [e for e in report["errors"] if e["stage"] == "data_quality"]
    assert any(e["symbol"] == "RELIANCE" for e in dq)


# -------------------------------------------------------- strategy freeze ---


def test_unvalidated_strategies_ship_disabled(tmp_path):
    """Plan 11 review remediation Decision 1 (interim posture, pending
    Phase 7's evidence-gated auto-enablement): swing ships enabled by
    explicit human request even though no holdout evidence exists yet --
    that is the ONE thing this test must not silently stop checking, or it
    guards nothing while still contradicting config.yaml's own comment.
    Self-releases (stops treating swing as merely interim) only once a
    `strategy_validation_swing.json` artifact with `gate.passed: True`
    actually exists on disk. breakout/mean_reversion/trend_following remain
    unvalidated and disabled regardless."""
    import json

    from screener.strategies import STRATEGY_REGISTRY, build_strategies
    from screener.validation import validation_path

    default = build_strategies(load_config())
    # value_momentum, like swing, ships enabled by explicit human request but
    # UNVALIDATED (fundamentals have no free point-in-time history to backtest).
    assert set(default) == {"momentum", "value", "intraday", "swing", "value_momentum"}
    # registry still holds all seven; enabling any remaining one is one config flip
    all_on = build_strategies(
        load_config(
            overrides={
                "strategies": {
                    s: {"enabled": True}
                    for s in ("breakout", "mean_reversion", "trend_following")
                }
            }
        )
    )
    assert len(all_on) == 8  # 7 base strategies + value_momentum
    assert set(STRATEGY_REGISTRY) >= {
        "swing",
        "breakout",
        "mean_reversion",
        "trend_following",
        "value_momentum",
    }

    # The interim-posture precondition, made executable rather than a
    # comment a later editor can silently drift away from: as of THIS run,
    # no artifact backs swing's enablement -- it ships enabled on the human
    # request alone. If this ever flips true, Phase 7's auto-enablement
    # (steps 29-34) is what should start consulting it, not this test.
    cfg = load_config()
    artifact_path = validation_path(cfg, "swing")
    swing_artifact_passes = False
    if artifact_path.exists():
        swing_artifact_passes = bool(
            json.loads(artifact_path.read_text()).get("gate", {}).get("passed")
        )
    assert swing_artifact_passes is False, (
        "a passing strategy_validation_swing.json now exists -- config.yaml's "
        "comment and this test's docstring are stale; swing's enablement is "
        "no longer merely the interim human-request posture Decision 1 describes"
    )

    # Pin the detection mechanism itself (independent of real repo state):
    # a fresh tmp_path has no artifact, and a synthetic passing one is
    # correctly recognized -- proving the check above would catch a real
    # release, not just happen to pass because no file exists anywhere.
    fresh_cfg = load_config(
        overrides={
            "strategies": {
                "auto_validate": {
                    "validation_file_pattern": str(
                        tmp_path / "strategy_validation_{name}.json"
                    )
                }
            }
        }
    )
    fresh_path = validation_path(fresh_cfg, "swing")
    assert not fresh_path.exists()
    fresh_path.write_text('{"gate": {"passed": true}}')
    assert json.loads(fresh_path.read_text())["gate"]["passed"] is True


# ----------------------------------------------------------- earnings flag ---


def test_earnings_calendar_and_flagging(tmp_path):
    f = tmp_path / "earnings.csv"
    f.write_text("symbol,date\nRELIANCE,2026-08-20\nTCS,2026-09-01\n")
    cal = load_earnings(f)
    assert earnings_within(cal, "reliance", "2026-08-01", "2026-09-01") == "2026-08-20"
    assert earnings_within(cal, "RELIANCE", "2026-08-21", "2026-09-01") is None
    pick = {
        "symbol": "RELIANCE",
        "trade_plan": {
            "entry_date": "2026-08-03",
            "exit_window": ("2026-08-31", "2026-09-14"),
        },
        "explanation": {"possible_risks": []},
    }
    flag_pick(pick, cal)
    assert pick["trade_plan"]["earnings_in_window"] == "2026-08-20"
    assert "EARNINGS" in pick["explanation"]["possible_risks"][0]
    assert load_earnings(tmp_path / "absent.csv") == {}  # dormant, no guess


# ------------------------------------------------------- config user split ---


def test_user_config_overlay(tmp_path):
    user = tmp_path / "config.user.yaml"
    user.write_text("scoring:\n  top_n: 4\nui:\n  port: 9999\n")
    cfg = load_config(user_path=user)
    assert int(cfg.scoring.top_n) == 4 and int(cfg.ui.port) == 9999
    # research values not touched by the overlay survive
    assert float(cfg.scoring.weights.trend) == 0.25
    # absent user file -> pure research config
    base = load_config(user_path=tmp_path / "missing.yaml")
    assert int(base.scoring.top_n) == 10


# ------------------------------------------- day-trade rule sync (grid) ---


def test_daytrade_live_signals_covered_by_backtest_rules(cfg):
    """Every setup the live detector fires must be visible to the
    vectorized backtest rules on the same bar — guards the duplicated
    logic against silent divergence (review §17)."""
    from screener.daytrade.backtest import find_signal_days
    from screener.daytrade.engine import detect_setups
    from tests.test_daytrade import _force_liquidity, make_nr7_setup, make_rsi2_setup

    fixtures = (
        [make_nr7_setup(seed=s) for s in (41, 141, 241)]
        + [make_rsi2_setup(seed=s) for s in (43, 143, 243)]
        + [
            _force_liquidity(make_ohlcv(days=400, daily_drift=d, daily_vol=v, seed=s))
            for d, v, s in ((0.0012, 0.009, 51), (0.0, 0.015, 52), (0.002, 0.007, 53))
        ]
    )
    bench = make_bull_benchmark()
    key = {"VCB": "vcb", "RSI2": "rsi2", "PWR": "pwr"}
    for df in fixtures:
        live = {s["setup"] for s in detect_setups(df, bench, cfg)}
        vec = find_signal_days(df, cfg).iloc[-1]
        for kind in live:
            assert bool(
                vec[key[kind]]
            ), f"live {kind} signal invisible to backtest rules"
