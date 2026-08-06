import pandas as pd
import pytest

from screener.config import load_config
from screener.core.features import FeatureContext, FeatureEngine, available_features
from screener.core.regime_engine import MarketRegimeEngine
from screener.core.risk import RiskEngine, return_correlation, size_position
from screener.data.provider import MarketDataProvider
from screener.data.providers import ProviderStack, build_provider_stack
from screener.platform import QuantPlatform
from screener.strategies import build_strategies
from tests.conftest import (
    make_bear_benchmark,
    make_bull_benchmark,
    make_downtrend,
    make_healthy_uptrend,
    make_ohlcv,
    make_value_setup,
)


class StubProvider(MarketDataProvider):
    name = "stub"
    capabilities = frozenset({"eod_prices", "fundamentals_basic"})

    def __init__(self, bench=None):
        self.bench = bench if bench is not None else make_bull_benchmark()
        self.data = {
            "RELIANCE": make_healthy_uptrend(seed=7),
            "WIPRO": make_healthy_uptrend(seed=10),
            "TCS": make_value_setup(),
            "INFY": make_downtrend(seed=9),
        }

    def get_ohlcv(self, s, l):
        if s not in self.data:
            raise LookupError(s)
        return self.data[s]

    def get_benchmark_ohlcv(self, l):
        return self.bench

    def get_fundamentals(self, s):
        return {
            "pe": 18.0,
            "roe": 0.18,
            "profit_margin": 0.12,
            "operating_cash_flow": 1e9,
            "eps_growth": 0.08,
            "revenue_growth": 0.07,
            "debt_to_equity_pct": 30.0,
            "institutional_holding": 0.25,
        }


@pytest.fixture
def pcfg():
    return load_config(overrides={"universe": {"refresh_constituents": False}})


SYMS = ["RELIANCE", "WIPRO", "TCS", "INFY"]


# ------------------------------------------------------------- providers ---


def test_provider_stack_default(pcfg):
    stack = build_provider_stack(pcfg)
    assert stack.primary.name == "yfinance"
    assert "eod_prices" in stack.capabilities
    assert "fundamentals_basic" in stack.capabilities
    assert stack.pending == []


def test_unimplemented_provider_is_pending_not_fatal():
    cfg = load_config(overrides={"providers": {"zerodha_kite": {"enabled": True}}})
    stack = build_provider_stack(cfg)
    assert "zerodha_kite" in stack.pending
    assert "intraday_prices" not in stack.capabilities  # stays dark


def test_feature_availability_follows_capabilities():
    full = available_features(frozenset({"eod_prices", "fundamentals_basic"}))
    assert "fundamental_quality" in full and "snapshot" in full
    lean = available_features(frozenset({"eod_prices"}))
    assert "fundamental_quality" not in lean
    assert "delivery_pct" not in full  # nobody supplies it yet


class QuarterlyDetailStub(StubProvider):
    """StubProvider that also declares fundamentals_detailed and tracks
    whether get_quarterly_financials was called."""

    capabilities = frozenset(
        {"eod_prices", "fundamentals_basic", "fundamentals_detailed"}
    )

    def __init__(self, bench=None):
        super().__init__(bench)
        self.quarterly_calls = 0

    def get_fundamentals(self, s):
        fund = dict(super().get_fundamentals(s))
        fund["eps_growth"] = 0.02  # yfinance's understated .info figure
        return fund

    def get_quarterly_financials(self, s):
        self.quarterly_calls += 1
        return {
            "Diluted EPS": {"2026-06-30": 2.75, "2025-06-30": 1.0},  # +175% yoy
            "Total Revenue": {"2026-06-30": 1200.0, "2025-06-30": 1000.0},
        }


def test_compute_symbol_corrects_eps_growth_when_flag_on():
    cfg = load_config(overrides={"fundamentals": {"correct_eps_from_quarterly": True}})
    stub = QuarterlyDetailStub()
    stack = ProviderStack(primary=stub, capabilities=stub.capabilities)
    engine = FeatureEngine(stack, cfg)
    ctx = FeatureContext(benchmark=stub.get_benchmark_ohlcv(0))
    feats = engine.compute_symbol("RELIANCE", stub.data["RELIANCE"], ctx)
    assert stub.quarterly_calls == 1
    assert feats["fundamentals_raw"]["eps_growth"] == 1.75
    assert feats["earnings_growth"]["eps_growth"] == 1.75


