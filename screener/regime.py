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

import pandas as pd

from .indicators.engine import ema  # noqa: F401  (re-export for callers)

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
