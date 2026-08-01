"""Pick history: every pick the system issues is recorded and tracked to
its outcome — target hit, stopped, expired, or still open — with the full
original reasoning preserved so past calls are auditable.

Outcome evaluation is deterministic: walk the daily bars after the pick
date; stop is checked before target within a bar (pessimistic). A pick
past its exit window without reaching Target 2 is marked EXPIRED with a
review note; a pick past the minimum window with weak progress is flagged
NEEDS UPDATE (revise target/timeline or exit).
"""
from __future__ import annotations

import json
import threading
from pathlib import Path

import pandas as pd

OPEN_STATUSES = ("open", "target1_hit", "needs_update")
CLOSED_STATUSES = ("target2_hit", "stopped", "stopped_after_t1", "expired")


class PickHistory:
    def __init__(self, path: str | Path | None = None):
        from .paths import STATE_DIR, resolve
        self.path = resolve(path) if path is not None \
            else STATE_DIR / "pick_history.json"
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self._lock = threading.Lock()
        self._data = self._load()

    def _load(self) -> dict:
        if self.path.exists():
            try:
                return json.loads(self.path.read_text())
            except Exception:
                pass
        return {"picks": {}}

    def _save(self) -> None:
        from .paths import atomic_write_json
        atomic_write_json(self.path, self._data)

    # -- recording -----------------------------------------------------------

    def record(self, picks: list[dict], source: str,
               regime: dict | None = None) -> int:
        """Record scan/platform/daytrade picks. Dedupes on (source, symbol,
        as-of date) so re-running a scan the same day never duplicates."""
        added = 0
        with self._lock:
            for p in picks:
                plan = p.get("trade_plan", p)   # daytrade setups are flat
                as_of = plan.get("as_of")
                symbol = p.get("symbol")
                if not as_of or not symbol:
                    continue
                pick_id = f"{source}:{symbol}:{as_of}"
                if pick_id in self._data["picks"]:
                    continue
                exp = p.get("explanation", {})
                entry = plan.get("entry", plan.get("current_price"))
                self._data["picks"][pick_id] = {
                    "id": pick_id,
                    "source": source,
                    "symbol": symbol,
                    "name": p.get("name", ""),
                    "strategy": p.get("strategy", p.get("mode",
                                p.get("setup", source))),
                    "picked_on": as_of,
                    "entry_price": entry,
                    "stop_loss": plan.get("stop_loss"),
                    "target_1": plan.get("target_1", plan.get("target")),
                    "target_2": plan.get("target_2", plan.get("target")),
                    "exit_window": list(plan.get("exit_window", (None, None))),
                    "score": (p.get("score") or {}).get("total"),
                    "confidence": p.get("confidence"),
                    "regime_at_pick": (regime or {}).get("label")
                                      or (regime or {}).get("trend_regime"),
                    "reasons": {
                        "why_selected": exp.get("why_selected", []),
                        "why_now": exp.get("why_now", []),
                        "risks": exp.get("possible_risks", []),
                    },
                    "status": "open",
                    "outcome": {},
                }
                added += 1
            if added:
                self._save()
        return added

    # -- outcome tracking --------------------------------------------------------

    def update_outcomes(self, get_ohlcv, lookback_days: int = 400) -> int:
        """Re-evaluate every non-closed pick against fresh price data.

        `get_ohlcv(symbol, lookback_days) -> DataFrame`. Returns number of
        picks whose status changed.
        """
        changed = 0
        with self._lock:
            for pick in self._data["picks"].values():
                if pick["status"] in CLOSED_STATUSES:
                    continue
                try:
                    df = get_ohlcv(pick["symbol"], lookback_days)
                except Exception:
                    continue
                new = _evaluate_outcome(pick, df)
                if new["status"] != pick["status"] or \
                   new["outcome"] != pick["outcome"]:
                    pick.update(new)
                    changed += 1
            if changed:
                self._save()
        return changed

    # -- reads ------------------------------------------------------------------

    def all(self) -> list[dict]:
        return sorted(self._data["picks"].values(),
                      key=lambda p: (p["picked_on"], p["symbol"]),
                      reverse=True)

    def closed_returns(self) -> list[float]:
        """Realized returns (%) of closed picks, most recent first — feeds
        the risk engine's drawdown circuit-breaker."""
        closed = [p for p in self._data["picks"].values()
                  if p["status"] in CLOSED_STATUSES
                  and p["outcome"].get("return_pct") is not None]
        closed.sort(key=lambda p: (p["outcome"].get("date", ""), p["symbol"]),
                    reverse=True)
        return [float(p["outcome"]["return_pct"]) for p in closed]

    def summary(self) -> dict:
        picks = list(self._data["picks"].values())
        closed = [p for p in picks if p["status"] in CLOSED_STATUSES]
        t1 = [p for p in picks if p["status"] in
              ("target1_hit", "target2_hit", "stopped_after_t1")]
        t2 = [p for p in picks if p["status"] == "target2_hit"]
        rets = [p["outcome"].get("return_pct") for p in closed
                if p["outcome"].get("return_pct") is not None]
        return {
            "total": len(picks),
            "open": sum(1 for p in picks if p["status"] in OPEN_STATUSES),
            "closed": len(closed),
            "t1_hit_rate_pct": round(len(t1) / len(picks) * 100, 1) if picks else 0,
            "t2_hit_rate_pct": round(len(t2) / len(picks) * 100, 1) if picks else 0,
            "stopped": sum(1 for p in picks
                           if p["status"] in ("stopped", "stopped_after_t1")),
            "expired": sum(1 for p in picks if p["status"] == "expired"),
            "needs_update": sum(1 for p in picks if p["status"] == "needs_update"),
            "avg_closed_return_pct": round(sum(rets) / len(rets), 2) if rets else 0,
            "process_score_pct": self._process_score(picks),
        }

    @staticmethod
    def _process_score(picks: list[dict]) -> float:
        """Process adherence: % of concluded situations resolved within
        plan (target/stop inside the window) vs left to drift (expired,
        needs-update). Measures discipline, not luck."""
        resolved = sum(1 for p in picks if p["status"] in
                       ("target2_hit", "stopped", "stopped_after_t1"))
        drifting = sum(1 for p in picks if p["status"] in
                       ("expired", "needs_update"))
        total = resolved + drifting
        return round(resolved / total * 100, 1) if total else 100.0


