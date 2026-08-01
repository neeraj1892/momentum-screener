"""Small shared numeric helpers (single source of truth)."""
from __future__ import annotations


def clamp(x: float, lo: float = 0.0, hi: float = 100.0) -> float:
    return max(lo, min(hi, x))


# Humility in presentation: two-decimal scores imply false precision.
# Grades communicate the same ranking with honest granularity.
_GRADES = [(90, "A+"), (80, "A"), (70, "B+"), (60, "B"),
           (50, "C+"), (40, "C"), (0, "D")]


def grade(score: float) -> str:
    for floor, g in _GRADES:
        if score >= floor:
            return g
    return "D"


def wilson_interval(p: float, n: int, z: float = 1.96) -> tuple[float, float]:
    """95% Wilson score interval for a proportion — shows the fog around
    every displayed probability instead of a falsely precise point."""
    if n <= 0:
        return (0.0, 1.0)
    denom = 1 + z * z / n
    centre = (p + z * z / (2 * n)) / denom
    half = z * ((p * (1 - p) / n + z * z / (4 * n * n)) ** 0.5) / denom
    return (max(centre - half, 0.0), min(centre + half, 1.0))


def config_fingerprint(cfg) -> str:
    """Short stable hash of the full config — stamped on reports so any
    result can be traced to the exact parameters that produced it."""
    import hashlib
    import json
    blob = json.dumps(cfg.as_dict(), sort_keys=True, default=str)
    return hashlib.sha256(blob.encode()).hexdigest()[:12]
