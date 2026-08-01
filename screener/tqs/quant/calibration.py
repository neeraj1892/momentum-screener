"""Probability calibration — Epic B.

Evidence score E -> P(success) via binned rates made monotone with PAVA
(pool-adjacent-violators — deterministic, constant-free). Bins merge until
each holds >= bin_min resolved outcomes.
"""
from __future__ import annotations

from ...core.utils import wilson_interval


def build_table(scores: list[float], outcomes: list[bool],
                bin_min: int = 30, n_bins: int = 10) -> dict:
    rows = sorted(zip(scores, outcomes))
    n = len(rows)
    if n < bin_min:
        return {"bins": [], "n": n,
                "base_rate": round(sum(outcomes) / n, 4) if n else None}

    # equal-count bins, then merge forward until every bin >= bin_min
    per = max(n // n_bins, 1)
    raw_bins = [rows[i:i + per] for i in range(0, n, per)]
    merged: list[list] = []
    for b in raw_bins:
        if merged and len(merged[-1]) < bin_min:
            merged[-1].extend(b)
        else:
            merged.append(list(b))
    if len(merged) > 1 and len(merged[-1]) < bin_min:
        merged[-2].extend(merged.pop())

    bins = [{"lo": b[0][0], "hi": b[-1][0], "n": len(b),
             "successes": sum(1 for _, o in b if o)} for b in merged]

    # PAVA: pool adjacent bins whose rates violate monotonicity
    i = 0
    while i < len(bins) - 1:
        r_i = bins[i]["successes"] / bins[i]["n"]
        r_j = bins[i + 1]["successes"] / bins[i + 1]["n"]
        if r_i > r_j:
            bins[i] = {"lo": bins[i]["lo"], "hi": bins[i + 1]["hi"],
                       "n": bins[i]["n"] + bins[i + 1]["n"],
                       "successes": bins[i]["successes"]
                                    + bins[i + 1]["successes"]}
            del bins[i + 1]
            i = max(i - 1, 0)
        else:
            i += 1

    for b in bins:
        b["rate"] = round(b["successes"] / b["n"], 4)
        lo, hi = wilson_interval(b["rate"], b["n"])
        b["interval"] = [round(lo, 4), round(hi, 4)]
    return {"bins": bins, "n": n,
            "base_rate": round(sum(outcomes) / n, 4)}


def lookup(table: dict, e: float) -> dict | None:
    """-> the bin covering evidence score e (clamped to edges)."""
    bins = table.get("bins") or []
    if not bins:
        return None
    for b in bins:
        if e <= b["hi"]:
            return b
    return bins[-1]
