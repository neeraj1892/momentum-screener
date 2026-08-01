"""Recommendation Fusion Engine.

Merges duplicate recommendations, combines evidence, boosts confidence on
agreement, penalizes on conflict, and uses evidence-based arbitration.
"""

from __future__ import annotations
import copy
import logging

log = logging.getLogger(__name__)


class RecommendationFusionEngine:
    """Fuses and arbitrates strategy recommendations."""

    def __init__(self, cfg):
        self.cfg = cfg

    def fuse(self, all_candidates: list[dict]) -> list[dict]:
        """Merge duplicates, resolve conflicts, and output fused recommendations."""
        fused_map = {}

        for candidate in all_candidates:
            sym = candidate["symbol"]
            strategy = candidate["strategy"]
            score = candidate["score"]["total"]

            # Extract buy/sell logic from trade plan or score.
            # Usually, candidates in this list are long candidates, but some might be shorts/sells.
            direction = candidate.get("trade_plan", {}).get("direction", "long")

            if sym not in fused_map:
                fused_map[sym] = {
                    "symbol": sym,
                    "strategies": [strategy],
                    "total_score": score,
                    "evidence_weight": candidate.get("_strategy_weight", 1.0),
                    "directions": {direction: candidate.get("_strategy_weight", 1.0)},
                    "base_candidate": candidate,  # Keep the strongest one as base
                }
            else:
                existing = fused_map[sym]
                existing["strategies"].append(strategy)
                existing["total_score"] += score
                existing["evidence_weight"] += candidate.get("_strategy_weight", 1.0)

                if direction not in existing["directions"]:
                    existing["directions"][direction] = 0.0
                existing["directions"][direction] += candidate.get(
                    "_strategy_weight", 1.0
                )

                # Update base if this one has a higher score
                if score > existing["base_candidate"]["score"]["total"]:
                    existing["base_candidate"] = candidate

        return self._arbitrate_and_finalize(fused_map)

    def _arbitrate_and_finalize(self, fused_map: dict) -> list[dict]:
        """Resolve conflicts and boost confidence for agreement."""
        final_list = []
        for sym, data in fused_map.items():
            base = copy.deepcopy(data["base_candidate"])
            directions = data["directions"]

            long_weight = directions.get("long", 0.0)
            short_weight = directions.get("short", 0.0)

            # Conflict arbitration
            if long_weight > 0 and short_weight > 0:
                log.warning(
                    f"Conflict detected for {sym}: long={long_weight}, short={short_weight}"
                )
                # Penalize score based on contradiction
                penalty = min(long_weight, short_weight) / max(
                    long_weight, short_weight
                )
                base["score"]["total"] *= 1.0 - penalty
                base["explanation"]["possible_risks"].append(
                    f"Contradictory signals: strategies disagreed (long weight: {long_weight:.1f}, short weight: {short_weight:.1f})"
                )
                if long_weight > short_weight:
                    final_direction = "long"
                else:
                    final_direction = "short"

            else:
                final_direction = "long" if long_weight > 0 else "short"
                # Multi-strategy agreement is informational only — recorded
                # via fused_strategies/why_selected below, but does not
                # inflate score["total"] (an uncalibrated boost here would
                # make score and grade disagree).
                num_strategies = len(data["strategies"])
                if num_strategies > 1:
                    base["explanation"]["why_selected"].append(
                        f"High conviction: Recommended by {num_strategies} strategies ({', '.join(data['strategies'])})"
                    )

            base["fused_strategies"] = data["strategies"]
            base["fused_direction"] = final_direction
            base["fused_confidence"] = data["evidence_weight"]

            # Only keep if the fused score is still viable
            if base["score"]["total"] > 0:
                final_list.append(base)

        return final_list
