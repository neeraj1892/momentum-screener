"""Market regime assessment — SINGLE engine.

The 7-class MarketRegimeEngine (core/regime_engine.py) is the one source
of truth. `assess_regime` is a thin compatibility mapper for the scan
pipeline's two-mode (momentum/value) world:

    Strong Bull / Bull  -> "bull"    -> momentum mode
    Sideways / Correction -> "caution" -> momentum mode (confidence haircut)
    Bear                -> "bear"    -> value mode

The legacy binary regime logic was deleted (institutional review §15) —
two regime engines guaranteed drift.
"""
from __future__ import annotations

import logging

import pandas as pd

from .indicators.engine import ema  # noqa: F401  (re-export for callers)

log = logging.getLogger(__name__)

_TREND_TO_LEGACY = {"Strong Bull": "bull", "Bull": "bull",
                    "Sideways": "caution", "Correction": "caution",
                    "Bear": "bear"}


def assess_regime(benchmark: pd.DataFrame, cfg,
                  breadth_pct: float | None = None) -> dict:
    """Legacy-shaped regime dict, computed by the 7-class engine."""
    from .core.regime_engine import MarketRegimeEngine
    full = MarketRegimeEngine(cfg).classify(benchmark, breadth_pct)
    label = _TREND_TO_LEGACY[full["trend_regime"]]
    mode = "value" if (label == "bear" and bool(cfg.regime.enabled)) \
        else "momentum"
    return {
        "label": label,
        "mode": mode,
        "trend_regime": full["trend_regime"],
        "vol_regime": full["vol_regime"],
        "benchmark_close": full["benchmark_close"],
        "ema50": full["ema50"],
        "ema200": full["ema200"],
        "breadth_pct": full["breadth_pct"],
        "confidence": full["confidence"],
        "notes": full["notes"],
    }


def compute_breadth(histories: dict[str, pd.DataFrame]) -> float | None:
    """% of symbols whose latest close is above their 200 EMA."""
    if not histories:
        return None
    above = total = 0
    for df in histories.values():
        if len(df) < 200:
            continue
        total += 1
        if float(df["close"].iloc[-1]) > float(ema(df["close"], 200).iloc[-1]):
            above += 1
    return above / total * 100 if total else None


def index_distribution_days(benchmark: pd.DataFrame, lookback: int = 25) -> int:
    """Index-level distribution-day count (plan 11 step 24): the same
    definition `filters/risk.py::risk_vetoes` already applies per-stock —
    a session down >=0.2% on volume above its own 50-day average — adapted
    to the benchmark index instead of a single stock."""
    tail = benchmark.tail(lookback + 1)
    chg = tail["close"].pct_change()
    vol_avg = benchmark["volume"].rolling(50).mean().tail(lookback + 1)
    return int(((chg < -0.002) & (tail["volume"] > vol_avg)).sum())


def follow_through_day(
    benchmark: pd.DataFrame,
    lookback: int = 25,
    min_gain_pct: float = 1.7,
    min_rally_day: int = 4,
) -> dict:
    """Classic Wyckoff/O'Neil follow-through day (plan 11 step 24): a
    >= `min_gain_pct`% up day on volume higher than the prior session,
    occurring on day `min_rally_day`+ of an attempted rally off a recent
    low. Deterministic: the "attempted rally" low is the lowest close in
    the trailing `lookback` window; day count runs from there."""
    tail = benchmark.tail(lookback + 1)
    if len(tail) < min_rally_day + 2:
        return {"detected": False, "date": None, "rally_day": None}
    closes = tail["close"]
    low_pos = int(closes.to_numpy().argmin())
    ret_pct = closes.pct_change() * 100
    volume = tail["volume"]
    for i in range(low_pos + min_rally_day, len(tail)):
        if ret_pct.iloc[i] >= min_gain_pct and volume.iloc[i] > volume.iloc[i - 1]:
            return {
                "detected": True,
                "date": str(tail.index[i].date()),
                "rally_day": i - low_pos,
            }
    return {"detected": False, "date": None, "rally_day": None}


def compute_sector_rs(histories: dict[str, pd.DataFrame],
                      industries: dict[str, str],
                      benchmark: pd.DataFrame, period: int) -> dict[str, float]:
    """Equal-weight sector return minus benchmark return over `period`
    sessions, in percentage points. Deterministic."""
    bench_close = benchmark["close"]
    if len(bench_close) <= period:
        return {}
    bench_ret = float(bench_close.iloc[-1] / bench_close.iloc[-period - 1] - 1)

    by_sector: dict[str, list[float]] = {}
    for sym, df in histories.items():
        close = df["close"]
        if len(close) <= period:
            continue
        ret = float(close.iloc[-1] / close.iloc[-period - 1] - 1)
        by_sector.setdefault(industries.get(sym, "Unknown"), []).append(ret)

    return {sector: round((sum(rets) / len(rets) - bench_ret) * 100, 2)
            for sector, rets in sorted(by_sector.items()) if rets}


