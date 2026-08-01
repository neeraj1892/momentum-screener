"""Normalization strategies — Epic B. Registry-driven and replaceable."""
from __future__ import annotations

import bisect


def percentile_rank(reference: list[float], x: float) -> float:
    """Share of reference values <= x, in [0, 1]. Deterministic."""
    if not reference:
        return 0.5
    return bisect.bisect_right(reference, x) / len(reference)


def zscore(reference: list[float], x: float) -> float:
    n = len(reference)
    if n < 2:
        return 0.0
    mean = sum(reference) / n
    var = sum((v - mean) ** 2 for v in reference) / (n - 1)
    return (x - mean) / var ** 0.5 if var > 0 else 0.0


def compress_reference(values: list[float], points: int = 101) -> list[float]:
    """Deterministic quantile compression of a reference distribution so
    artifacts stay small regardless of ledger size."""
    vals = sorted(v for v in values if v is not None and v == v)
    if len(vals) <= points:
        return vals
    step = (len(vals) - 1) / (points - 1)
    return [vals[round(i * step)] for i in range(points)]


NORMALIZERS = {"percentile_rank": percentile_rank, "zscore": zscore}
