"""value_momentum must SCORE every tradable name and rank by match_quality
instead of hard-rejecting on the value/trend gates (free fundamental data is
too thin to gate on) — while still flagging exactly what each name missed and
keeping tradability/risk as hard rejects."""

from __future__ import annotations

import pytest

from screener.config import load_config
from screener.core.features import FeatureContext, FeatureEngine
from screener.data.providers import build_provider_stack
from screener.strategies.value_momentum import ValueMomentumStrategy
from tests.test_platform import StubProvider


@pytest.fixture
def pcfg():
    return load_config(overrides={"universe": {"refresh_constituents": False}})


def _features(pcfg, symbol="RELIANCE"):
    stub = StubProvider()
    stack = build_provider_stack(pcfg, override_primary=stub)
    engine = FeatureEngine(stack, pcfg)
    ctx = FeatureContext(benchmark=stub.bench, sector_rs={}, shareholding={})
    feats = engine.compute_symbol(symbol, stub.data[symbol], ctx, industry="IT")
    feats["name"] = symbol
    return feats, ctx


def test_value_momentum_always_scores_with_match_quality_and_flags(pcfg):
    feats, ctx = _features(pcfg)
    cand = ValueMomentumStrategy(pcfg).evaluate(feats, ctx)
    assert cand["status"] == "candidate"
    assert cand["match_quality"] in {"full", "value-only", "trend-only", "weak"}
    assert cand["score"]["match_quality"] == cand["match_quality"]
    assert isinstance(cand["flags"], list)
    assert cand["explanation"]["flags"] == cand["flags"]


def test_value_momentum_no_longer_hard_rejects_a_non_uptrend(pcfg):
    """The old code returned status='rejected' at the trend gate. Now a name
    that is NOT in an uptrend is still scored (as a value-only/weak match),
    penalised below a full match, and flagged 'not in an uptrend'."""
    feats, ctx = _features(pcfg)
    strat = ValueMomentumStrategy(pcfg)
    full = strat.evaluate(feats, ctx)

    feats["ema_alignment"] = {
        **feats["ema_alignment"],
        "aligned": False,
        "failures": ["price below 50-EMA"],
    }
    downgraded = strat.evaluate(feats, ctx)

    assert downgraded["status"] == "candidate"
    assert downgraded["match_quality"] != "full"
    assert any("not in an uptrend" in f for f in downgraded["flags"])
    # penalty multiplier makes the non-trending read rank below the full match
    assert downgraded["score"]["total"] < full["score"]["total"]