def _evaluate_outcome(pick: dict, df: pd.DataFrame) -> dict:
    """Deterministic outcome for one pick from bars after picked_on.
    Level crossings come from the shared walker (core/outcomes.py)."""
    from .core.outcomes import walk_levels
    entry = float(pick["entry_price"])
    stop = float(pick["stop_loss"]) if pick["stop_loss"] else None
    t1 = float(pick["target_1"]) if pick["target_1"] else None
    t2 = float(pick["target_2"]) if pick["target_2"] else None
    since = df.loc[df.index > pd.Timestamp(pick["picked_on"])]
    today = df.index[-1]

    walk = walk_levels(since, stop, t1, t2)
    hit_t1 = walk["hit_t1"]
    status, outcome = "open", {}
    if walk["t1_date"]:
        outcome["t1_date"] = walk["t1_date"]
    if walk["status"] in ("stop", "stop_after_t1"):
        status = "stopped_after_t1" if walk["status"] == "stop_after_t1" \
            else "stopped"
        outcome.update({"date": walk["exit_date"], "exit_price": stop,
                        "return_pct": round((stop / entry - 1) * 100, 2),
                        "note": "stop loss triggered"
                                + (" after Target 1 was reached"
                                   if hit_t1 else "")})
    elif walk["status"] == "t2":
        status = "target2_hit"
        outcome.update({"date": walk["exit_date"], "exit_price": t2,
                        "return_pct": round((t2 / entry - 1) * 100, 2),
                        "note": "Target 2 achieved"})

    if status == "open":
        current = float(df["close"].iloc[-1])
        unrealized = round((current / entry - 1) * 100, 2)
        outcome.update({"current_price": round(current, 2),
                        "return_pct": unrealized})
        win_start, win_end = pick.get("exit_window", [None, None])
        if hit_t1:
            status = "target1_hit"
            outcome["note"] = "Target 1 achieved — trail stop, aim for Target 2"
        if win_end and str(today.date()) > str(win_end):
            status = "expired"
            outcome["note"] = (f"exit window ended {win_end} without Target 2 — "
                               "review: exit, or explicitly extend timeline "
                               "and revise target")
        elif win_start and str(today.date()) > str(win_start) and not hit_t1:
            progress = 0.0
            if t1 and t1 > entry:
                progress = (current - entry) / (t1 - entry) * 100
            if progress < 50:
                status = "needs_update"
                outcome["note"] = (f"past minimum holding window with only "
                                   f"{progress:.0f}% progress to Target 1 — "
                                   "tighten stop, revise target, or exit")
    return {"status": status, "outcome": outcome}
