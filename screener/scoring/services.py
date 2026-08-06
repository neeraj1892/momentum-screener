"""Domain services for scan assembly, explainability diffs, and ranking."""

from __future__ import annotations


class RankingService:
    @staticmethod
    def rank_candidates(
        candidates: list[dict],
        favored_mode: str | None = None,
        tie_epsilon: float = 0.0,
        incumbents: frozenset | None = None,
    ) -> list[dict]:
        """Deterministic global ranking. If favored_mode is given, its
        candidates rank first among equals (regime-favored tie-break) —
        mode is a ranking hint, not a filter.

        `tie_epsilon` > 0 treats candidates whose composite scores are within
        epsilon as genuinely tied, because the model cannot resolve them:
        measured on a 40-symbol run, 23 of 39 adjacent rank pairs were closer
        together than the drift caused by the RS cohort alone, and 2 were exact
        ties decided by nothing but alphabetical symbol order. Tied candidates
        are annotated with `tied_with` so a caller need not present a
        false strict order.

        `incumbents` (symbols in the previous scan's picks) win those ties, so
        a pick is not swapped out for a challenger the model cannot actually
        tell apart. This makes the result depend on the previous scan, so it is
        OPT-IN: backtest and calibration paths must not pass it, or their
        results become self-referential.
        """
        if favored_mode is None:
            ordered = sorted(
                candidates,
                key=lambda c: (-c["score"]["total"], -c["confidence"], c["symbol"]),
            )
        else:
            ordered = sorted(
                candidates,
                key=lambda c: (
                    c.get("mode") != favored_mode,
                    -c["score"]["total"],
                    -c["confidence"],
                    c["symbol"],
                ),
            )
        if tie_epsilon <= 0:
            return ordered
        return RankingService._apply_tie_bands(ordered, tie_epsilon, incumbents)

    @staticmethod
    def _apply_tie_bands(
        ordered: list[dict], tie_epsilon: float, incumbents: frozenset | None
    ) -> list[dict]:
        """Group the already-ordered list into within-epsilon bands, promote
        incumbents inside each band, and annotate the band members."""
        incumbents = incumbents or frozenset()
        bands: list[list[dict]] = []
        for cand in ordered:
            if bands and (
                bands[-1][0]["score"]["total"] - cand["score"]["total"] <= tie_epsilon
            ):
                bands[-1].append(cand)
            else:
                bands.append([cand])

        out: list[dict] = []
        for band in bands:
            if len(band) > 1:
                # stable: preserves the score order within the band, only
                # lifting incumbents above challengers they're tied with
                band = sorted(band, key=lambda c: c["symbol"] not in incumbents)
                symbols = [c["symbol"] for c in band]
                for cand in band:
                    cand["tied_with"] = [s for s in symbols if s != cand["symbol"]]
            else:
                band[0].pop("tied_with", None)
            out.extend(band)
        return out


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
