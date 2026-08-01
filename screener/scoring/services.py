"""Domain services for scan assembly, explainability diffs, and ranking."""

from __future__ import annotations


class RankingService:
    @staticmethod
    def rank_candidates(
        candidates: list[dict], favored_mode: str | None = None
    ) -> list[dict]:
        """Deterministic global ranking. If favored_mode is given, its
        candidates rank first among equals (regime-favored tie-break) —
        mode is a ranking hint, not a filter."""
        if favored_mode is None:
            return sorted(
                candidates,
                key=lambda c: (-c["score"]["total"], -c["confidence"], c["symbol"]),
            )
        return sorted(
            candidates,
            key=lambda c: (
                c.get("mode") != favored_mode,
                -c["score"]["total"],
                -c["confidence"],
                c["symbol"],
            ),
        )


class ExplainabilityService:
    @staticmethod
    def inject_caution_warnings(candidates: list[dict], haircut: float) -> None:
        """Apply caution regime confidence haircut and explanation warning."""
        for c in candidates:
            c["confidence"] = round(c["confidence"] * haircut, 1)
            # Find the risks list
            risks = c.get("explanation", {}).get("possible_risks", [])
            risks.insert(
                0,
                f"CAUTION regime: mixed market signals — confidence "
                f"reduced by {int((1 - haircut) * 100)}%",
            )

    @staticmethod
    def _stronger_components(a: dict, b: dict) -> list[str]:
        out = [
            key.replace("_", " ")
            for key, val in a["score"]["components"].items()
            if val > b["score"]["components"].get(key, 0)
        ]
        return out or ["overall balance"]

    @classmethod
    def inject_runner_up_comparisons(cls, candidates: list[dict], top_n: int) -> None:
        """Dynamically compare top picks against runners up."""
        for cand in candidates[:top_n]:
            runner_up = (candidates[top_n : top_n + 1] or [None])[0]
            if runner_up:
                cand["explanation"]["why_outranked_others"] = (
                    f"composite {cand['score']['total']:.1f} vs "
                    f"{runner_up['score']['total']:.1f} for next-best "
                    f"{runner_up['symbol']} — stronger "
                    + ", ".join(cls._stronger_components(cand, runner_up))
                )
