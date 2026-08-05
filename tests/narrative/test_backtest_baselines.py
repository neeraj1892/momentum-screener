"""Phase 4 tests (plan 10): baselines B0-B3, and pinning the tautology that
makes a marginal action-vs-stage comparison invalid outside Stage 2."""

from __future__ import annotations

from types import SimpleNamespace

from screener.config import load_config
from screener.narrative.backtest import baselines, edge_report
from screener.narrative.rating import build_action

CFG = load_config()
H = int(CFG.narrative_backtest.primary_horizon)


def _row(stage, action, rel, cost_adj=None, extra=None, date="2024-01-01"):
    d = {
        "date": date,
        "stage": stage,
        "action": action,
        f"rel_return_pct_h{H}": rel,
        f"cost_adj_rel_return_pct_h{H}": cost_adj if cost_adj is not None else rel,
    }
    if extra:
        d.update(extra)
    return d


def test_b0_label_sanity_is_approximately_zero_by_construction():
    # each "date" group of rows sums to zero relative return by construction
    rows = []
    for _ in range(4):
        for rel in (-2.0, -1.0, 0.0, 1.0, 2.0):
            rows.append(_row(stage=2, action="Hold", rel=rel))
    out = baselines(rows, CFG)
    assert abs(out["B0_label_sanity"]["mean_rel_return_pct"]) < 1e-9
    assert out["B0_label_sanity"]["n"] == len(rows)


def test_b1_stage_alone_reports_per_stage_means():
    rows = (
        [_row(1, "Watchlist", 1.0)] * 5
        + [_row(2, "Buy", 3.0)] * 5
        + [_row(3, "Reduce", -1.0)] * 5
        + [_row(4, "Avoid", -3.0)] * 5
    )
    out = baselines(rows, CFG)["B1_stage_alone"]["by_stage"]
    assert out[1]["mean_rel_return_pct"] == 1.0
    assert out[2]["mean_rel_return_pct"] == 3.0
    assert out[3]["mean_rel_return_pct"] == -1.0
    assert out[4]["mean_rel_return_pct"] == -3.0


def test_b2_action_within_stage2_separates_buy_hold_reduce():
    rows = (
        [_row(2, "Buy", rel=5.0, cost_adj=4.7)] * 10
        + [_row(2, "Hold", rel=1.0, cost_adj=0.7)] * 10
        + [_row(2, "Reduce", rel=-4.0, cost_adj=-4.3)] * 10
    )
    out = baselines(rows, CFG)["B2_action_within_stage2"]
    by_action = out["within_stage2_by_action"]
    assert by_action["Buy"]["mean_cost_adj_rel_return_pct"] > by_action["Hold"]["mean_cost_adj_rel_return_pct"]
    assert by_action["Hold"]["mean_cost_adj_rel_return_pct"] > by_action["Reduce"]["mean_cost_adj_rel_return_pct"]
    assert out["n_stage2"] == 30


def test_b2b_modulators_bucket_within_stage2():
    rows = [
        _row(2, "Buy", rel=2.0, cost_adj=2.0, extra={"trend_short": "Uptrend", "extended": False}),
        _row(2, "Hold", rel=-1.0, cost_adj=-1.0, extra={"trend_short": "Downtrend", "extended": True}),
    ]
    out = baselines(rows, CFG)["B2b_modulators"]
    assert set(out["trend_short"].keys()) == {"Uptrend", "Downtrend"}
    assert set(out["extended"].keys()) == {"False", "True"}


def test_b3_permutation_not_significant_on_near_equal_group_means():
    rows = []
    for i in range(30):
        action = ["Buy", "Hold", "Reduce"][i % 3]
        rows.append(_row(2, action, rel=float(i), cost_adj=float(i)))
    out = baselines(rows, CFG)["B3_permutation"]
    assert out["p_value"] > float(CFG.narrative_backtest.fdr_alpha)


def test_b3_permutation_significant_when_buy_genuinely_outperforms():
    rows = (
        [_row(2, "Buy", rel=10.0, cost_adj=10.0 + i * 0.01) for i in range(20)]
        + [_row(2, "Hold", rel=0.0, cost_adj=0.0 + i * 0.01) for i in range(20)]
        + [_row(2, "Reduce", rel=-8.0, cost_adj=-8.0 + i * 0.01) for i in range(20)]
    )
    out = baselines(rows, CFG)["B3_permutation"]
    assert out["p_value"] < float(CFG.narrative_backtest.fdr_alpha)


