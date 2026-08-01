"""Shared outcome walker — THE level-crossing engine.

monitor.py (positions you hold) and history.py (picks the system made)
previously walked price bars with slightly different semantics
(institutional review §17). Both now use this single, pessimistic walker:
within a bar, the stop is checked before the target.
"""
from __future__ import annotations

import pandas as pd


def walk_levels(since: pd.DataFrame, stop: float | None,
                t1: float | None, t2: float | None) -> dict:
    """Walk bars chronologically; return the first decisive crossing.

    -> {"status": "stop" | "stop_after_t1" | "t2" | None,
        "hit_t1": bool, "t1_date": str|None, "exit_date": str|None,
        "exit_price": float|None}
    """
    hit_t1 = False
    t1_date = None
    for ts, bar in since.iterrows():
        if stop is not None and float(bar["low"]) <= stop:
            return {"status": "stop_after_t1" if hit_t1 else "stop",
                    "hit_t1": hit_t1, "t1_date": t1_date,
                    "exit_date": str(ts.date()), "exit_price": stop}
        if t1 is not None and not hit_t1 and float(bar["high"]) >= t1:
            hit_t1 = True
            t1_date = str(ts.date())
        if t2 is not None and float(bar["high"]) >= t2:
            return {"status": "t2", "hit_t1": True, "t1_date": t1_date,
                    "exit_date": str(ts.date()), "exit_price": t2}
    return {"status": None, "hit_t1": hit_t1, "t1_date": t1_date,
            "exit_date": None, "exit_price": None}