def test_compute_symbol_skips_eps_correction_when_flag_off():
    """`correct_eps_from_quarterly` gates the EPS-correction READING of
    quarterly_financials only. Since plan 11 step 30, the same statement is
    also fetched once (and reused, not double-fetched — see
    `test_compute_symbol_corrects_eps_growth_when_flag_on`) by the
    derived-fundamentals layer whenever `fundamentals_detailed` is a
    capability, independent of this flag."""
    cfg = load_config(overrides={"fundamentals": {"correct_eps_from_quarterly": False}})
    stub = QuarterlyDetailStub()
    stack = ProviderStack(primary=stub, capabilities=stub.capabilities)
    engine = FeatureEngine(stack, cfg)
    ctx = FeatureContext(benchmark=stub.get_benchmark_ohlcv(0))
    feats = engine.compute_symbol("RELIANCE", stub.data["RELIANCE"], ctx)
    assert stub.quarterly_calls == 1
    assert feats["fundamentals_raw"]["eps_growth"] == 0.02
    assert feats["fundamentals_derived"]["revenue_margin_trend"] is not None


class DeliveryStub(MarketDataProvider):
    """Secondary provider supplying only delivery_data — never primary."""

    name = "delivery_stub"
    capabilities = frozenset({"delivery_data"})

    def get_ohlcv(self, s, l):
        raise NotImplementedError

    def get_benchmark_ohlcv(self, l):
        raise NotImplementedError

    def get_fundamentals(self, s):
        raise NotImplementedError

    def get_delivery_data(self, symbol):
        return {"date": "2026-08-01", "pct": 62.5}


def test_provider_for_routes_to_secondary_for_missing_capability(pcfg):
    stub = StubProvider()
    delivery = DeliveryStub()
    stack = ProviderStack(
        primary=stub,
        providers={"stub": stub, "delivery_stub": delivery},
        capabilities=stub.capabilities | delivery.capabilities,
    )
    assert stack.provider_for("delivery_data") is delivery
    assert stack.provider_for("fundamentals_basic") is stub
    assert stack.provider_for("options_chain") is None


def test_compute_symbol_populates_delivery_pct_when_secondary_supplies_it(pcfg):
    stub = StubProvider()
    delivery = DeliveryStub()
    stack = ProviderStack(
        primary=stub,
        providers={"stub": stub, "delivery_stub": delivery},
        capabilities=stub.capabilities | delivery.capabilities,
    )
    engine = FeatureEngine(stack, pcfg)
    ctx = FeatureContext(benchmark=stub.get_benchmark_ohlcv(0))
    feats = engine.compute_symbol("RELIANCE", stub.data["RELIANCE"], ctx)
    assert feats["delivery_pct"] == {"date": "2026-08-01", "pct": 62.5}


def test_compute_symbol_omits_delivery_pct_when_capability_absent(pcfg):
    stub = StubProvider()
    stack = ProviderStack(primary=stub, capabilities=stub.capabilities)
    engine = FeatureEngine(stack, pcfg)
    ctx = FeatureContext(benchmark=stub.get_benchmark_ohlcv(0))
    feats = engine.compute_symbol("RELIANCE", stub.data["RELIANCE"], ctx)
    assert "delivery_pct" not in feats


class FiiDiiStub(MarketDataProvider):
    """Secondary provider supplying only fii_dii_flows (market-wide)."""

    name = "fii_dii_stub"
    capabilities = frozenset({"fii_dii_flows"})

    def get_ohlcv(self, s, l):
        raise NotImplementedError

    def get_benchmark_ohlcv(self, l):
        raise NotImplementedError

    def get_fundamentals(self, s):
        raise NotImplementedError

    def get_fii_dii_flows(self):
        return {"date": "2026-08-01", "fii": {"net": 100.0}, "dii": {"net": -50.0}}


