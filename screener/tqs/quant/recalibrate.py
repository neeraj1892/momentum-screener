"""Recalibration orchestrator — Epic B.

Joins the evidence log with resolved pick-history outcomes, fits weights
and calibration tables on an anchored walk-forward window, validates on
the embargoed holdout, and activates new artifact versions ONLY if the
holdout gate passes (otherwise the incumbent stays and the attempt is
recorded). Rollback = re-activating any earlier artifact hash.

Success definition per pick comes from its recorded OutcomeSpec; the
default Target1BeforeStop resolves directly from ledger statuses.
"""
from __future__ import annotations

from datetime import datetime

from ..artifacts import ArtifactStore, EvidenceLog
from ..registry import FeatureRegistry
from .calibration import build_table
from .normalization import compress_reference, percentile_rank
from .validation import bootstrap_ic_ci, validation_report, walk_forward_split
from .weights import CALIBRATORS, sensitivity_report

_SUCCESS_STATUSES = {"target2_hit", "stopped_after_t1", "target1_hit"}
_FAILURE_STATUSES = {"stopped"}


def outcome_from_ledger(pick: dict) -> bool | None:
    """Resolve Target1BeforeStop from a ledger pick's recorded outcome."""
    status = pick.get("status")
    if status in _SUCCESS_STATUSES:
        return True
    if status in _FAILURE_STATUSES:
        return False
    if status == "expired":
        return bool(pick.get("outcome", {}).get("t1_date"))
    return None                                   # open / needs_update


def _resolved_on(pick: dict) -> str | None:
    """Best-known date the pick's outcome became knowable — used to purge
    train rows whose outcome would otherwise leak into the embargoed
    holdout window (walk_forward_split)."""
    status = pick.get("status")
    outcome = pick.get("outcome") or {}
    if status in ("target2_hit", "stopped", "stopped_after_t1"):
        return outcome.get("date")
    if status == "target1_hit":
        return outcome.get("t1_date")
    if status == "expired":
        win_end = (pick.get("exit_window") or [None, None])[1]
        return outcome.get("t1_date") or win_end
    return None


def build_dataset(evidence_log: EvidenceLog, ledger_picks: list[dict]) -> list[dict]:
    by_id = {p["id"]: p for p in ledger_picks}
    rows = []
    for pick_id, ev in evidence_log.rows().items():
        pick = by_id.get(pick_id)
        if pick is None:
            continue
        outcome = outcome_from_ledger(pick)
        if outcome is None:
            continue
        rows.append({"pick_id": pick_id, "strategy": ev["strategy"],
                     "date": pick["picked_on"], "evidence": ev["evidence"],
                     "outcome": outcome, "resolved_on": _resolved_on(pick)})
    return rows


def _references(rows: list[dict]) -> dict[str, dict[str, list[float]]]:
    """{block: {feature: compressed sorted reference values}}."""
    acc: dict[str, dict[str, list[float]]] = {}
    for r in rows:
        for block, feats in r["evidence"].items():
            for f, v in feats.items():
                if v is not None:
                    acc.setdefault(block, {}).setdefault(f, []).append(v)
    return {b: {f: compress_reference(vs) for f, vs in feats.items()}
            for b, feats in acc.items()}


def block_ranks(evidence: dict, references: dict) -> dict[str, float]:
    """Percentile-rank each feature vs reference; block = mean of ranks."""
    out = {}
    for block, feats in evidence.items():
        ranks = [percentile_rank(references.get(block, {}).get(f, []), v)
                 for f, v in feats.items()
                 if v is not None and references.get(block, {}).get(f)]
        if ranks:
            out[block] = sum(ranks) / len(ranks)
    return out


def evidence_score(branks: dict[str, float], weights: dict[str, float]) -> float:
    avail = {b: w for b, w in weights.items() if b in branks}
    total = sum(avail.values())
    if not total:
        return 0.5
    return sum(branks[b] * w for b, w in avail.items()) / total


