"""Phase 5 step 35 tests (plan 11): cross-sectional IC panel, and the two
honesty fixes in `_fit_evidence_weights` — sign-consistency (a check
LABELED bullish must show a positive IC to earn weight, not just a large
|IC|) and FDR discipline across the full factor sweep before any factor is
eligible for a fitted weight at all."""

from __future__ import annotations

import numpy as np
import pandas as pd

from screener.config import load_config
from screener.narrative.backtest import (
    _fit_evidence_weights,
    edge_report,
    fisher_z_mean,
)

EDGE_CFG = load_config(overrides={"narrative_backtest": {"min_resolved": 10, "min_independent_dates": 3}})
EH = int(EDGE_CFG.narrative_backtest.primary_horizon)


def _edge_row(date, stage, action, rel, factors, risk_score=50.0, dd=-5.0, regime="Bull"):
    return {
        "date": date,
        "regime": regime,
        "stage": stage,
        "action": action,
        "risk_score": risk_score,
        "evidence_factors": factors,
        "health": {"stage_health": 50.0},
        f"rel_return_pct_h{EH}": rel,
        f"cost_adj_rel_return_pct_h{EH}": rel,
        f"outperformed_h{EH}": rel > 0,
        f"max_drawdown_pct_h{EH}": dd,
    }


def _dated(base, offset_days):
    return str((pd.Timestamp(base) + pd.Timedelta(days=offset_days)).date())


# ---------------------------------------------------------------------------
# fisher_z_mean
# ---------------------------------------------------------------------------

def test_fisher_z_mean_is_bounded_and_differs_from_the_plain_mean():
    rhos = [0.9, 0.9, -0.9]
    plain = sum(rhos) / len(rhos)
    fz = fisher_z_mean(rhos)
    assert fz is not None
    assert -1.0 < fz < 1.0
    assert fz != plain


def test_fisher_z_mean_round_trips_a_single_value():
    v = fisher_z_mean([0.5])
    assert abs(v - 0.5) < 1e-9


# ---------------------------------------------------------------------------
# IC panel shape, wired into edge_report
# ---------------------------------------------------------------------------

def test_edge_report_includes_an_ic_panel_with_expected_shape():
    rows = []
    dates = [f"2024-01-{d:02d}" for d in range(1, 11)]
    for date in dates:
        for i in range(6):
            perfect = i % 2 == 0
            rel = 5.0 if perfect else -5.0
            factors = {"perfect": perfect, "noise": bool(i % 3 == 0)}
            action = "Buy" if perfect else "Hold"
            regime = "Bull" if i < 3 else "Bear"
            rows.append(_edge_row(date, 2, action, rel, factors, regime=regime))

    report = edge_report(rows, EDGE_CFG)
    panel = report["exploratory"]["ic_panel"]["results"]

    assert "perfect" in panel and "noise" in panel
    assert set(panel["perfect"].keys()) == {"by_horizon", "decay_curve"}

    h_key = f"h{EH}"
    cell = panel["perfect"]["by_horizon"][h_key]
    assert cell["mean_ic"] is not None and cell["mean_ic"] > 0.9
    assert cell["t_stat"] is not None
    assert "ic_ir" in cell  # None here is legitimate: a perfectly deterministic
    # per-date IC has zero cross-date variance, so the ratio is undefined
    assert cell["rolling_12m_ic"]
    assert cell["quantile_spread_q5_q1"]["mean_pct"] is not None
    assert cell["by_regime"]  # regime slice present since rows carry "regime"

    noise_cell = panel["noise"]["by_horizon"][h_key]
    assert abs(cell["mean_ic"]) > abs(noise_cell["mean_ic"] or 0)

    assert h_key in panel["perfect"]["decay_curve"]


# ---------------------------------------------------------------------------
# Sign-consistency: a deliberately anti-predictive "bullish"-labeled check
# ---------------------------------------------------------------------------

def test_fit_evidence_weights_zeroes_an_anti_predictive_bullish_labeled_factor():
    """`stage_2` is LABELED bullish (evidence.py BULLISH_CHECKS). Construct
    rows where it fires and STRONGLY predicts a NEGATIVE forward return —
    the opposite of its label. Weighting by abs(ic) (the old behavior)
    would hand this a large positive weight; the sign-consistency fix must
    zero it instead."""
    rng = np.random.default_rng(5)
    rows = []
    for d in range(30):
        date = _dated("2024-01-01", d * 25)
        for _k in range(10):
            fires = bool(rng.integers(0, 2))
            rel = (-6.0 if fires else 6.0) + rng.normal(0, 1.0)
            rows.append(
                {
                    "date": date,
                    "evidence_factors": {"stage_2": fires},
                    "rel_return_pct_h20": round(float(rel), 4),
                }
            )

    fit = _fit_evidence_weights(rows, 20, cadence_days=20, fdr_alpha=0.10)
    assert fit["weights"].get("stage_2", 0.0) == 0.0
    assert fit["train_ic"]["stage_2"] < -0.3  # genuinely, strongly anti-predictive


def test_fit_evidence_weights_upweights_a_genuinely_sign_consistent_bullish_factor():
    """The mirror-image case: `stage_2` fires and genuinely predicts a
    POSITIVE forward return, matching its bullish label — it should earn a
    nonzero weight."""
    rng = np.random.default_rng(6)
    rows = []
    for d in range(30):
        date = _dated("2024-01-01", d * 25)
        for _k in range(10):
            fires = bool(rng.integers(0, 2))
            rel = (6.0 if fires else -6.0) + rng.normal(0, 1.0)
            rows.append(
                {
                    "date": date,
                    "evidence_factors": {"stage_2": fires},
                    "rel_return_pct_h20": round(float(rel), 4),
                }
            )

    fit = _fit_evidence_weights(rows, 20, cadence_days=20, fdr_alpha=0.10)
    assert fit["weights"].get("stage_2", 0.0) > 0.0


# ---------------------------------------------------------------------------
# FDR discipline across the factor sweep
# ---------------------------------------------------------------------------

def test_fit_evidence_weights_is_fdr_disciplined_against_many_noise_factors():
    rng = np.random.default_rng(9)
    n_dates, n_noise = 30, 10
    rows = []
    for d in range(n_dates):
        date = _dated("2024-01-01", d * 25)
        for _k in range(10):
            factors = {f"noise_{j}": bool(rng.integers(0, 2)) for j in range(n_noise)}
            rel = rng.normal(0, 5.0)
            rows.append(
                {"date": date, "evidence_factors": factors, "rel_return_pct_h20": round(float(rel), 4)}
            )

    fit = _fit_evidence_weights(rows, 20, cadence_days=20, fdr_alpha=0.10)
    n_nonzero = sum(1 for w in fit["weights"].values() if w > 0)
    # under a pure global null, FDR should let through at most a small
    # handful of the 10 factors by chance — nowhere near "most of them"
    assert n_nonzero <= 2
