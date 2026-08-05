"""Phase 8 invariants — the calibration/sycophancy critique, enforced at CI:
no false-certain scores, short-term trend agrees with the primary scenario by
construction, and the action verb is always labelled an uncalibrated heuristic.
"""

from pathlib import Path

import pytest

from screener.config import load_config
from screener.indicators.engine import compute_snapshot
from screener.narrative import analyze_narrative
from screener.narrative.validate import validate_narrative
from tests.conftest import make_bull_benchmark, make_downtrend, make_uptrend

ROOT = Path(__file__).resolve().parent.parent.parent


def _analyze(df):
    cfg = load_config()
    bench = make_bull_benchmark(len(df))
    snap = compute_snapshot(df, bench, cfg)
    return analyze_narrative("TEST", df, bench, snap, cfg)


RESULTS = [_analyze(make_uptrend()), _analyze(make_downtrend())]


@pytest.mark.parametrize("n", RESULTS)
def test_no_exposed_score_hits_the_extremes(n):
    for score in (
        n.confluence_score,
        n.evidence_score,
        n.narrative_score,
        n.structural_quality,
        n.wave_confidence * 100,
        n.risk_score,
    ):
        assert 5 <= score <= 95


@pytest.mark.parametrize("n", RESULTS)
def test_no_trend_horizon_is_bare_unknown(n):
    assert "Unknown" not in (n.trend_long, n.trend_intermediate, n.trend_short)


@pytest.mark.parametrize("n", RESULTS)
def test_validator_reports_zero_violations(n):
    assert validate_narrative(n) == []


@pytest.mark.parametrize("n", RESULTS)
def test_short_term_trend_matches_primary_scenario(n):
    primary = n.scenarios[0]
    if n.trend_short == "Uptrend":
        assert primary["name"] == "Continuation"
    elif n.trend_short == "Downtrend":
        assert primary["name"] == "Continued decline"


@pytest.mark.parametrize("n", RESULTS)
def test_action_is_always_labelled_uncalibrated(n):
    assert n.action_calibrated is False
    assert n.action_disclaimer
    assert "not backtested" in n.action_disclaimer
    # the composed narrative always carries the qualifier
    assert "heuristic" in n.narrative_text
    assert "not backtested" in n.narrative_text


def test_cli_and_dashboard_render_the_qualifier():
    """Both surfaces emit the same 'heuristic · not backtested' tag, driven by
    action_calibrated — the verb can never render naked."""
    cli = (ROOT / "screener/cli.py").read_text(encoding="utf-8")
    html = (ROOT / "screener/web/static/index.html").read_text(encoding="utf-8")
    assert "heuristic · not backtested" in cli
    assert "heuristic · not backtested" in html
    # the dashboard renders all three trend chips unconditionally, so a
    # long-up / short-down divergence is always visible, never collapsed
    assert "_chip('Long-term'" in html
    assert "_chip('Short-term'" in html
    # the wave-leg classifier never claims to be a validated Elliott count
    assert "Wave leg (heuristic)" in html
    assert "<b>Elliott" not in html


def test_divergence_stays_visible_and_coherent():
    """A long-term-up / short-term-down read produces both directions plus a
    conflict note — the ambiguity is surfaced, not collapsed to one verb."""
    from screener.narrative.trend import trend_status
    from screener.narrative.waves import Pivot, WaveLeg
    import pandas as pd

    leg = WaveLeg(
        Pivot(pd.Timestamp("2024-01-01"), 100.0, "high"),
        Pivot(pd.Timestamp("2024-01-05"), 95.0, "low"),
        "down",
        "corrective",
        -5.0,
        None,
    )
    views = {
        "monthly": {"direction": "up", "stage": 2},
        "weekly": {"direction": "up", "stage": 2},
        "daily": {"direction": "down", "stage": 2},
    }
    t = trend_status(views, leg)
    assert t["long_term"] == "Uptrend"
    assert t["short_term"] == "Downtrend"
    assert t["conflict_note"]
