import pandas as pd
import pytest

from screener.backtest.engine import Trade, compute_metrics, run_backtest
from screener.config import load_config
from screener.core.risk import RiskEngine, circuit_breaker_status
from screener.core.utils import grade
from screener.data.universe import load_constituents_asof
from screener.history import PickHistory
from tests.conftest import make_downtrend, make_ohlcv, make_uptrend
from tests.test_history import _flat_df, _pick, _spike

# ------------------------------------------------------------------ grades ---


def test_grade_bands():
    assert grade(93) == "A+" and grade(81) == "A" and grade(75) == "B+"
    assert grade(60) == "B" and grade(55) == "C+" and grade(41) == "C"
    assert grade(10) == "D"


def test_scores_carry_grades(cfg, uptrend, benchmark):
    from screener.indicators.engine import compute_snapshot
    from screener.scoring.scorer import composite_score

    snap = compute_snapshot(uptrend, benchmark, cfg)
    s = composite_score(uptrend, snap, {}, "", cfg)
    assert s["grade"] == grade(s["total"])


# -------------------------------------------------------------- tax honesty ---


def _trade(sym, entry, exit_, days=10, reason="target"):
    d0 = pd.Timestamp("2026-01-05")
    return Trade(sym, d0, entry, d0 + pd.Timedelta(days=days), exit_, reason)


def test_post_tax_metrics():
    trades = [_trade("A", 100, 110), _trade("B", 100, 96)]
    equity = pd.Series([1.0, 1.05], index=pd.bdate_range("2026-01-01", periods=2))
    m = compute_metrics(trades, equity, stcg_tax_pct=20.0)
    # net +6% total, tax 20% of net gain -> +4.8%
    assert m["total_return_sum_pct"] == 6.0
    assert m["total_return_post_tax_pct"] == 4.8
    assert m["expectancy_post_tax_pct"] == 2.4
    # net loss -> no tax
    m2 = compute_metrics([_trade("A", 100, 90)], equity, stcg_tax_pct=20.0)
    assert m2["total_return_post_tax_pct"] == m2["total_return_sum_pct"]


def test_backtest_reports_assumptions(cfg):
    hist = {"UP": make_uptrend(days=450, seed=201)}
    bench = make_ohlcv(days=450, seed=203)
    m = run_backtest(hist, bench, cfg)
    a = m["assumptions"]
    assert (
        "survivorship" in a["survivorship_warning"]
        or "CURRENT constituent" in a["survivorship_warning"]
    )
    assert a["stcg_tax_pct"] == 20.0
    assert "expectancy_post_tax_pct" in m


# ------------------------------------------------------------ trail/pyramid ---


def test_trail_mode_runs_and_is_deterministic():
    cfg = load_config(overrides={"backtest": {"exit_mode": "trail", "pyramid": True}})
    hist = {
        "UPA": make_uptrend(days=500, seed=101),
        "UPB": make_uptrend(days=500, seed=102),
        "DOWN": make_downtrend(days=500, seed=103),
    }
    bench = make_ohlcv(days=500, daily_drift=0.0004, daily_vol=0.008, seed=104)
    m1 = run_backtest(hist, bench, cfg)
    m2 = run_backtest({k: v.copy() for k, v in hist.items()}, bench.copy(), cfg)
    assert m1["trade_log"] == m2["trade_log"]
    assert m1["assumptions"]["exit_mode"] == "trail"
    # trail mode exits carry the trail_stop/time reasons only
    reasons = {t["reason"] for t in m1["trade_log"]}
    assert reasons <= {"trail_stop", "time"}


# ---------------------------------------------------------- circuit breaker ---


@pytest.fixture
def rcfg():
    return load_config()


