""""Trade today?" panel (plan 11 step 24).

One deterministic verdict assembled entirely from engines that already
exist elsewhere — regime (`regime.py::assess_regime`), breadth
(`regime.py::compute_breadth`), index-level distribution days and a
follow-through-day flag (`regime.py`, both new in this step but adapted
from existing per-stock/O'Neil logic), and the circuit breaker
(`core/risk.py::circuit_breaker_status`). No new heavy computation — this
module only composes.

`new_entries_allowed` deliberately does NOT key off the regime label
(Bear regime already has its own value-mode strategy coverage designed to
operate in bear markets — see `test_regime_value.py`); it blocks only on
the circuit breaker or a genuinely extreme distribution-day count, so an
ordinary bear/caution regime is reported, not blocked.
"""
from __future__ import annotations

import pandas as pd

from .config import Config
from .core.risk import circuit_breaker_status
from .regime import follow_through_day, index_distribution_days


def build_trade_today(
    benchmark: pd.DataFrame,
    cfg: Config,
    regime: dict,
    breadth_pct: float | None,
    closed_returns: list[float] | None = None,
) -> dict:
    dist_days = index_distribution_days(benchmark)
    ftd = follow_through_day(benchmark)
    breaker = circuit_breaker_status(cfg.risk_engine, closed_returns or [])

    tt = cfg.trade_today if cfg.get("trade_today") else None
    dist_days_block = int(tt.dist_days_block) if tt and tt.get("dist_days_block") else 10

    reasons = []
    allowed = True
    if breaker["active"]:
        allowed = False
        reasons.append(f"circuit breaker active: {breaker['reason']}")
    if dist_days > dist_days_block:
        allowed = False
        reasons.append(
            f"{dist_days} index distribution days in the last 25 sessions "
            f"(block threshold {dist_days_block}) — heavy institutional selling"
        )
    if not reasons:
        reasons.append("no blockers — circuit breaker off, distribution-day count normal")

    return {
        "regime_label": regime.get("label"),
        "regime_mode": regime.get("mode"),
        "regime_confidence": regime.get("confidence"),
        "breadth_pct": round(breadth_pct, 1) if breadth_pct is not None else None,
        "distribution_days": dist_days,
        "distribution_days_block": dist_days_block,
        "follow_through_day": ftd,
        "circuit_breaker": breaker,
        "new_entries_allowed": allowed,
        "reasons": reasons,
    }
