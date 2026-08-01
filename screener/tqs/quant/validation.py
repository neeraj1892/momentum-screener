"""Historical validation & drift detection — Epic B.

Walk-forward splits, out-of-sample discrimination, calibration curves,
lift, PSI drift. All pure functions over (scores, outcomes) — no I/O,
no knowledge of persistence or presentation.
"""
from __future__ import annotations

from .calibration import lookup
from .correlation import spearman


def walk_forward_split(rows: list[dict], embargo_days: int = 60) -> tuple:
    """rows sorted-able by 'date' (YYYY-MM-DD). The most recent
    `embargo_days` calendar days form the holdout; the rest train."""
    if not rows:
        return [], []
    dated = sorted(rows, key=lambda r: r["date"])
    import datetime as dt
    last = dt.date.fromisoformat(dated[-1]["date"][:10])
    cut = (last - dt.timedelta(days=embargo_days)).isoformat()
    train = [r for r in dated if r["date"][:10] <= cut]
    holdout = [r for r in dated if r["date"][:10] > cut]
    return train, holdout


def oos_ic(scores: list[float], outcomes: list[bool]) -> float:
    rho = spearman(scores, [1.0 if o else 0.0 for o in outcomes])
    return round(rho, 4) if rho == rho else 0.0


def calibration_curve(scores: list[float], outcomes: list[bool],
                      table: dict) -> list[dict]:
    """Predicted vs realized per table bin — the accountability artifact."""
    buckets: dict[int, list[bool]] = {}
    bins = table.get("bins") or []
    for s, o in zip(scores, outcomes):
        b = lookup(table, s)
        if b is None:
            continue
        buckets.setdefault(bins.index(b), []).append(o)
    out = []
    for idx, obs in sorted(buckets.items()):
        pred = bins[idx]["rate"]
        real = sum(obs) / len(obs)
        out.append({"bin": idx, "predicted": round(pred, 4),
                    "realized": round(real, 4), "n": len(obs),
                    "gap": round(real - pred, 4)})
    return out


def lift(scores: list[float], outcomes: list[bool],
         top_share: float = 0.2) -> dict:
    if not scores:
        return {"top_rate": None, "base_rate": None, "lift": None}
    ranked = sorted(zip(scores, outcomes), key=lambda x: -x[0])
    k = max(int(len(ranked) * top_share), 1)
    top = [o for _, o in ranked[:k]]
    base = sum(outcomes) / len(outcomes)
    top_rate = sum(top) / len(top)
    return {"top_rate": round(top_rate, 4), "base_rate": round(base, 4),
            "lift": round(top_rate - base, 4), "top_n": k}


def psi(reference: list[float], current: list[float],
        n_bins: int = 10) -> float:
    """Population Stability Index between two score distributions."""
    if len(reference) < 20 or len(current) < 20:
        return 0.0
    ref = sorted(reference)
    edges = [ref[int(i * (len(ref) - 1) / n_bins)] for i in range(1, n_bins)]
    import math

    def shares(vals):
        counts = [0] * n_bins
        for v in vals:
            i = sum(1 for e in edges if v > e)
            counts[i] += 1
        return [max(c / len(vals), 1e-4) for c in counts]

    a, b = shares(reference), shares(current)
    return round(sum((y - x) * math.log(y / x) for x, y in zip(a, b)), 4)


def validation_report(train_scores, train_outcomes, hold_scores,
                      hold_outcomes, table) -> dict:
    return {
        "train_n": len(train_scores),
        "holdout_n": len(hold_scores),
        "holdout_ic": oos_ic(hold_scores, hold_outcomes),
        "calibration_curve": calibration_curve(hold_scores, hold_outcomes,
                                               table),
        "lift": lift(hold_scores, hold_outcomes),
        "score_drift_psi": psi(train_scores, hold_scores),
    }