def test_circuit_breaker_triggers_on_drawdown(rcfg):
    quiet = circuit_breaker_status(rcfg.risk_engine, [2.0, -1.0, 3.0])
    assert quiet["active"] is False and quiet["multiplier"] == 1.0
    dd = circuit_breaker_status(
        rcfg.risk_engine, [-3.0, -4.0, -2.5, -1.5]
    )  # sum -11 < -10
    assert dd["active"] and dd["multiplier"] == 0.5
    streak = circuit_breaker_status(rcfg.risk_engine, [-1.0, -0.5, -0.8, -0.2, 5.0])
    assert streak["active"] and "consecutive" in streak["reason"]


def test_circuit_breaker_exempts_core_book(rcfg):
    """Plan 11 step 25: the core book is never blocked or shrunk by a
    trading-book losing streak."""
    dd = circuit_breaker_status(
        rcfg.risk_engine, [-3.0, -4.0, -2.5, -1.5], book="trading"
    )
    assert dd["active"]
    exempt = circuit_breaker_status(
        rcfg.risk_engine, [-3.0, -4.0, -2.5, -1.5], book="core"
    )
    assert exempt["active"] is False and exempt["multiplier"] == 1.0


def test_capital_pool_split_backward_compatible(rcfg):
    """Decision 6: with only `capital` present (no core_capital/
    trading_capital), the whole pool counts as the trading book, unchanged
    from pre-Phase-3 behaviour; the core book gets nothing unless
    core_capital is explicitly configured."""
    from screener.core.risk import _capital_for_book

    assert _capital_for_book(rcfg.risk_engine, "trading") == float(
        rcfg.risk_engine.capital
    )
    assert _capital_for_book(rcfg.risk_engine, "core") == 0.0

    split_cfg = load_config(
        overrides={"risk_engine": {"core_capital": 400000, "trading_capital": 600000}}
    )
    assert _capital_for_book(split_cfg.risk_engine, "trading") == 600000
    assert _capital_for_book(split_cfg.risk_engine, "core") == 400000


def test_breaker_scales_portfolio_sizing(rcfg):
    risk = RiskEngine(rcfg)
    cand = [
        {
            "symbol": "A",
            "industry": "IT",
            "strategy": "momentum",
            "score": {"total": 90},
            "trade_plan": {
                "current_price": 500.0,
                "stop_loss": 480.0,
                "reward_risk": 2.0,
            },
        }
    ]
    hist = {"A": make_uptrend(seed=7)}
    normal = risk.build_portfolio(cand, hist, closed_returns=[1.0, 2.0])
    halved = risk.build_portfolio(cand, hist, closed_returns=[-5.0, -4.0, -3.0])
    assert halved["circuit_breaker"]["active"]
    assert (
        halved["positions"][0]["sizing"]["capital_at_risk"]
        < normal["positions"][0]["sizing"]["capital_at_risk"]
    )


# ----------------------------------------------------- process score / asof ---


def test_process_score_and_closed_returns(tmp_path):
    hist = PickHistory(tmp_path / "h.json")
    hist._data["picks"] = {
        "a": _pick()
        | {
            "id": "a",
            "status": "target2_hit",
            "outcome": {"return_pct": 9.0, "date": "2026-07-01"},
        },
        "b": _pick()
        | {
            "id": "b",
            "status": "stopped",
            "outcome": {"return_pct": -4.0, "date": "2026-07-05"},
        },
        "c": _pick()
        | {"id": "c", "status": "expired", "outcome": {"return_pct": 1.0, "date": ""}},
        "d": _pick() | {"id": "d", "status": "open", "outcome": {}},
    }
    s = hist.summary()
    assert s["process_score_pct"] == round(2 / 3 * 100, 1)
    rets = hist.closed_returns()
    assert rets[0] == -4.0 and set(rets) == {9.0, -4.0, 1.0}


def test_universe_asof_falls_back_with_flag():
    # a date before the earliest shipped dated list (2017-08-31): no
    # point-in-time snapshot covers it, so it falls back with the bias flag set
    df, biased = load_constituents_asof("2015-01-01", refresh=False)
    assert biased is True
    assert len(df) > 400
