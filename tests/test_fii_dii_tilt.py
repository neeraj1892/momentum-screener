"""Plan 11 step 34: FII/DII flows were fetched (`nse_provider.py`) and
consumed by nothing — `apply_fii_dii_tilt` is the first real consumer (a
mild regime-confidence tilt on strong net FII selling), wired into
`FeatureEngine.build_context` so the Reco Analyzer's `report["regime"]`
(== `ctx.regime`) actually reflects it."""

from screener.regime import apply_fii_dii_tilt, fii_dii_tilt


def _cfg():
    from screener.config import load_config

    return load_config(overrides={"providers": {"nse": {"enabled": False}}})


def test_fii_dii_tilt_unknown_without_data():
    out = fii_dii_tilt(None, _cfg())
    assert out["tilt"] == "unknown"


def test_fii_dii_tilt_bearish_on_strong_net_selling():
    flows = {"fii": {"buy": 1000.0, "sell": 3000.0, "net": -2000.0}}
    out = fii_dii_tilt(flows, _cfg())
    assert out["tilt"] == "bearish"
    assert out["net_fii_cr"] == -2000.0


def test_fii_dii_tilt_bullish_on_strong_net_buying():
    flows = {"fii": {"buy": 3000.0, "sell": 1000.0, "net": 2000.0}}
    out = fii_dii_tilt(flows, _cfg())
    assert out["tilt"] == "bullish"


def test_fii_dii_tilt_neutral_within_normal_range():
    flows = {"fii": {"buy": 1100.0, "sell": 1000.0, "net": 100.0}}
    out = fii_dii_tilt(flows, _cfg())
    assert out["tilt"] == "neutral"


def test_apply_fii_dii_tilt_measurably_reduces_regime_confidence():
    cfg = _cfg()
    regime = {"trend_regime": "Bull", "confidence": 0.85, "notes": []}
    bearish_flows = {"fii": {"buy": 500.0, "sell": 2500.0, "net": -2000.0}}
    out = apply_fii_dii_tilt(regime, bearish_flows, cfg)
    assert out["confidence"] < regime["confidence"]
    assert out["fii_dii_tilt"]["tilt"] == "bearish"
    assert any("confidence haircut" in n for n in out["notes"])
    # input must never be mutated
    assert regime["confidence"] == 0.85
    assert regime["notes"] == []


def test_apply_fii_dii_tilt_leaves_confidence_unchanged_when_neutral_or_absent():
    cfg = _cfg()
    regime = {"trend_regime": "Bull", "confidence": 0.85, "notes": []}
    assert apply_fii_dii_tilt(regime, None, cfg)["confidence"] == 0.85
    neutral_flows = {"fii": {"buy": 1000.0, "sell": 1000.0, "net": 0.0}}
    assert apply_fii_dii_tilt(regime, neutral_flows, cfg)["confidence"] == 0.85


def test_assess_regime_restores_confidence_so_the_tilt_chain_actually_works():
    """Plan 11 review remediation step 17: `assess_regime` used to drop
    `confidence` (computed by `MarketRegimeEngine.classify` but omitted
    from the legacy-shaped dict), so `apply_fii_dii_tilt`'s haircut branch
    -- gated on `"confidence" in out` -- could never fire in production,
    trade_today.py's `regime_confidence` was permanently None, and
    pipeline.py's orchestrator confidence always fell back to the
    hardcoded 0.7 default. Chain the two REAL functions (not a synthetic
    dict with confidence pre-set) to prove the wiring works end-to-end."""
    from screener.regime import assess_regime
    from tests.conftest import make_bull_benchmark

    cfg = _cfg()
    regime = assess_regime(make_bull_benchmark(), cfg)
    assert regime.get("confidence") is not None

    neutral_flows = {"fii": {"buy": 1000.0, "sell": 1000.0, "net": 0.0}}
    bearish_flows = {"fii": {"buy": 500.0, "sell": 2500.0, "net": -2000.0}}
    neutral_out = apply_fii_dii_tilt(regime, neutral_flows, cfg)
    bearish_out = apply_fii_dii_tilt(regime, bearish_flows, cfg)
    assert neutral_out["confidence"] == regime["confidence"]
    assert bearish_out["confidence"] < regime["confidence"]


def test_reco_analyzer_regime_output_reflects_bearish_fii_tilt(rcfg=None):
    """End-to-end: a strongly-negative FII flow fixture measurably tilts
    the Reco Analyzer's reported regime — the acceptance criterion."""
    from screener.config import load_config
    from screener.core.features import FeatureEngine
    from screener.data.providers import ProviderStack
    from tests.test_platform import StubProvider

    class _FiiStub(StubProvider):
        capabilities = frozenset({"eod_prices", "fundamentals_basic", "fii_dii_flows"})

        def __init__(self, bench=None, net=-2000.0):
            super().__init__(bench)
            self.net = net

        def get_fii_dii_flows(self):
            return {"fii": {"buy": 500.0, "sell": 500.0 - self.net, "net": self.net}}

    cfg = load_config(overrides={"providers": {"nse": {"enabled": False}}})

    def _confidence_for(net):
        stub = _FiiStub(net=net)
        stack = ProviderStack(primary=stub, providers={"stub": stub}, capabilities=stub.capabilities)
        engine = FeatureEngine(stack, cfg)
        ctx = engine.build_context(stub.data, {s: "IT" for s in stub.data})
        return ctx.regime["confidence"], ctx.regime["fii_dii_tilt"]["tilt"]

    bearish_conf, bearish_tilt = _confidence_for(-2000.0)
    neutral_conf, neutral_tilt = _confidence_for(0.0)
    assert bearish_tilt == "bearish"
    assert neutral_tilt == "neutral"
    assert bearish_conf < neutral_conf
