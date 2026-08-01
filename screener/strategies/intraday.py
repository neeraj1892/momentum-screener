"""Intraday/short-horizon strategy — wraps the day-trade bracket engine.

With only EOD data this produces next-morning bracket orders (the honest
version of "intraday" from free data). If a provider with the
`intraday_prices` capability is enabled, the same strategy is where true
intraday entries would plug in — declared via optional_features so nothing
else changes.
"""
from __future__ import annotations

from ..daytrade.engine import detect_setups, size_position
from .base import Strategy, register


@register
class IntradayStrategy(Strategy):
    name = "intraday"
    label = "Next-day brackets (EOD signals)"
    horizon = "1-3 sessions, 2-5% target"
    required_features = frozenset({"price_history", "snapshot", "liquidity"})
    optional_features = frozenset({"intraday", "order_book", "live_quotes"})
    trend_regimes = frozenset({"Strong Bull", "Bull", "Sideways"})
    avoid_vol_regimes = frozenset({"High Volatility"})

    def evaluate(self, features: dict, ctx) -> dict | None:
        df = features["price_history"]
        setups = detect_setups(df, ctx.benchmark, self.cfg)
        if not setups:
            return None
        best = max(setups, key=lambda s: (s["quality"], s["reward_risk"]))
        sized = size_position(best, self.cfg)

        components = {"setup_quality": min(best["quality"], 100.0),
                      "reward_risk": min(best["reward_risk"] / 3, 1.0) * 100}
        weights = {"setup_quality": 0.7, "reward_risk": 0.3}
        total = sum(components[k] * weights[k] for k in components)

        snap = features["snapshot"]
        plan = {
            "as_of": best["as_of"],
            "entry_date": best["trade_date"],
            "current_price": round(snap["close"], 2),
            "entry": best["entry"],
            "entry_type": best["entry_type"],
            "buy_zone": (best["entry"], round(best["entry"] * 1.003, 2)),
            "stop_loss": best["stop_loss"],
            "risk_pct": best["risk_pct"],
            "target_1": best["target"],
            "target_2": best["target"],
            "expected_upside_pct": best["target_pct"],
            "reward_risk": best["reward_risk"],
            "holding_period_days": f"1-{best['max_hold_days']}",
            "bracket": {k: sized[k] for k in
                        ("qty", "position_value", "capital_at_risk",
                         "potential_profit")},
            "setup": best["setup"],
        }
        why = [f"{best['setup_name']}: {best['note']}"]
        risks = [best["invalidation"],
                 "EOD data: this is a next-morning bracket order, not a live "
                 "intraday signal"]
        return self.make_candidate(features, total, components, weights,
                                   plan, why, risks)
