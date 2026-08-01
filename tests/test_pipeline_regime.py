"""Regime override must not mutate the detected regime (Phase 1 UX-clarity fix)."""

from screener.config import load_config
from screener.pipeline import run_scan
from tests.conftest import make_bull_benchmark
from tests.test_regime_value import ModeStub


def test_override_preserves_detected():
    cfg = load_config(overrides={"universe": {"refresh_constituents": False}})
    stub = ModeStub(make_bull_benchmark())
    res = run_scan(
        stub, cfg, symbols=["RELIANCE", "WIPRO", "TCS", "INFY"], regime_override="Bear"
    )

    assert res.detected_regime["label"] == "bull"
    assert res.regime["label"] == "bear"
    assert res.regime["mode"] == "value"
    assert res.regime_overridden is True
    # the override note must land only on the effective regime, not leak
    # into detected_regime's notes list via shared-reference mutation
    assert not any("overridden" in n for n in res.detected_regime.get("notes", []))
    assert any("overridden" in n for n in res.regime.get("notes", []))


def test_override_strong_bull_is_momentum_mode():
    cfg = load_config(overrides={"universe": {"refresh_constituents": False}})
    stub = ModeStub(make_bull_benchmark())
    res = run_scan(
        stub,
        cfg,
        symbols=["RELIANCE", "WIPRO", "TCS", "INFY"],
        regime_override="Strong Bull",
    )
    assert res.regime["mode"] == "momentum"


def test_override_correction_and_sideways_are_value_mode():
    cfg = load_config(overrides={"universe": {"refresh_constituents": False}})
    stub = ModeStub(make_bull_benchmark())
    for label in ("Correction", "Sideways"):
        res = run_scan(
            stub,
            cfg,
            symbols=["RELIANCE", "WIPRO", "TCS", "INFY"],
            regime_override=label,
        )
        assert res.regime["mode"] == "value"
