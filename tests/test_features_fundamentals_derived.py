"""Plan 11 step 30: FeatureEngine wires the derived-fundamentals layer in
behind the `fundamentals_detailed` capability, alongside the existing
basic-fundamentals / quarterly-EPS-correction path."""

from screener.core.features import FeatureContext, FeatureEngine
from screener.data.providers import ProviderStack
from tests.conftest import make_uptrend


class _StubProvider:
    def __init__(self, detailed: bool):
        self.capabilities = frozenset(
            {"fundamentals_basic", "fundamentals_detailed"}
            if detailed
            else {"fundamentals_basic"}
        )
        self.name = "stub"

    def get_fundamentals(self, symbol):
        return {"roe": 0.2}

    def get_quarterly_financials(self, symbol):
        return {
            "Total Revenue": {"2026-06-30": 120.0, "2025-06-30": 100.0},
            "Net Income": {"2026-06-30": 20.0, "2025-06-30": 15.0},
        }

    def get_quarterly_balance_sheet(self, symbol):
        return {
            "Stockholders Equity": {"2026-06-30": 500.0},
            "Total Debt": {"2026-06-30": 100.0},
        }

    def get_quarterly_cashflow(self, symbol):
        return {"Operating Cash Flow": {"2026-06-30": 25.0}}

    def get_cashflow(self, symbol):
        return {"Operating Cash Flow": {"2026-03-31": 90.0}}


def _engine(detailed: bool) -> FeatureEngine:
    stub = _StubProvider(detailed)
    stack = ProviderStack(
        primary=stub, providers={"stub": stub}, capabilities=stub.capabilities
    )
    from screener.config import load_config

    cfg = load_config(overrides={"providers": {"nse": {"enabled": False}}})
    return FeatureEngine(stack, cfg)


def test_fundamentals_derived_populated_when_capability_present(benchmark):
    engine = _engine(detailed=True)
    df = make_uptrend()
    ctx = FeatureContext(benchmark=benchmark)
    features = engine.compute_symbol("TEST", df, ctx, industry="Chemicals")
    derived = features["fundamentals_derived"]
    assert derived is not None
    assert derived["fundamental_coverage_pct"] == 100.0
    assert derived["revenue_margin_trend"] is not None
    assert derived["revenue_margin_trend"]["revenue"] == [100.0, 120.0]


def test_fundamentals_derived_absent_without_detailed_capability(benchmark):
    engine = _engine(detailed=False)
    df = make_uptrend()
    ctx = FeatureContext(benchmark=benchmark)
    features = engine.compute_symbol("TEST", df, ctx, industry="Chemicals")
    assert features["fundamentals_derived"] is None
