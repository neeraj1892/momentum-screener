"""Phase 7 tests (plan 10): fit on train only, gate on holdout. The
pure-noise case (gate fails, nothing written) matters more than the
predictive case — a leaky gate that always passes is the dangerous failure
mode this plan exists to prevent."""

from __future__ import annotations

import numpy as np
import pandas as pd

from screener.config import load_config
from screener.narrative.backtest import (
    fit,
    narrative_backtest_path,
    purge_and_split,
    run_fit_and_gate,
)


def _make_rows(n_dates, per_date, predictive, seed):
    rng = np.random.default_rng(seed)
    base = pd.Timestamp("2024-01-01")
    rows = []
    for d in range(n_dates):
        date = base + pd.Timedelta(days=d * 25)  # spacing > embargo_days, minimal purging
        for _k in range(per_date):
            real = bool(rng.integers(0, 2))
            noise_a = bool(rng.integers(0, 2))
            noise_b = bool(rng.integers(0, 2))
            if predictive:
                rel = (6.0 if real else -6.0) + rng.normal(0, 1.0)
            else:
                rel = rng.normal(0, 5.0)
            rows.append(
                {
                    "date": str(date.date()),
                    "stage": int(rng.integers(1, 5)),
                    "action": str(rng.choice(["Buy", "Hold", "Reduce", "Watchlist", "Avoid"])),
                    "risk_score": float(rng.uniform(5, 95)),
                    "evidence_factors": {"real": real, "noise_a": noise_a, "noise_b": noise_b},
                    "health": {"stage_health": float(rng.uniform(0, 100))},
                    "rel_return_pct_h20": round(float(rel), 4),
                    "cost_adj_rel_return_pct_h20": round(float(rel) - 0.3, 4),
                    "max_drawdown_pct_h20": float(-abs(rng.normal(5, 3))),
                    "exit_date_h20": str((date + pd.Timedelta(days=20)).date()),
                }
            )
    return rows


def _cfg(tmp_path):
    return load_config(
        overrides={
            "narrative_backtest": {
                "primary_horizon": 20,
                "horizons": [20],
                "min_resolved": 50,
                "min_independent_dates": 5,
                "holdout_frac": 0.3,
                "embargo_days": 20,
                "fdr_alpha": 0.10,
                "file": str(tmp_path / "narrative_backtest.json"),
            }
        }
    )


def test_fit_upweights_the_genuinely_predictive_factor(tmp_path):
    rows = _make_rows(n_dates=30, per_date=10, predictive=True, seed=1)
    cfg = _cfg(tmp_path)
    train_rows, _holdout_rows, _meta = purge_and_split(rows, cfg)
    weights = fit(train_rows, cfg)["evidence"]["weights"]
    assert weights.get("real", 0.0) > weights.get("noise_a", 0.0)
    assert weights.get("real", 0.0) > weights.get("noise_b", 0.0)
    assert weights.get("real", 0.0) > 0.0


def test_gate_passes_for_evidence_when_holdout_confirms_the_real_factor(tmp_path):
    rows = _make_rows(n_dates=30, per_date=10, predictive=True, seed=1)
    cfg = _cfg(tmp_path)
    result = run_fit_and_gate(rows, cfg)
    assert result["written"] is True
    assert result["artifact"]["per_component_calibrated"]["evidence"] is True
    assert narrative_backtest_path(cfg).exists()


def test_gate_fails_on_pure_noise_and_writes_nothing(tmp_path):
    rows = _make_rows(n_dates=30, per_date=10, predictive=False, seed=2)
    cfg = _cfg(tmp_path)
    result = run_fit_and_gate(rows, cfg)
    assert result["written"] is False
    assert not narrative_backtest_path(cfg).exists()


def test_insufficient_evidence_below_min_resolved_is_a_reachable_success(tmp_path):
    rows = _make_rows(n_dates=2, per_date=3, predictive=True, seed=3)
    cfg = _cfg(tmp_path)
    result = run_fit_and_gate(rows, cfg)
    assert result["written"] is False
    assert "insufficient evidence" in result["note"]
    assert not narrative_backtest_path(cfg).exists()


# ---------------------------------------------------------------------------
# Phase 8 — consumption: action_calibrated flips only on a valid, matching
# artifact; a stale config_hash falls back to priors with a warning.
# ---------------------------------------------------------------------------

def test_action_calibrated_flips_true_with_a_valid_matching_artifact(tmp_path):
    from screener.core.utils import config_fingerprint
    from screener.narrative.backtest import save_narrative_backtest
    from screener.narrative.context import NarrativeContext
    from screener.narrative.rating import build_action

    cfg = _cfg(tmp_path)
    save_narrative_backtest(
        {
            "config_hash": config_fingerprint(cfg),
            "per_component_calibrated": {"action": True, "evidence": False, "stage_health": False},
        },
        cfg,
    )

    ctx = NarrativeContext(
        stage=2, snapshot={"close": 105.0, "sma150": 100.0}, leg=None, confluence={"consistent": True}
    )
    result = build_action(ctx, {"short_term": "Uptrend"}, None, {}, {"bullish": [], "bearish": []}, cfg)
    assert result["calibrated"] is True


def test_no_artifact_pins_the_literature_prior_regression_values(tmp_path):
    from screener.narrative.context import NarrativeContext
    from screener.narrative.rating import build_action

    cfg = _cfg(tmp_path)  # narrative_backtest.file points at an empty tmp_path — no artifact exists
    ctx = NarrativeContext(
        stage=2, snapshot={"close": 105.0, "sma150": 100.0}, leg=None, confluence={"consistent": True}
    )
    result = build_action(ctx, {"short_term": "Uptrend"}, None, {}, {"bullish": [], "bearish": []}, cfg)
    assert result["calibrated"] is False
    assert result["action"] == "Buy"  # unchanged from the plan-09 priors


def test_stale_config_hash_falls_back_to_priors_with_a_logged_warning(tmp_path, caplog):
    import logging

    from screener.narrative.backtest import resolve_calibration, save_narrative_backtest

    cfg = _cfg(tmp_path)
    save_narrative_backtest(
        {"config_hash": "stale-hash-does-not-match", "per_component_calibrated": {"action": True}}, cfg
    )

    with caplog.at_level(logging.WARNING, logger="screener.narrative.backtest"):
        result = resolve_calibration(cfg)

    assert result is None
    assert any("stale" in rec.message for rec in caplog.records)