def test_build_context_populates_fii_dii_flows_when_secondary_supplies_it(pcfg):
    stub = StubProvider()
    flows = FiiDiiStub()
    stack = ProviderStack(
        primary=stub,
        providers={"stub": stub, "fii_dii_stub": flows},
        capabilities=stub.capabilities | flows.capabilities,
    )
    engine = FeatureEngine(stack, pcfg)
    ctx = engine.build_context({"RELIANCE": stub.data["RELIANCE"]}, {"RELIANCE": "IT"})
    assert ctx.fii_dii_flows == {
        "date": "2026-08-01",
        "fii": {"net": 100.0},
        "dii": {"net": -50.0},
    }


def test_build_context_fii_dii_flows_none_when_capability_absent(pcfg):
    stub = StubProvider()
    stack = ProviderStack(primary=stub, capabilities=stub.capabilities)
    engine = FeatureEngine(stack, pcfg)
    ctx = engine.build_context({}, {})
    assert ctx.fii_dii_flows is None


# ---------------------------------------------------------- regime engine ---


def test_regime_engine_classes(pcfg):
    eng = MarketRegimeEngine(pcfg)
    bull = eng.classify(make_bull_benchmark())
    assert bull["trend_regime"] in ("Bull", "Strong Bull")
    bear = eng.classify(make_bear_benchmark())
    assert bear["trend_regime"] == "Bear"
    flat = eng.classify(make_ohlcv(days=400, daily_drift=0.0, daily_vol=0.004, seed=3))
    assert flat["trend_regime"] in ("Sideways", "Correction", "Bear")
    wild = eng.classify(make_ohlcv(days=400, daily_drift=0.001, daily_vol=0.03, seed=5))
    assert wild["vol_regime"] == "High Volatility"
    calm = eng.classify(
        make_ohlcv(days=400, daily_drift=0.0008, daily_vol=0.003, seed=6)
    )
    assert calm["vol_regime"] == "Low Volatility"


def test_regime_breadth_downgrade(pcfg):
    eng = MarketRegimeEngine(pcfg)
    strong = eng.classify(make_bull_benchmark(), breadth_pct=80.0)
    weak = eng.classify(make_bull_benchmark(), breadth_pct=20.0)
    order = ["Strong Bull", "Bull", "Sideways", "Correction", "Bear"]
    assert order.index(weak["trend_regime"]) > order.index(strong["trend_regime"])


# ------------------------------------------------------------- strategies ---


def test_strategies_declare_gating(pcfg):
    strategies = build_strategies(
        load_config(
            overrides={
                "universe": {"refresh_constituents": False},
                "strategies": {
                    s: {"enabled": True}
                    for s in ("swing", "breakout", "mean_reversion", "trend_following")
                },
            }
        )
    )
    assert set(strategies) == {
        "momentum",
        "value",
        "value_momentum",  # enabled-by-default, unvalidated (see config.yaml)
        "swing",
        "breakout",
        "mean_reversion",
        "trend_following",
        "intraday",
    }
    # value requires fundamentals -> disabled without that capability
    ok, missing = strategies["value"].feature_status(
        available_features(frozenset({"eod_prices"}))
    )
    assert not ok and "fundamental_quality" in missing
    # momentum inactive in Bear
    ok, reason = strategies["momentum"].regime_status(
        {"trend_regime": "Bear", "vol_regime": "Normal"}
    )
    assert not ok and "Bear" in reason
    # value active in Bear
    ok, _ = strategies["value"].regime_status(
        {"trend_regime": "Bear", "vol_regime": "Normal"}
    )
    assert ok
    # intraday switched off in High Volatility
    ok, reason = strategies["intraday"].regime_status(
        {"trend_regime": "Bull", "vol_regime": "High Volatility"}
    )
    assert not ok


def test_strategy_disable_flag():
    cfg = load_config(overrides={"strategies": {"breakout": {"enabled": False}}})
    assert "breakout" not in build_strategies(cfg)


