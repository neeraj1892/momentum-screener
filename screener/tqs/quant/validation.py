"""Historical validation & drift detection — Epic B.

Walk-forward splits, out-of-sample discrimination, calibration curves,
lift, PSI drift. All pure functions over (scores, outcomes) — no I/O,
no knowledge of persistence or presentation.
"""
from __future__ import annotations

import random

from .calibration import lookup
from .correlation import spearman


def walk_forward_split(
    rows: list[dict], embargo_days: int = 60, holdout_frac: float = 0.3
) -> tuple:
    """rows sorted-able by 'date' (YYYY-MM-DD).

    Regression: `embargo_days` used to BE the holdout width (the most
    recent N calendar days became holdout) with no purge gap at all — a
    train row picked right at the boundary can have its outcome resolve
    (per-row `resolved_on`, set by recalibrate.build_dataset) inside the
    holdout window, leaking test information into training. Reuses
    narrative/backtest.py's purge_and_split: holdout = trailing
    `holdout_frac` of DATES; `embargo_days` is now purely the purge gap —
    any train row whose outcome resolves within `embargo_days` of the
    holdout start is dropped, not trained on."""
    if not rows:
        return [], []
    from ...narrative.backtest import purge_and_split

    train, holdout, _meta = purge_and_split(
        rows,
        resolved_date_of=lambda r: r.get("resolved_on"),
        embargo_days=embargo_days,
        holdout_frac=holdout_frac,
    )
    return train, holdout


def oos_ic(scores: list[float], outcomes: list[bool]) -> float:
    rho = spearman(scores, [1.0 if o else 0.0 for o in outcomes])
    return round(rho, 4) if rho == rho else 0.0


def bootstrap_ic_ci(
    scores: list[float], outcomes: list[bool],
    n_trials: int = 1000, seed: int = 42, ci: float = 0.90,
) -> dict:
    """Bootstrap CI on the holdout IC (resamples (score, outcome) pairs
    with replacement, recomputing IC each time). The holdout gate compares
    this CI's LOWER bound against the incumbent — a bare point estimate
    can beat the incumbent by chance alone on a small holdout."""
    n = len(scores)
    if n < 10:
        return {"low": None, "high": None, "point": None, "n_trials": n_trials}
    point = oos_ic(scores, outcomes)
    rng = random.Random(seed)
    idx = range(n)
    boot_ics = []
    for _ in range(n_trials):
        sample = [rng.choice(idx) for _ in range(n)]
        boot_ics.append(oos_ic([scores[i] for i in sample], [outcomes[i] for i in sample]))
    boot_ics.sort()
    alpha = (1 - ci) / 2
    low = boot_ics[max(0, int(alpha * n_trials))]
    high = boot_ics[min(n_trials - 1, int((1 - alpha) * n_trials))]
    return {"low": round(low, 4), "high": round(high, 4), "point": point,
            "n_trials": n_trials}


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
