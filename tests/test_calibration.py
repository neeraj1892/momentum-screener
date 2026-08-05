import json

import pytest

from screener.calibration import (aggregate, attach_evidence,
                                  build_calibration, load_calibration,
                                  save_calibration, score_band,
                                  simulate_positional)
from screener.config import load_config
from tests.conftest import (make_bull_benchmark, make_downtrend,
                            make_healthy_uptrend, make_uptrend)


def _rec(band="80+", hit_t1=True, hit_t2=False, stopped=False, ret=4.0):
    return {"symbol": "X", "date": "2025-01-01", "band": band,
            "hit_t1": hit_t1, "hit_t2": hit_t2, "stopped": stopped,
            "ret_pct": ret}


def test_score_band():
    assert score_band(85) == "80+"
    assert score_band(75) == "70-79"
    assert score_band(65) == "60-69"
    assert score_band(30) == "<60"


def test_aggregate_math():
    recs = [_rec(ret=6.0, hit_t1=True, hit_t2=True),
            _rec(ret=4.0, hit_t1=True, hit_t2=False),
            _rec(ret=-3.0, hit_t1=False, stopped=True),
            _rec(ret=-2.0, hit_t1=False, stopped=True)]
    agg = aggregate(recs)
    o = agg["overall"]
    assert o["n"] == 4
    assert o["p_t1"] == 0.5 and o["p_t2"] == 0.25 and o["p_stop"] == 0.5
    assert o["p_win"] == 0.5
    assert o["avg_win_pct"] == 5.0 and o["avg_loss_pct"] == -2.5
    # EV = 0.5*5 + 0.5*(-2.5) = 1.25
    assert o["ev_pct"] == 1.25
    assert agg["bands"]["80+"]["n"] == 4
    assert agg["bands"]["<60"]["n"] == 0


def test_simulation_produces_records_and_is_deterministic(cfg):
    hist = {"AAA": make_uptrend(days=500, seed=71),
            "BBB": make_uptrend(days=500, seed=72)}
    bench = make_bull_benchmark(days=500)
    r1 = simulate_positional(hist, bench, cfg)
    r2 = simulate_positional({k: v.copy() for k, v in hist.items()}, bench.copy(), cfg)
    assert r1 == r2
    for r in r1:
        assert set(r) == {"symbol", "date", "band", "hit_t1", "hit_t2",
                          "stopped", "ret_pct"}


def test_attach_evidence_band_and_fallback(cfg):
    cal = {"positional": {
        "overall": {"n": 100, "p_t1": 0.8, "p_t2": 0.6, "p_stop": 0.2,
                    "p_win": 0.7, "avg_win_pct": 5.0, "avg_loss_pct": -2.5,
                    "ev_pct": 2.75},
        "bands": {
            "80+": {"n": 50, "p_t1": 0.85, "p_t2": 0.65, "p_stop": 0.15,
                    "p_win": 0.75, "avg_win_pct": 5.5, "avg_loss_pct": -2.2,
                    "ev_pct": 3.58},
            "70-79": {"n": 5},   # below min_sample -> fallback
        }}}
    pick_hi = {"score": {"total": 86.0}}
    attach_evidence(pick_hi, cal, cfg)
    assert pick_hi["evidence"]["calibrated"]
    assert pick_hi["evidence"]["band"] == "80+"
    assert pick_hi["evidence"]["p_t1_pct"] == 85.0
    assert pick_hi["evidence"]["ev_pct"] == 3.58

    pick_mid = {"score": {"total": 75.0}}
    attach_evidence(pick_mid, cal, cfg)
    assert pick_mid["evidence"]["band"] == "overall"   # sparse band fell back

    pick_none = {"score": {"total": 75.0}}
    attach_evidence(pick_none, None, cfg)
    assert pick_none["evidence"]["calibrated"] is False


def test_attach_evidence_refuses_mismatched_component_set(cfg):
    """Regression: calibration.json is always built with fund={}
    (fundamentals_available=False) — attaching its bands to a live pick
    scored WITH real fundamentals would compare two different scales.
    Must refuse and fall back to uncalibrated instead."""
    cal = {
        "fundamentals_available": False,
        "positional": {
            "overall": {"n": 100, "p_t1": 0.8, "p_t2": 0.6, "p_stop": 0.2,
                        "p_win": 0.7, "avg_win_pct": 5.0, "avg_loss_pct": -2.5,
                        "ev_pct": 2.75},
            "bands": {"80+": {"n": 50, "p_t1": 0.85, "p_t2": 0.65, "p_stop": 0.15,
                              "p_win": 0.75, "avg_win_pct": 5.5, "avg_loss_pct": -2.2,
                              "ev_pct": 3.58}},
        },
    }
    pick = {"score": {"total": 86.0, "fundamentals_available": True}}
    attach_evidence(pick, cal, cfg)
    assert pick["evidence"]["calibrated"] is False
    assert "fundamentals_available" in pick["evidence"]["note"]

    # matching component sets: attaches normally
    pick_match = {"score": {"total": 86.0, "fundamentals_available": False}}
    attach_evidence(pick_match, cal, cfg)
    assert pick_match["evidence"]["calibrated"] is True


def test_build_calibration_records_fundamentals_unavailable(cfg):
    hist = {"AAA": make_uptrend(days=450, seed=73)}
    bench = make_bull_benchmark(days=450)
    cal = build_calibration(hist, bench, cfg)
    assert cal["fundamentals_available"] is False


def test_save_load_roundtrip(tmp_path):
    cfg = load_config(overrides={"calibration": {"file": str(tmp_path / "cal.json")}})
    cal = {"positional": {"overall": {"n": 1}, "bands": {}}, "generated": "x"}
    save_calibration(cal, cfg)
    assert load_calibration(cfg) == cal


def test_build_calibration_includes_daytrade(cfg):
    hist = {"AAA": make_uptrend(days=450, seed=73)}
    bench = make_bull_benchmark(days=450)
    dt = {"by_setup": {"vcb": {"trades": 40, "win_rate_pct": 55.0,
                               "avg_win_pct": 2.5, "avg_loss_pct": -1.2,
                               "expectancy_pct": 0.8}}}
    cal = build_calibration(hist, bench, cfg, daytrade_metrics=dt)
    assert "positional" in cal and "daytrade" in cal
    assert cal["daytrade"]["vcb"]["trades"] == 40


def test_scan_attaches_evidence_and_risk_metrics(tmp_path, monkeypatch):
    """End-to-end: calibrated scan carries evidence + risk metrics on picks."""
    monkeypatch.chdir(tmp_path)
    from screener.pipeline import run_scan
    from tests.test_regime_value import ModeStub

    cfg = load_config(overrides={
        "universe": {"refresh_constituents": False},
        "calibration": {"file": str(tmp_path / "cal.json")}})
    stub = ModeStub(make_bull_benchmark())
    # healthy finishes so the latest bar passes every gate
    stub.data["RELIANCE"] = make_healthy_uptrend(seed=7)
    stub.data["WIPRO"] = make_healthy_uptrend(seed=10)
    cal = build_calibration(
        {"RELIANCE": stub.data["RELIANCE"], "WIPRO": stub.data["WIPRO"]},
        make_bull_benchmark(), cfg)
    save_calibration(cal, cfg)

    res = run_scan(stub, cfg, symbols=["RELIANCE", "WIPRO", "TCS", "INFY"])
    assert res.candidates
    for c in res.candidates:
        assert "risk_metrics" in c and "atr_pct" in c["risk_metrics"]
        assert "evidence" in c
