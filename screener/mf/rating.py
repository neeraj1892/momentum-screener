"""Three horizon ratings for a fund, from its NAV history.

Each rating returns a labelled bucket, a 0-100 numeric score, a raw-`factors`
dict, and a `contributions` dict whose weighted points sum to the score (parity
with the equity factor breakdowns; lets the UI show "why").

Label buckets follow the product spec (short-term: Strong/Improving/Neutral/Weak).
The equity `narrative.rating.build_rating` machinery is stage/evidence-specific
to price structure and isn't reusable on a 1-D NAV series, so we mirror its
*idea* (one label from a fixed ordinal vocabulary) rather than its internals.
"""

from __future__ import annotations

import pandas as pd

from . import metrics as m

# Ordinal label ladders, best -> worst, indexed by the same score thresholds.
_SHORT_LABELS = ["Strong", "Improving", "Neutral", "Weak"]
_LONG_LABELS = ["Strong", "Steady", "Neutral", "Weak"]
_SECTOR_LABELS = ["Leading", "Improving", "Neutral", "Lagging"]
# score >= t[i] -> labels[i]; must be descending and same length-1 as labels.
_THRESHOLDS = [70.0, 55.0, 40.0]


def _label(score: float, labels: list[str]) -> str:
    for t, lab in zip(_THRESHOLDS, labels):
        if score >= t:
            return lab
    return labels[-1]


def _norm(x: float | None, lo: float, hi: float) -> float:
    """Clamp x into [lo, hi] and scale to [0, 1]; None -> 0.5 (neutral)."""
    if x is None:
        return 0.5
    return min(1.0, max(0.0, (x - lo) / (hi - lo)))


def _uptrend_signal(nav: pd.Series, window: int = 50) -> float:
    """1.0 if NAV is above its short MA and rising, 0.0 if below and falling,
    else 0.5. Cheap short-trend proxy (no OHLC available)."""
    if len(nav) < window + 5:
        return 0.5
    ma = nav.rolling(window).mean()
    above = nav.iloc[-1] > ma.iloc[-1]
    rising = ma.iloc[-1] > ma.iloc[-window // 2]
    if above and rising:
        return 1.0
    if not above and not rising:
        return 0.0
    return 0.5


def _rating(
    score: float, labels: list[str], factors: dict, contributions: dict
) -> dict:
    return {
        "label": _label(score, labels),
        "score": round(score, 2),
        "factors": factors,
        "contributions": {k: round(v, 2) for k, v in contributions.items()},
    }


def short_term_rating(nav: pd.Series) -> dict:
    """Momentum-weighted: 3m/6m trailing return + short-trend. Analogue of the
    equity momentum strategy (weeks-to-months horizon)."""
    tr = m.trailing_returns(nav)
    trend = _uptrend_signal(nav)
    contributions = {
        "mom_3m": 45.0 * _norm(tr["ret_3m_pct"], -10, 30),
        "mom_6m": 35.0 * _norm(tr["ret_6m_pct"], -10, 40),
        "short_trend": 20.0 * trend,
    }
    score = sum(contributions.values())
    factors = {
        "ret_3m_pct": tr["ret_3m_pct"],
        "ret_6m_pct": tr["ret_6m_pct"],
        "uptrend": trend,
    }
    return _rating(score, _SHORT_LABELS, factors, contributions)


def long_term_rating(nav: pd.Series, rf: float = 0.0) -> dict:
    """Risk-adjusted multi-year: CAGR + rolling-return consistency + Sortino +
    drawdown protection. Analogue of the equity compounder screen."""
    tr = m.trailing_returns(nav)
    rc = m.rolling_consistency(nav)
    rk = m.risk_metrics(nav, rf=rf)
    cagr = tr["cagr_5y_pct"] if tr["cagr_5y_pct"] is not None else tr["cagr_3y_pct"]
    contributions = {
        "cagr": 40.0 * _norm(cagr, 0, 25),
        "consistency": 20.0 * _norm(rc["rolling_1y_consistency_pct"], 40, 100),
        "sortino": 20.0 * _norm(rk["sortino"], 0, 3),
        "drawdown": 20.0 * _norm(rk["max_drawdown_pct"], -60, -10),
    }
    score = sum(contributions.values())
    factors = {
        "cagr_pct": cagr,
        "rolling_1y_consistency_pct": rc["rolling_1y_consistency_pct"],
        "sortino": rk["sortino"],
        "max_drawdown_pct": rk["max_drawdown_pct"],
    }
    return _rating(score, _LONG_LABELS, factors, contributions)


def rank_sectors(sector_momentum: dict[str, float]) -> list[dict]:
    """Sectors ranked by momentum, descending. Each: {sector, momentum, rank}
    (1 = strongest). Mirrors the relative-strength ranking in
    `sector_intelligence` but at the AMFI-category/name-derived-sector level."""
    ordered = sorted(sector_momentum.items(), key=lambda kv: kv[1], reverse=True)
    return [
        {"sector": s, "momentum": round(float(mom), 2), "rank": i + 1}
        for i, (s, mom) in enumerate(ordered)
    ]


def sector_rotation_rating(sector: str, sector_momentum: dict[str, float]) -> dict:
    """Cross-sectional rank of the fund's sector across all sectors, by relative
    momentum. Emits the leading sectors and the fund's own rank."""
    ranked = rank_sectors(sector_momentum)
    n = len(ranked)
    by_sector = {r["sector"]: r for r in ranked}
    if sector not in by_sector or n == 0:
        return _rating(
            50.0,
            _SECTOR_LABELS,
            {
                "sector": sector,
                "rank": None,
                "n_sectors": n,
                "leaders": [r["sector"] for r in ranked[:3]],
            },
            {"rank_percentile": 50.0},
        )
    rank = by_sector[sector]["rank"]
    # percentile: rank 1 (best) -> ~1.0, rank n (worst) -> ~1/n
    percentile = (n - rank + 1) / n
    score = 100.0 * percentile
    factors = {
        "sector": sector,
        "sector_momentum": by_sector[sector]["momentum"],
        "rank": rank,
        "n_sectors": n,
        "leaders": [r["sector"] for r in ranked[:3]],
    }
    return _rating(score, _SECTOR_LABELS, factors, {"rank_percentile": score})