def test_make_candidate_sets_status_so_platform_filter_admits_it(pcfg):
    """Regression: platform.py only keeps candidates with status=='candidate'.
    make_candidate() previously omitted that key, so every strategy that
    builds its candidate via make_candidate (breakout, intraday,
    mean_reversion, swing, trend_following) could never produce a pick."""
    strategies = build_strategies(
        load_config(
            overrides={
                "universe": {"refresh_constituents": False},
                "strategies": {
                    s: {"enabled": True}
                    for s in ("swing", "breakout", "mean_reversion", "trend_following")
                },
            }
        )
    )
    make_candidate_users = {
        "breakout",
        "intraday",
        "mean_reversion",
        "swing",
        "trend_following",
    }
    assert make_candidate_users <= set(strategies)
    features = {
        "symbol": "RELIANCE",
        "industry": "IT",
        "snapshot": {
            "beta": 1.1,
            "atr_pct": 2.0,
            "volatility_ann": 25.0,
            "adtv_crore": 50.0,
        },
    }
    for name in make_candidate_users:
        cand = strategies[name].make_candidate(
            features,
            total=75.0,
            components={"x": 75.0},
            weights={"x": 1.0},
            trade_plan={"stop_loss": 100.0},
            why=["why"],
            risks=["risk"],
        )
        assert cand.get("status") == "candidate"


# ------------------------------------------------------------- risk engine ---


def test_size_position_math():
    s = size_position(
        entry=500, stop=490, capital=1_000_000, risk_pct=1.0, max_position_pct=20.0
    )
    # risk 10k / Rs10 per share = 1000 sh; value 5L > 2L cap -> 400 sh
    assert s["qty"] == 400
    assert s["position_value"] == 200000.0
    assert s["capital_at_risk"] == 4000.0


def test_correlation_flags_and_sector_caps(pcfg):
    risk = RiskEngine(pcfg)
    df = make_healthy_uptrend(seed=7)
    histories = {"A": df, "B": df.copy(), "C": make_downtrend(seed=9)}
    mk = lambda sym, sector, score: {
        "symbol": sym,
        "industry": sector,
        "strategy": "momentum",
        "score": {"total": score},
        "trade_plan": {"current_price": 500.0, "stop_loss": 480.0, "reward_risk": 2.0},
    }
    cands = [mk("A", "IT", 90), mk("B", "IT", 85), mk("C", "IT", 80)]
    pf = risk.build_portfolio(cands, histories)
    assert len(pf["positions"]) == 2  # sector cap = 2
    assert pf["excluded"][0]["symbol"] == "C"
    assert pf["correlation_flags"]  # A vs B identical
    assert pf["correlation_flags"][0]["correlation"] == 1.0
    assert return_correlation(df["close"], df["close"], 63) == 1.0


# ---------------------------------------------------------------- platform ---


def test_platform_end_to_end_bull(pcfg):
    platform = QuantPlatform(pcfg, provider_override=StubProvider())
    report = platform.run(symbols=SYMS)
    assert report["regime"]["trend_regime"] in ("Bull", "Strong Bull")
    assert report["providers"]["primary"] == "stub"
    strategies = report["strategies"]
    assert strategies["value"]["active"] is False  # wrong regime
    assert strategies["momentum"]["active"] is True
    picks = strategies["momentum"]["picks"]
    assert picks and all("factor_contributions" in p["score"] for p in picks)
    total_positions = len(report["portfolio"]["positions"])
    assert total_positions <= int(pcfg.risk_engine.max_total_positions)
    assert all("sizing" in p for p in report["portfolio"]["positions"])


def test_platform_end_to_end_bear(pcfg):
    platform = QuantPlatform(
        pcfg, provider_override=StubProvider(bench=make_bear_benchmark())
    )
    report = platform.run(symbols=SYMS)
    assert report["regime"]["trend_regime"] == "Bear"
    assert report["strategies"]["momentum"]["active"] is False
    assert report["strategies"]["value"]["active"] is True
    val_picks = report["strategies"]["value"]["picks"]
    assert any(p["symbol"] == "TCS" for p in val_picks)


def test_platform_deterministic(pcfg):
    r1 = QuantPlatform(pcfg, provider_override=StubProvider()).run(symbols=SYMS)
    r2 = QuantPlatform(pcfg, provider_override=StubProvider()).run(symbols=SYMS)
    r1.pop("generated"), r2.pop("generated")
    assert r1["portfolio"]["positions"] == r2["portfolio"]["positions"]
    assert r1["strategies"].keys() == r2["strategies"].keys()


def test_report_renders(pcfg):
    from screener.reporting.report import render_text

    report = QuantPlatform(pcfg, provider_override=StubProvider()).run(symbols=SYMS)
    text = render_text(report)
    assert "MARKET REGIME" in text and "PORTFOLIO" in text
    assert "Factor contributions" in text
