"""Feature correlation & redundancy analysis — Epic B.

Measures what §4 of TQS_DESIGN.md only asserted: which features are
duplicates. Output is a *recommendation report* for the feature registry —
the analysis never silently rewires blocks.
"""
from __future__ import annotations


def spearman(a: list[float], b: list[float]) -> float:
    pairs = [(x, y) for x, y in zip(a, b) if x is not None and y is not None
             and x == x and y == y]
    n = len(pairs)
    if n < 10:
        return float("nan")

    def ranks(vals):
        order = sorted(range(n), key=lambda i: vals[i])
        r = [0.0] * n
        i = 0
        while i < n:
            j = i
            while j + 1 < n and vals[order[j + 1]] == vals[order[i]]:
                j += 1
            avg = (i + j) / 2 + 1
            for k in range(i, j + 1):
                r[order[k]] = avg
            i = j + 1
        return r

    ra, rb = ranks([p[0] for p in pairs]), ranks([p[1] for p in pairs])
    ma, mb = sum(ra) / n, sum(rb) / n
    num = sum((x - ma) * (y - mb) for x, y in zip(ra, rb))
    da = sum((x - ma) ** 2 for x in ra) ** 0.5
    db = sum((y - mb) ** 2 for y in rb) ** 0.5
    return num / (da * db) if da and db else float("nan")


def correlation_report(feature_series: dict[str, list[float]],
                       threshold: float = 0.7) -> dict:
    """Pairwise |Spearman| matrix + redundancy clusters (union-find)."""
    names = sorted(feature_series)
    matrix: dict[str, float] = {}
    parent = {n: n for n in names}

    def find(x):
        while parent[x] != x:
            parent[x] = parent[parent[x]]
            x = parent[x]
        return x

    for i, a in enumerate(names):
        for b in names[i + 1:]:
            rho = spearman(feature_series[a], feature_series[b])
            matrix[f"{a}|{b}"] = round(rho, 3) if rho == rho else None
            if rho == rho and abs(rho) >= threshold:
                parent[find(a)] = find(b)

    clusters: dict[str, list[str]] = {}
    for n in names:
        clusters.setdefault(find(n), []).append(n)
    redundant = sorted([sorted(v) for v in clusters.values() if len(v) > 1])
    return {"threshold": threshold, "pairs": matrix,
            "redundant_clusters": redundant,
            "recommendation": [
                f"features {c} move together (|rho|>={threshold}) — "
                "consider one block" for c in redundant]}
