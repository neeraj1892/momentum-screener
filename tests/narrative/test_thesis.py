import pytest

from screener.config import load_config
from screener.indicators.engine import compute_snapshot
from screener.narrative import analyze_narrative
from tests.conftest import make_bull_benchmark, make_downtrend, make_uptrend

_THESIS_KEYS = {
    "overall_rating",
    "recommended_action",
    "opportunity_rating",
    "stage",
    "health",
    "wave_context",
    "primary_thesis",
    "biggest_risk",
    "ideal_entry",
    "invalidation_level",
    "overall_confidence",
}


def _analyze(df):
    cfg = load_config()
    bench = make_bull_benchmark(len(df))
    snap = compute_snapshot(df, bench, cfg)
    return analyze_narrative("TEST", df, bench, snap, cfg)


RESULTS = [_analyze(make_uptrend()), _analyze(make_downtrend())]


@pytest.mark.parametrize("n", RESULTS)
def test_thesis_summary_has_all_eleven_keys_non_empty(n):
    assert len(_THESIS_KEYS) == 11
    assert set(n.thesis_summary) == _THESIS_KEYS
    for key, value in n.thesis_summary.items():
        assert value not in (None, "", []), f"{key} is empty"


@pytest.mark.parametrize("n", RESULTS)
def test_thesis_summary_values_are_not_recomputed(n):
    ts = n.thesis_summary
    assert ts["overall_rating"] == n.rating
    assert ts["recommended_action"] == n.action
    assert ts["opportunity_rating"] == n.opportunity["opportunity_rating"]
    assert ts["stage"] == n.stage
    assert ts["health"] == n.stage_health.get("stage_health")
    assert ts["wave_context"] == n.primary_wave
    assert ts["primary_thesis"] == n.rating_rationale.get("why")
    assert ts["ideal_entry"] == n.entry
    assert ts["invalidation_level"] == n.rating_rationale.get("invalidation")
    assert ts["overall_confidence"] == n.narrative_score


@pytest.mark.parametrize("n", RESULTS)
def test_why_this_stock_has_at_most_three_entries(n):
    assert len(n.why_this_stock) <= 3


@pytest.mark.parametrize("n", RESULTS)
def test_no_calibration_claim_leaks_onto_new_fields(n):
    assert n.action_calibrated is False
