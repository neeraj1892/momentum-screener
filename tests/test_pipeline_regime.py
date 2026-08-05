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


def test_override_correction_and_sideways_are_momentum_mode():
    """Regression: Sideways/Correction collapse to 'caution' under
    auto-detection too (regime.py's _TREND_TO_LEGACY / assess_regime), which
    stays in momentum mode (confidence haircut, not a mode switch) — never
    value. The override path must use the exact same mapping, or selecting
    the regime the market is already in changes the picks."""
    cfg = load_config(overrides={"universe": {"refresh_constituents": False}})
    stub = ModeStub(make_bull_benchmark())
    for label in ("Correction", "Sideways"):
        res = run_scan(
            stub,
            cfg,
            symbols=["RELIANCE", "WIPRO", "TCS", "INFY"],
            regime_override=label,
        )
        assert res.regime["mode"] == "momentum"


def test_override_matching_the_auto_detected_regime_is_a_no_op():
    cfg = load_config(overrides={"universe": {"refresh_constituents": False}})
    symbols = ["RELIANCE", "WIPRO", "TCS", "INFY"]

    auto = run_scan(ModeStub(make_bull_benchmark()), cfg, symbols=symbols)
    detected_trend = auto.detected_regime["trend_regime"]

    overridden = run_scan(
        ModeStub(make_bull_benchmark()), cfg, symbols=symbols,
        regime_override=detected_trend,
    )
    assert overridden.regime["mode"] == auto.detected_regime["mode"]
    assert [c["symbol"] for c in overridden.candidates] == [
        c["symbol"] for c in auto.candidates
    ]
