"""Outcome definitions — Epic A.

'Success' is an abstraction supplied per strategy, never assumed by the
scoring engine. Definitions resolve a recorded pick + its price history
into True / False / None (unresolved), reusing the shared outcome walker.
New strategies register new definitions here (or via entry configuration)
without touching the scoring engine.
"""
from __future__ import annotations

from abc import ABC, abstractmethod

import pandas as pd

from ..core.outcomes import walk_levels
from .domain import OutcomeSpec


class OutcomeDefinition(ABC):
    name: str = "base"

    @abstractmethod
    def resolve(self, pick: dict, df: pd.DataFrame) -> bool | None:
        """True = success, False = failure, None = not yet resolvable."""


class Target1BeforeStop(OutcomeDefinition):
    """Default for plan-emitting strategies: T1 touched before the stop,
    inside the pick's exit window."""
    name = "target1_before_stop"

    def resolve(self, pick: dict, df: pd.DataFrame) -> bool | None:
        since = df.loc[df.index > pd.Timestamp(pick["picked_on"])]
        if since.empty:
            return None
        walk = walk_levels(since,
                           pick.get("stop_loss"),
                           pick.get("target_1"), pick.get("target_1"))
        if walk["status"] == "t2":                     # t1==t2 here
            return True
        if walk["status"] in ("stop", "stop_after_t1"):
            return bool(walk["hit_t1"])
        window_end = (pick.get("exit_window") or [None, None])[1]
        if window_end and str(df.index[-1].date()) > str(window_end):
            return bool(walk["hit_t1"])                # window over: did T1 hit?
        return None                                    # still open


class PositiveReturnAfterNDays(OutcomeDefinition):
    """Alternative definition: close-to-close return positive after N sessions."""
    name = "positive_return_after_n_days"

    def resolve(self, pick: dict, df: pd.DataFrame) -> bool | None:
        n = int((pick.get("outcome_params") or {}).get("days", 20))
        since = df.loc[df.index > pd.Timestamp(pick["picked_on"])]
        if len(since) < n:
            return None
        entry = float(pick["entry_price"])
        return bool(float(since["close"].iloc[n - 1]) > entry)


_DEFINITIONS: dict[str, OutcomeDefinition] = {
    d.name: d for d in (Target1BeforeStop(), PositiveReturnAfterNDays())
}


def register(defn: OutcomeDefinition) -> None:
    _DEFINITIONS[defn.name] = defn


def get_definition(spec: OutcomeSpec | str) -> OutcomeDefinition:
    name = spec.definition if isinstance(spec, OutcomeSpec) else spec
    if name not in _DEFINITIONS:
        raise KeyError(f"unknown outcome definition '{name}'")
    return _DEFINITIONS[name]
