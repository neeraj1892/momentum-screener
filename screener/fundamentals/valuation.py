"""Valuation context (plan 11 step 31): PE percentile vs a stock's own
price history, PE vs sector median, PEG, and the implied-exit-multiple
check the Reco Analyzer uses to sanity-check a recommendation's target
price — "what PE does this target assume, and has the stock ever actually
traded there?"

PE-history proxy, honestly labelled: yfinance does not expose point-in-time
historical EPS, so a genuine historical trailing-PE series (price(t) /
EPS(t)) isn't available from this provider — only a single current
trailing EPS figure (`get_fundamentals`'s `eps`). The proxy here holds
that EPS constant and divides the stock's own long-history CLOSE series by
it. That is mathematically just the price series rescaled by a constant,
so it answers a narrower question than a true historical PE series would:
"at TODAY's earnings level, has this stock's price ever traded at the
multiple implied by this target?" It is explicitly NOT a claim about what
the multiple actually was at each past date (EPS has changed over time) —
every caller must keep the "proxy" framing, never present it as exact.
"""

from __future__ import annotations

import pandas as pd


def pe_history_proxy(
    long_df: pd.DataFrame | None, trailing_eps: float | None
) -> list[float] | None:
    if long_df is None or long_df.empty or not trailing_eps or trailing_eps <= 0:
        return None
    return (long_df["close"] / trailing_eps).tolist()


def pe_percentile(
    long_df: pd.DataFrame | None,
    trailing_eps: float | None,
    current_pe: float | None = None,
    pctl: float = 90.0,
    min_history: int = 30,
) -> dict | None:
    """{"percentile": current PE's percentile rank within its own PE-proxy
    history, "p<pctl>": the proxy series' value at that percentile, "n":
    history length} — or None if trailing EPS/history is unusable or too
    thin (< `min_history` sessions) to call a percentile at all."""
    series = pe_history_proxy(long_df, trailing_eps)
    if not series or len(series) < min_history:
        return None
    ref_pe = current_pe if current_pe is not None else series[-1]
    rank_pct = sum(1 for v in series if v <= ref_pe) / len(series) * 100
    sorted_series = sorted(series)
    idx = min(int(len(sorted_series) * pctl / 100), len(sorted_series) - 1)
    return {
        "percentile": round(rank_pct, 1),
        f"p{int(pctl)}": round(sorted_series[idx], 2),
        "n": len(series),
    }


def implied_exit_pe(
    target_price: float | None, trailing_eps: float | None
) -> float | None:
    """The PE multiple a target price assumes, given today's trailing EPS."""
    if not target_price or not trailing_eps or trailing_eps <= 0:
        return None
    return round(target_price / trailing_eps, 2)


def peg_ratio(pe: float | None, eps_growth: float | None) -> float | None:
    """PEG = PE / EPS growth rate (expressed as a whole number, e.g. 15 for
    15%, the conventional PEG convention). None when PE or growth is
    missing/non-positive — PEG is undefined for a flat or shrinking
    business, not "very cheap"."""
    if pe is None or eps_growth is None or eps_growth <= 0:
        return None
    return round(pe / (eps_growth * 100), 2)


def pe_vs_sector_median(pe: float | None, peer_pes: list[float]) -> dict | None:
    """{"sector_median_pe":, "vs_sector_pct":, "n_peers":} — None if PE or
    the peer list is missing. Caller is responsible for gating on a
    minimum peer count (same `min_sector_peers` convention already used
    for sector relative strength, to avoid a self-referential "median")."""
    if pe is None or not peer_pes:
        return None
    sorted_peers = sorted(peer_pes)
    n = len(sorted_peers)
    median = (
        sorted_peers[n // 2]
        if n % 2
        else (sorted_peers[n // 2 - 1] + sorted_peers[n // 2]) / 2
    )
    if median <= 0:
        return None
    return {
        "sector_median_pe": round(median, 2),
        "vs_sector_pct": round((pe / median - 1) * 100, 1),
        "n_peers": n,
    }