def fii_dii_tilt(flows: dict | None, cfg) -> dict:
    """Net FII flow read as a mild regime TILT (plan 11 step 34) — a
    single day's institutional flow is noisy, so this is a confidence
    adjustment, not a hard regime override. Threshold is a literature
    prior, uncalibrated (labelled as such wherever surfaced). This is the
    first real consumer of `get_fii_dii_flows()` — previously fetched
    into `FeatureContext.fii_dii_flows` and read by nothing."""
    if not flows or not flows.get("fii") or flows["fii"].get("net") is None:
        return {
            "tilt": "unknown",
            "net_fii_cr": None,
            "reason": "no FII/DII data available",
        }
    net_cr = float(flows["fii"]["net"])
    threshold = float(cfg.regime.get("fii_dii_bearish_threshold_cr", 1000))
    if net_cr <= -threshold:
        tilt = "bearish"
        reason = f"FII net selling Rs {abs(net_cr):,.0f} Cr (heuristic · not backtested)"
    elif net_cr >= threshold:
        tilt = "bullish"
        reason = f"FII net buying Rs {net_cr:,.0f} Cr (heuristic · not backtested)"
    else:
        tilt = "neutral"
        reason = f"FII flow Rs {net_cr:+,.0f} Cr — within normal range"
    return {"tilt": tilt, "net_fii_cr": round(net_cr, 1), "reason": reason}


def apply_fii_dii_tilt(regime: dict, flows: dict | None, cfg) -> dict:
    """Returns a NEW regime dict (never mutates `regime`) with
    `fii_dii_tilt` attached and, on a strongly bearish reading, a
    confidence haircut + note (plan 11 step 34)."""
    out = dict(regime)
    info = fii_dii_tilt(flows, cfg)
    out["fii_dii_tilt"] = info
    if info["tilt"] == "bearish" and "confidence" in out and out["confidence"] is not None:
        haircut = float(cfg.regime.get("fii_dii_bearish_confidence_haircut", 0.9))
        out["confidence"] = round(out["confidence"] * haircut, 2)
        out["notes"] = list(out.get("notes", [])) + [
            f"{info['reason']} — regime confidence haircut applied"
        ]
    return out


def compute_sector_rs_enriched(
    histories: dict[str, pd.DataFrame],
    industries: dict[str, str],
    benchmark: pd.DataFrame,
    period: int,
    index_fetch_fn=None,
) -> tuple[dict[str, float], set[str]]:
    """`compute_sector_rs`'s constituent-derived numbers, overridden with
    REAL NSE-sector-index-based numbers where available (plan 11 step
    32) — a drop-in richer replacement wherever `compute_sector_rs`'s
    output was consumed (the momentum RS blend, sector.blend, the Reco
    Analyzer's standalone sector component), without changing that
    consumer's contract (still a flat {industry: pp vs Nifty} dict).

    `index_fetch_fn` is the provider's `get_index_ohlcv` when the
    'sector_indices' capability is present, else None — old behavior
    (equal-weight constituent averaging only), unchanged.

    Returns `(values, index_sourced)` — `index_sourced` names which keys
    in `values` came from a genuine NSE sector index rather than
    constituent averaging (plan 11 review remediation step 20). Without
    this, a consumer gating on "enough peers to avoid a self-referential
    score" (the circularity concern that's real for constituent
    averaging) had no way to tell the two apart, and wrongly applied that
    gate to index-sourced values too — discarding a valid index number
    below the peer floor while stating a reason ("sector strength
    unavailable — only N peer(s)") that was false for that value."""
    base = compute_sector_rs(histories, industries, benchmark, period)
    index_sourced: set[str] = set()
    if index_fetch_fn is not None:
        from .sector_intelligence import compute_sector_index_rs

        try:
            index_rs = compute_sector_index_rs(index_fetch_fn, benchmark, period)
        except Exception:
            log.warning(
                "sector index enrichment failed; using constituent-derived "
                "sector RS only", exc_info=True
            )
            index_rs = {}
        # SECTOR_INDEX_TICKERS is keyed lowercase; `base`'s keys carry
        # whatever case the universe data used (e.g. "Financial
        # Services") — match case-insensitively so the richer number
        # actually overrides the constituent-derived one instead of
        # silently sitting alongside it under a different-cased key.
        lower_to_actual = {k.lower(): k for k in base}
        for industry_lower, val in index_rs.items():
            actual_key = lower_to_actual.get(industry_lower, industry_lower)
            base[actual_key] = val
            index_sourced.add(actual_key)
    return base, index_sourced
