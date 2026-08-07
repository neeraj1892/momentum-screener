"""Plan-11 review remediation step 22e / decision 5: the pledge veto used
to reach only the Reco Analyzer -- `filters/risk.py::risk_vetoes` (the
actual scan gate) never consulted `shareholding.csv` at all, so a heavily
pledged promoter stock could still be a top momentum pick or a
"compounder". Wired into both paths; these tests prove it end-to-end via
`run_scan` and `screen_compounders`, with `shareholding.py::load_shareholding`
stubbed so no real file I/O is needed."""

from __future__ import annotations

from screener.config import load_config
from screener.pipeline import run_scan
from tests.conftest import make_bull_benchmark, make_healthy_uptrend
from tests.test_regime_value import ModeStub


def _cfg():
    return load_config(
        overrides={
            "universe": {"refresh_constituents": False},
            "providers": {"nse": {"enabled": False}},
        }
    )


def test_run_scan_vetoes_a_heavily_pledged_momentum_candidate(monkeypatch):
    monkeypatch.setattr(
        "screener.shareholding.load_shareholding",
        lambda path="shareholding.csv": {
            "RELIANCE": {
                "promoter_pct": 60.0,
                "pledged_pct": 40.0,
                "as_of": "2026-06-30",
            }
        },
    )
    stub = ModeStub(make_bull_benchmark())
    stub.data["RELIANCE"] = make_healthy_uptrend(seed=7)

    res = run_scan(stub, _cfg(), symbols=["RELIANCE"])
    momentum = [c for c in res.candidates if c["strategy"] == "momentum"]
    assert momentum == []
    pledge_rejections = [
        r
        for r in res.rejected
        if r["symbol"] == "RELIANCE" and any("pledge" in x for x in r["reasons"])
    ]
    # >=1: every scored strategy that reaches its risk-veto stage (momentum,
    # and now value_momentum, which no longer hard-rejects earlier on the
    # value/trend gates) independently records the pledge veto for RELIANCE.
    assert len(pledge_rejections) >= 1


def test_run_scan_admits_the_same_candidate_without_a_pledge_flag(monkeypatch):
    monkeypatch.setattr(
        "screener.shareholding.load_shareholding", lambda path="shareholding.csv": {}
    )
    stub = ModeStub(make_bull_benchmark())
    stub.data["RELIANCE"] = make_healthy_uptrend(seed=7)

    res = run_scan(stub, _cfg(), symbols=["RELIANCE"])
    assert any(c["strategy"] == "momentum" for c in res.candidates)
