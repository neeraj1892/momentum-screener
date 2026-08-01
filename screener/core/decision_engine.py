"""Final Decision Engine.

Takes fused strategy recommendations and applies final portfolio-level
and risk-based rules to produce a single optimized list of recommendations.
"""
from __future__ import annotations
import logging

log = logging.getLogger(__name__)

class DecisionEngine:
    def __init__(self, cfg):
        self.cfg = cfg
        
    def generate_final_recommendations(self, fused_candidates: list[dict], regime: dict, portfolio_risk: dict) -> list[dict]:
        """Apply final filters and output the ultimate recommendation list (up to 2 momentum, 2 value)."""
        final_list = []
        
        # Sort candidates by fused score
        sorted_candidates = sorted(fused_candidates, key=lambda x: x["score"]["total"], reverse=True)
        
        # Apply portfolio level constraints
        # For example, limiting maximum allocation to a single sector
        sector_counts = {}
        max_per_sector = self.cfg.risk_engine.max_per_sector if self.cfg.get("risk_engine") else 2
        
        momentum_picks = []
        value_picks = []
        
        for candidate in sorted_candidates:
            mode = candidate.get("mode", "momentum")
            if mode == "momentum" and len(momentum_picks) >= 2:
                continue
            if mode == "value" and len(value_picks) >= 2:
                continue
                
            industry = candidate.get("industry", "Unknown")
            
            if sector_counts.get(industry, 0) >= max_per_sector:
                log.info(f"Skipping {candidate['symbol']} due to sector concentration limits ({industry}).")
                continue
                
            # If the regime transition probability is very high, perhaps we want to avoid long term holds
            if regime.get("transition_probability", 0.0) > 0.7:
                horizon = candidate.get("horizon", "")
                if horizon in ["long term", "buy", "accumulate"]:
                    if "possible_risks" not in candidate.get("explanation", {}):
                        if "explanation" not in candidate:
                            candidate["explanation"] = {"possible_risks": []}
                        elif "possible_risks" not in candidate["explanation"]:
                            candidate["explanation"]["possible_risks"] = []
                    candidate["explanation"]["possible_risks"].append(
                        "High regime transition probability. Long term holds may be risky."
                    )
            
            sector_counts[industry] = sector_counts.get(industry, 0) + 1
            
            # Clean up metadata and prepare for presentation to the user
            candidate["decision_engine_approved"] = True
            
            if mode == "momentum":
                momentum_picks.append(candidate)
            else:
                value_picks.append(candidate)
            
            if len(momentum_picks) >= 2 and len(value_picks) >= 2:
                break
                
        final_list = momentum_picks + value_picks
        return final_list
