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
def test_no_stage_health_metric_hits_the_extremes(n):
    """Plan 11 review remediation step 21: stage_health.py clamped to
    0..100 while every sibling (evidence/opportunity/risk/waves) clamps to
    5..95 -- index.html's legend explicitly promises "capped at 95 ...
    keeps a false-certain 100/0 off screen" for these too."""
    assert n.stage_health  # non-empty for these fixtures
    for metric, score in n.stage_health.items():
        assert 5 <= score <= 95, f"{metric} = {score} outside 5..95"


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
    """Both surfaces tag the action verb with an honest calibration qualifier —
    it can never render naked. The qualifier is 3-state: 'not backtested' (no
    artifact — never tested), 'tested — no edge' (artifact exists but the
    `action` gate failed), or backtested-ok. The old binary 'heuristic · not
    backtested' is gone by design: it lied when the verb HAD been tested and
    merely showed no edge (plan 13 relabel)."""
    cli = (ROOT / "screener/cli.py").read_text(encoding="utf-8")
    html = (ROOT / "screener/web/static/index.html").read_text(encoding="utf-8")
    # all three honest states are reachable on both surfaces
    assert "not backtested" in cli and "not backtested" in html
    assert "tested — no edge" in cli and "tested — no edge" in html
    # the dashboard routes every action verb through the shared qualifier helper
    assert "function actionCalTag" in html
    assert "actionCalTag(n)" in html
    # the misleading old binary phrasing must never resurface
    assert "heuristic · not backtested" not in cli
    assert "heuristic · not backtested" not in html
    # the dashboard renders all three trend chips unconditionally, so a
    # long-up / short-down divergence is always visible, never collapsed
    assert "_chip('Long-term'" in html
    assert "_chip('Short-term'" in html
    # the wave-leg classifier never claims to be a validated Elliott count
    assert "Wave leg (heuristic)" in html
    assert "<b>Elliott" not in html


def test_vcp_multi_leg_has_a_production_caller():
    """Plan 11 review remediation step 23: `filters/patterns.py::
    vcp_multi_leg` used to be test-only while `strategies/breakout.py`
    still used the old single-ATR `volatility_contraction` proxy -- the
    README advertised multi-leg VCP detection that no production path
    reached. Cheap invariant: the detector's name must appear in the
    strategy module that's supposed to use it."""
    breakout_src = (ROOT / "screener/strategies/breakout.py").read_text(
        encoding="utf-8"
    )
    assert "vcp_multi_leg" in breakout_src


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
