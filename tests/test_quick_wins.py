"""Tests for the eight design-review quick wins."""
import pandas as pd
import pytest

from screener.config import load_config
from screener.core.utils import config_fingerprint, wilson_interval
from screener.indicators.engine import compute_snapshot
from screener.paths import ROOT
from screener.scoring.recommender import build_trade_plan
from tests.conftest import (make_bull_benchmark, make_downtrend,
                            make_healthy_uptrend, make_ohlcv, make_uptrend)


# ---------------------------------------------------- W1: no upside inflation

def test_upside_never_inflated_to_band_floor(cfg, benchmark):
    # Ultra-low-vol chart: ATR projection well under the 5% band floor.
    df = make_ohlcv(days=400, daily_drift=0.0008, daily_vol=0.002, seed=91)
    snap = compute_snapshot(df, benchmark, cfg)
    plan = build_trade_plan(df, snap, cfg)
    assert plan["expected_upside_pct"] < 5.0        # honest, not floored
    assert plan["upside_below_band"] is True


def test_pipeline_rejects_below_band(cfg):
    from screener.pipeline import analyze_symbol
    from tests.test_platform import StubProvider
    stub = StubProvider()
    quiet = make_ohlcv(days=400, daily_drift=0.0009, daily_vol=0.002, seed=92)
    quiet["volume"] *= 50          # keep it liquid so only the band gate fires
    stub.data["QUIET"] = quiet
    res = analyze_symbol("QUIET", "Quiet Ltd", "IT", stub,
                         make_bull_benchmark(), cfg)
    if res["status"] == "rejected" and res["stage"] == "risk_reward":
        assert any("not inflated" in r or "reward/risk" in r
                   for r in res["reasons"])
    else:
        # if it passed other gates, upside must be honest
        assert not res.get("trade_plan", {}).get("upside_below_band", False)


def test_daytrade_bracket_skips_tiny_targets(cfg):
    from screener.daytrade.engine import _bracket
    df = make_uptrend(seed=7)
    # raw target 1.5 * atr_pct: force atr small enough that raw < 2%
    tiny_atr = df["close"].iloc[-1] * 0.005          # 0.5% ATR -> raw 0.75%
    assert _bracket("VCB", df, cfg, 80.0, entry=float(df["close"].iloc[-1]),
                    stop_floor=None, atr_val=tiny_atr, note="x") is None


# ------------------------------------------------- W2: next-open entry fills

def test_backtest_fills_at_next_open(cfg):
    hist = {"UPA": make_uptrend(days=500, seed=101),
            "UPB": make_uptrend(days=500, seed=102)}
    bench = make_ohlcv(days=500, daily_drift=0.0004, daily_vol=0.008, seed=104)
    from screener.backtest.engine import run_backtest
    m = run_backtest(hist, bench, cfg)
    cost = float(cfg.backtest.cost_bps) / 1e4
    assert m["assumptions"]["entry_fill"].startswith("next session open")
    for t in m["trade_log"]:
        df = hist[t["symbol"]]
        open_on_entry = float(df.loc[pd.Timestamp(t["entry_date"]), "open"])
        assert abs(t["entry"] - open_on_entry * (1 + cost)) < 0.02


# ------------------------------------------------------- W8: breadth guard

def test_partial_scan_cannot_downgrade_regime():
    from screener.pipeline import run_scan
    from tests.test_regime_value import ModeStub
    cfg = load_config(overrides={"universe": {"refresh_constituents": False}})
    stub = ModeStub(make_bull_benchmark())
    stub.data["RELIANCE"] = make_healthy_uptrend(seed=7)
    # Only 3 symbols scanned; 1/3 above 200 EMA would have downgraded before.
    res = run_scan(stub, cfg, symbols=["RELIANCE", "TCS", "INFY"])
    assert res.regime["label"] == "bull"            # guard held
    assert res.regime["breadth_pct"] is None


# ------------------------------------------- W16: anchored paths

def test_state_paths_anchor_to_project_root(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)                     # simulate wrong CWD
    from screener.history import PickHistory
    h = PickHistory()
    assert h.path.is_absolute()
    assert str(h.path).startswith(str(ROOT))
    from screener.paths import resolve
    assert resolve("positions.yaml") == ROOT / "positions.yaml"
    assert resolve(tmp_path / "x.json") == tmp_path / "x.json"  # abs untouched


def test_atomic_write_roundtrip(tmp_path):
    from screener.paths import atomic_write_json
    target = tmp_path / "deep" / "file.json"
    atomic_write_json(target, {"a": 1})
    import json
    assert json.loads(target.read_text()) == {"a": 1}
    assert not list(tmp_path.glob("deep/*.tmp"))    # no litter


# ------------------------------------------------- W5: Wilson intervals

def test_wilson_interval_properties():
    lo, hi = wilson_interval(0.8, 50)
    assert 0 < lo < 0.8 < hi < 1
    lo2, hi2 = wilson_interval(0.8, 500)
    assert (hi2 - lo2) < (hi - lo)                  # tighter with more data
    assert wilson_interval(0.5, 0) == (0.0, 1.0)


def test_evidence_carries_ci(cfg):
    from screener.calibration import attach_evidence
    cal = {"positional": {"overall": {"n": 100, "p_t1": 0.8, "p_t2": 0.6,
                                      "p_stop": 0.2, "p_win": 0.7,
                                      "avg_win_pct": 5.0, "avg_loss_pct": -2.5,
                                      "ev_pct": 2.75},
                          "bands": {}}}
    pick = {"score": {"total": 75.0}}
    attach_evidence(pick, cal, cfg)
    ev = pick["evidence"]
    assert ev["p_t1_ci_pct"][0] < 80.0 < ev["p_t1_ci_pct"][1]
    assert "overlapping" in ev["n_note"]


# ------------------------------------- W6: honest daytrade metrics

def test_daytrade_backtest_drops_invalid_ratios(cfg):
    from screener.daytrade.backtest import run_daytrade_backtest
    from tests.test_daytrade import _force_liquidity
    hist = {"A": _force_liquidity(make_uptrend(days=450, seed=61))}
    m = run_daytrade_backtest(hist, cfg)
    assert "sharpe" not in m and "sortino" not in m
    assert "overlapping" in m["note"]


# ------------------------------------------ W7 + W8: config values

def test_config_hold_shelf_life_and_breadth_guard():
    cfg = load_config()
    assert int(cfg.reco_analyzer.max_age_days.get("hold")) == 365
    assert int(cfg.regime.breadth_min_universe) == 100


# ------------------------------------------------- W8b: config stamps

def test_config_fingerprint_stable_and_sensitive():
    a = config_fingerprint(load_config())
    b = config_fingerprint(load_config())
    c = config_fingerprint(load_config(overrides={"scoring": {"top_n": 3}}))
    assert a == b and a != c and len(a) == 12


def test_reports_are_stamped(cfg):
    from screener.backtest.engine import run_backtest
    hist = {"UPA": make_uptrend(days=450, seed=201)}
    bench = make_ohlcv(days=450, seed=203)
    m = run_backtest(hist, bench, cfg)
    assert len(m["assumptions"]["config_hash"]) == 12
