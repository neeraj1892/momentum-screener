"""Shared risk engine.

Applies portfolio-level discipline to whatever the strategies propose:

- fixed-fractional position sizing (risk X% of capital per position,
  value cap per position),
- pairwise return-correlation flags between selected names,
- sector exposure caps and a total position cap,
- reward/risk annotation.

Deterministic: same candidates + histories + config -> same portfolio.
"""
from __future__ import annotations

import pandas as pd

from ..config import Config


def size_position(entry: float, stop: float, capital: float,
                  risk_pct: float, max_position_pct: float) -> dict:
    per_share_risk = entry - stop
    if per_share_risk <= 0 or entry <= 0:
        return {"qty": 0, "position_value": 0.0, "capital_at_risk": 0.0,
                "capital_at_risk_pct": 0.0}
    qty = int(capital * risk_pct / 100 / per_share_risk)
    max_value = capital * max_position_pct / 100
    if qty * entry > max_value:
        qty = int(max_value / entry)
    return {
        "qty": qty,
        "position_value": round(qty * entry, 2),
        "capital_at_risk": round(qty * per_share_risk, 2),
        "capital_at_risk_pct": round(qty * per_share_risk / capital * 100, 2)
                               if capital else 0.0,
    }


def return_correlation(a: pd.Series, b: pd.Series, window: int) -> float:
    ra = a.pct_change().dropna().tail(window)
    rb = b.pct_change().dropna().tail(window)
    joined = pd.concat([ra, rb], axis=1, join="inner").dropna()
    if len(joined) < 20:
        return float("nan")
    return float(joined.corr().iloc[0, 1])


def circuit_breaker_status(cfg_risk, closed_returns: list[float],
                          book: str = "trading") -> dict:
    """Drawdown circuit-breaker: after a losing streak, play smaller.

    `closed_returns` = most-recent-first realized returns (%) of closed
    picks. Deterministic function of inputs.

    The core (long-term conviction) book is exempt (plan 11 step 25): a
    losing streak in the trading book must never block or shrink a core
    position — the two books run independent rulebooks by design.
    """
    out = {"active": False, "multiplier": 1.0, "reason": ""}
    if book == "core":
        return out
    cb = cfg_risk.get("circuit_breaker")
    if cb is None or not bool(cb.enabled) or not closed_returns:
        return out
    recent = closed_returns[: int(cb.lookback_closed_picks)]
    cum = sum(recent)
    streak = 0
    for r in recent:
        if r <= 0:
            streak += 1
        else:
            break
    if cum <= -float(cb.drawdown_pct):
        out.update(active=True, multiplier=float(cb.risk_multiplier),
                   reason=f"last {len(recent)} closed picks sum to "
                          f"{cum:+.1f}% (breaker at -{float(cb.drawdown_pct):.0f}%)")
    elif streak >= int(cb.consecutive_losses):
        out.update(active=True, multiplier=float(cb.risk_multiplier),
                   reason=f"{streak} consecutive losing picks "
                          f"(breaker at {int(cb.consecutive_losses)})")
    return out


def _capital_for_book(cfg_risk, book: str) -> float:
    """Decision 6 (plan 11 step 25): explicit `core_capital`/`trading_capital`
    keys split the shared pool. If neither is set, ALL of `capital` counts
    as the trading book — pre-Phase-3 behaviour, unchanged. `daytrade.capital`
    is a separate intraday pool and is never read here."""
    if book == "core":
        return float(cfg_risk.get("core_capital") or 0.0)
    trading = cfg_risk.get("trading_capital")
    return float(trading) if trading is not None else float(cfg_risk.capital)


class RiskEngine:
    def __init__(self, cfg: Config):
        self.cfg = cfg.risk_engine
        self.full_cfg = cfg

    def build_portfolio(self, candidates: list[dict],
                        histories: dict[str, pd.DataFrame],
                        closed_returns: list[float] | None = None,
                        book: str = "trading") -> dict:
        """Select and size a portfolio from ranked candidates.

        Enforces sector caps and total position cap; sizes each accepted
        position; flags high correlation between accepted names.

        `book` selects the capital pool (plan 11 step 25) and, for "core",
        exempts the portfolio from the trading-book circuit breaker.
        """
        max_total = int(self.cfg.max_total_positions)
        max_sector = int(self.cfg.max_per_sector)
        capital = _capital_for_book(self.cfg, book)
        breaker = circuit_breaker_status(self.cfg, closed_returns or [], book=book)
        risk_pct = float(self.cfg.risk_per_position_pct) * breaker["multiplier"]

        accepted: list[dict] = []
        excluded: list[dict] = []
        sector_count: dict[str, int] = {}

        for cand in candidates:                   # already ranked
            if len(accepted) >= max_total:
                excluded.append({"symbol": cand["symbol"],
                                 "reason": "total position cap reached"})
                continue
            sector = cand.get("industry") or "Unknown"
            if sector_count.get(sector, 0) >= max_sector:
                excluded.append({"symbol": cand["symbol"],
                                 "reason": f"sector cap ({max_sector}) for "
                                           f"{sector} reached"})
                continue
            if any(a["symbol"] == cand["symbol"] for a in accepted):
                excluded.append({"symbol": cand["symbol"],
                                 "reason": "duplicate symbol from another "
                                           "strategy (kept higher-ranked)"})
                continue
            plan = cand["trade_plan"]
            sizing = size_position(plan["current_price"] if "current_price" in plan
                                   else plan["entry"],
                                   plan["stop_loss"], capital,
                                   risk_pct,
                                   float(self.cfg.max_position_pct))
            pos = dict(cand)
            pos["sizing"] = sizing
            accepted.append(pos)
            sector_count[sector] = sector_count.get(sector, 0) + 1

        # correlation flags among accepted positions
        flags = []
        window = int(self.cfg.correlation_window)
        threshold = float(self.cfg.correlation_threshold)
        for i in range(len(accepted)):
            for j in range(i + 1, len(accepted)):
                s1, s2 = accepted[i]["symbol"], accepted[j]["symbol"]
                if s1 in histories and s2 in histories:
                    corr = return_correlation(histories[s1]["close"],
                                              histories[s2]["close"], window)
                    if corr == corr and corr >= threshold:
                        flags.append({"pair": [s1, s2], "correlation": round(corr, 3),
                                      "note": "highly correlated — combined "
                                              "exposure behaves like one position"})

        total_value = sum(p["sizing"]["position_value"] for p in accepted)
        total_risk = sum(p["sizing"]["capital_at_risk"] for p in accepted)
        return {
            "positions": accepted,
            "excluded": excluded,
            "correlation_flags": flags,
            "circuit_breaker": breaker,
            "totals": {
                "capital": capital,
                "deployed_value": round(total_value, 2),
                "deployed_pct": round(total_value / capital * 100, 1) if capital else 0,
                "capital_at_risk": round(total_risk, 2),
                "capital_at_risk_pct": round(total_risk / capital * 100, 2)
                                       if capital else 0,
            },
        }
