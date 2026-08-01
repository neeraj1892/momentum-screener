"""PlanBuilder — the single assembler for trade-plan dictionaries.

Seven modules used to hand-build the same dict shape by convention
(institutional review §17). All plan construction now flows through
`assemble_plan`, which owns the schema, the honesty rule (upside is never
inflated to a band floor; below-band setups are flagged for gates), the
date arithmetic, and the rounding.
"""
from __future__ import annotations

import pandas as pd


def assemble_plan(df, *, current_price: float, stop: float, raw_upside: float,
                  band_min: float, band_max: float,
                  hold_min: int, hold_max: int,
                  buy_zone: tuple[float, float],
                  entry: float | None = None,
                  entry_type: str | None = None,
                  extra: dict | None = None) -> dict:
    base = entry if entry is not None else current_price
    risk_pct = (base - stop) / base * 100 if base else 0.0
    # HONESTY RULE: cap at the band max, never lift to the band min.
    upside = min(raw_upside, band_max)
    below_band = raw_upside < band_min

    as_of = df.index[-1]
    entry_date = as_of + pd.tseries.offsets.BDay(1)
    exit_earliest = entry_date + pd.tseries.offsets.BDay(hold_min)
    exit_latest = entry_date + pd.tseries.offsets.BDay(hold_max)

    plan = {
        "as_of": str(as_of.date()),
        "entry_date": str(entry_date.date()),
        "current_price": round(current_price, 2),
        "buy_zone": (round(buy_zone[0], 2), round(buy_zone[1], 2)),
        "stop_loss": round(stop, 2),
        "risk_pct": round(risk_pct, 2),
        "target_1": round(base * (1 + upside * 0.6 / 100), 2),
        "target_2": round(base * (1 + upside / 100), 2),
        "expected_upside_pct": round(upside, 2),
        "upside_below_band": below_band,
        "reward_risk": round(upside / risk_pct, 2) if risk_pct > 0 else 0.0,
        "holding_period_days": f"{hold_min}-{hold_max}",
        "exit_window": (str(exit_earliest.date()), str(exit_latest.date())),
    }
    if entry is not None:
        plan["entry"] = round(entry, 2)
    if entry_type:
        plan["entry_type"] = entry_type
    if extra:
        plan.update(extra)
    return plan