def recalibrate(evidence_log: EvidenceLog, ledger_picks: list[dict],
                store: ArtifactStore, registry: FeatureRegistry,
                *, min_pooled: int = 100, min_per_strategy: int = 300,
                bin_min: int = 30, n0: int = 300, embargo_days: int = 60,
                min_holdout: int = 30,
                calibrator: str = "ic_shrinkage") -> dict:
    rows = build_dataset(evidence_log, ledger_picks)
    report: dict = {"generated": datetime.now().isoformat(timespec="seconds"),
                    "resolved_rows": len(rows), "activated": False}
    if len(rows) < min_pooled:
        report["reason"] = (f"insufficient evidence: {len(rows)} resolved "
                            f"rows < {min_pooled} required")
        return report

    train, holdout = walk_forward_split(rows, embargo_days)
    if len(train) < min_pooled or len(holdout) < min_holdout:
        report["reason"] = "insufficient rows after walk-forward split"
        return report

    references = _references(train)
    fit_calibrator = CALIBRATORS[calibrator]

    def fit_group(group_rows):
        branks = [block_ranks(r["evidence"], references) for r in group_rows]
        outs = [r["outcome"] for r in group_rows]
        wfit = fit_calibrator(branks, outs, n0)
        scores = [evidence_score(b, wfit["weights"]) for b in branks]
        table = build_table(scores, outs, bin_min)
        return wfit, table

    pooled_w, pooled_t = fit_group(train)
    strategy_tables, strategy_weights = {}, {}
    for strat in sorted({r["strategy"] for r in train}):
        srows = [r for r in train if r["strategy"] == strat]
        if len(srows) >= min_per_strategy:
            w, t = fit_group(srows)
            strategy_weights[strat], strategy_tables[strat] = w, t

    # holdout validation with the pooled fit (every strategy has coverage)
    h_branks = [block_ranks(r["evidence"], references) for r in holdout]
    h_scores = [evidence_score(b, pooled_w["weights"]) for b in h_branks]
    h_outs = [r["outcome"] for r in holdout]
    t_branks = [block_ranks(r["evidence"], references) for r in train]
    t_scores = [evidence_score(b, pooled_w["weights"]) for b in t_branks]
    val = validation_report(t_scores, [r["outcome"] for r in train],
                            h_scores, h_outs, pooled_t)
    report["validation"] = val
    report["sensitivity"] = sensitivity_report(
        [block_ranks(r["evidence"], references) for r in train],
        [r["outcome"] for r in train])

    # holdout gate: the CI LOWER BOUND must not be worse than the incumbent
    # — a bare point estimate can beat the incumbent by chance alone on a
    # small holdout (the exact failure mode this gate exists to prevent).
    ic_ci = bootstrap_ic_ci(h_scores, h_outs)
    report["validation"]["holdout_ic_ci"] = ic_ci
    incumbent_hash = store.latest_pointer("weights")
    incumbent_ic = -1.0
    if incumbent_hash:
        prev = store.get("weights", incumbent_hash) or {}
        incumbent_ic = prev.get("holdout_ic_ci_low", prev.get("holdout_ic", -1.0))
    if ic_ci["low"] is None or ic_ci["low"] < max(incumbent_ic, 0.0):
        report["reason"] = (f"holdout gate failed: IC CI lower bound "
                            f"{ic_ci['low']} < incumbent {max(incumbent_ic, 0.0)}")
        store.put("validation", report)          # attempts are recorded too
        return report

    weights_artifact = {
        "calibrator": calibrator, "pooled": pooled_w,
        "per_strategy": strategy_weights, "references": references,
        "feature_schema": registry.fingerprint,
        "holdout_ic": val["holdout_ic"],
        "holdout_ic_ci_low": ic_ci["low"],
        "train_window_end": train[-1]["date"], "n_train": len(train),
    }
    calib_artifact = {
        "pooled": pooled_t, "per_strategy": strategy_tables,
        "min_per_strategy": min_per_strategy,
        "feature_schema": registry.fingerprint,
    }
    w_hash = store.put("weights", weights_artifact)
    c_hash = store.put("calibration", calib_artifact)
    store.activate("weights", w_hash)
    store.activate("calibration", c_hash)
    store.put("validation", report)
    report.update(activated=True, weight_set=w_hash, calibration_table=c_hash)
    return report
