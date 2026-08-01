"""Deterministic weight calibration — Epic B.

Per TQS_DESIGN.md §6: block weights = rank Information Coefficient with
James–Stein-style shrinkage toward equal weights and a 2× cap. The method
is registered by name so future deterministic calibrators plug in without
touching the engine.
"""
from __future__ import annotations

from .correlation import spearman


def ic_shrinkage_weights(block_ranks: list[dict[str, float]],
                         outcomes: list[bool], n0: int = 300,
                         cap_multiple: float = 2.0) -> dict:
    """block_ranks: one {block: rank} per resolved training row."""
    blocks = sorted({b for row in block_ranks for b in row})
    n = len(outcomes)
    y = [1.0 if o else 0.0 for o in outcomes]
    ics = {}
    for b in blocks:
        series = [row.get(b) for row in block_ranks]
        rho = spearman(series, y)
        ics[b] = round(rho, 4) if rho == rho else 0.0

    raw = {b: max(ics[b], 0.0) for b in blocks}   # negative signal earns 0
    total = sum(raw.values())
    equal = 1.0 / len(blocks)
    lam = n / (n + n0)                             # shrinkage intensity
    weights = {b: lam * (raw[b] / total if total else equal)
                  + (1 - lam) * equal for b in blocks}

    cap = cap_multiple * equal                     # no block dominates
    for b in blocks:
        weights[b] = min(weights[b], cap)
    s = sum(weights.values())
    weights = {b: round(w / s, 6) for b, w in weights.items()}
    return {"method": "ic_shrinkage", "weights": weights, "ics": ics,
            "n": n, "n0": n0, "lambda": round(lam, 4),
            "cap_multiple": cap_multiple}


def sensitivity_report(block_ranks: list[dict[str, float]],
                       outcomes: list[bool],
                       n0_grid=(150, 300, 600)) -> dict:
    """How much do fitted weights move across shrinkage priors? Large
    movement = the data is not yet decisive (design §6 validation plan)."""
    fits = {n0: ic_shrinkage_weights(block_ranks, outcomes, n0)["weights"]
            for n0 in n0_grid}
    blocks = sorted(next(iter(fits.values())))
    spread = {b: round(max(f[b] for f in fits.values())
                       - min(f[b] for f in fits.values()), 4)
              for b in blocks}
    return {"n0_grid": list(n0_grid), "weight_spread": spread,
            "max_spread": max(spread.values()) if spread else 0.0}


CALIBRATORS = {"ic_shrinkage": ic_shrinkage_weights}