def _ctx(stage):
    return SimpleNamespace(stage=stage, snapshot={"close": 100.0, "sma150": 90.0, "high_52w": 120.0})


def test_action_is_provably_constant_within_stage_1_regardless_of_modulators():
    evidence = {"bullish": [], "bearish": []}
    actions = set()
    for trend in ("Uptrend", "Downtrend", "Sideways"):
        for corr in (None, {"classification": "Healthy Pullback"}, {"classification": "Distribution"}):
            result = build_action(_ctx(1), {"short_term": trend}, corr, {}, evidence, CFG)
            actions.add(result["action"])
    assert actions == {"Watchlist"}


def test_action_is_provably_constant_within_stage_3_regardless_of_modulators():
    evidence = {"bullish": [], "bearish": []}
    actions = set()
    for trend in ("Uptrend", "Downtrend", "Sideways"):
        for corr in (None, {"classification": "Healthy Pullback"}, {"classification": "Distribution"}):
            result = build_action(_ctx(3), {"short_term": trend}, corr, {}, evidence, CFG)
            actions.add(result["action"])
    assert actions == {"Reduce"}


def test_action_is_provably_constant_within_stage_4_regardless_of_modulators():
    evidence = {"bullish": [], "bearish": []}
    actions = set()
    for trend in ("Uptrend", "Downtrend", "Sideways"):
        for corr in (None, {"classification": "Healthy Pullback"}, {"classification": "Distribution"}):
            result = build_action(_ctx(4), {"short_term": trend}, corr, {}, evidence, CFG)
            actions.add(result["action"])
    assert actions == {"Avoid"}


def test_action_varies_within_stage_2_the_only_valid_marginal_stratum():
    evidence = {"bullish": [], "bearish": []}
    actions = set()
    for trend in ("Uptrend", "Downtrend"):
        for corr in (None, {"classification": "Distribution"}):
            result = build_action(_ctx(2), {"short_term": trend}, corr, {}, evidence, CFG)
            actions.add(result["action"])
    assert len(actions) > 1


# ---------------------------------------------------------------------------
# Phase 5 — edge_report (read-only; writes/mutates nothing)
# ---------------------------------------------------------------------------

EDGE_CFG = load_config(overrides={"narrative_backtest": {"min_resolved": 10, "min_independent_dates": 3}})
EH = int(EDGE_CFG.narrative_backtest.primary_horizon)


def _edge_row(date, stage, action, rel, factors, risk_score=50.0, dd=-5.0):
    return {
        "date": date,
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


def test_edge_report_header_and_perfectly_predictive_factor_has_top_ic():
    rows = []
    dates = [f"2024-01-{d:02d}" for d in range(1, 11)]
    for date in dates:
        for i in range(6):
            perfect = i % 2 == 0
            rel = 5.0 if perfect else -5.0
            factors = {"perfect": perfect, "noise": bool(i % 3 == 0)}
            action = "Buy" if perfect else "Hold"
            rows.append(_edge_row(date, stage=2, action=action, rel=rel, factors=factors))

    report = edge_report(rows, EDGE_CFG)

    assert report["insufficient_evidence"] is False
    header = report["header"]
    assert header["resolved_rows"] == len(rows)
    assert header["n_independent_dates"] == 10
    assert set(header["primary_hypotheses"]) == {
        "stage_separation",
        "action_within_stage2",
        "risk_vs_drawdown",
    }
    assert header["n_exploratory_results"] > 0

    factor_ic = report["exploratory"]["evidence_factors"]["results"]
    assert factor_ic["perfect"]["ic_spearman"] > 0.9
    assert abs(factor_ic["perfect"]["ic_spearman"]) > abs(factor_ic["noise"]["ic_spearman"] or 0)
    for block in report["exploratory"].values():
        assert block["label"] == "EXPLORATORY — not gating"


def test_edge_report_reports_insufficient_evidence_below_thresholds():
    rows = [_edge_row("2024-01-01", 2, "Buy", 1.0, {"perfect": True})]
    report = edge_report(rows, EDGE_CFG)
    assert report["insufficient_evidence"] is True
    assert "insufficient evidence" in report["note"]
