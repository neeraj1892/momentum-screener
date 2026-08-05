from screener.config import load_config
from screener.indicators.engine import compute_snapshot
from screener.narrative import NarrativeResult, analyze_narrative
from screener.narrative.validate import validate_narrative
from tests.conftest import make_bull_benchmark, make_downtrend, make_uptrend


def _analyze(df, cfg):
    bench = make_bull_benchmark(len(df))
    snap = compute_snapshot(df, bench, cfg)
    return analyze_narrative("TEST", df, bench, snap, cfg)


def test_uptrend_produces_a_fully_populated_result():
    cfg = load_config()
    df = make_uptrend()
    result = _analyze(df, cfg)
    assert isinstance(result, NarrativeResult)
    assert result.stage == 2
    assert result.narrative_text
    assert result.scenarios
    assert result.rating
    assert 0 <= result.evidence_score <= 100
    assert 0 <= result.confluence_score <= 100
    assert 0 <= result.narrative_score <= 100
    assert 0 <= result.risk_score <= 100
    assert result.current_price == round(float(df["close"].iloc[-1]), 2)
    assert result.as_of == str(df.index[-1].date())
    assert result.entry and result.exit and result.timeline
    assert validate_narrative(result) == []


def test_downtrend_produces_bearish_rating():
    cfg = load_config()
    result = _analyze(make_downtrend(), cfg)
    assert result.stage == 4
    assert result.rating in ("Avoid", "High Risk", "Distribution")
    assert validate_narrative(result) == []


def test_short_history_returns_none():
    cfg = load_config()
    result = _analyze(make_uptrend(days=100), cfg)
    assert result is None


def test_disabled_config_returns_none():
    cfg = load_config()
    cfg._data["narrative"]["enabled"] = False
    result = _analyze(make_uptrend(), cfg)
    assert result is None
