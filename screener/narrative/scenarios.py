"""Scenario engine — always emits >=2 scenarios, probabilities summing to
~100%. Derived deterministically from evidence_score/confluence_score/stage
(no ML model, no randomness — this repo avoids nondeterminism in scoring
paths, e.g. calibration.py's evidence-based EV).
"""

from __future__ import annotations

from dataclasses import asdict, dataclass

from .context import NarrativeContext


@dataclass
class Scenario:
    name: str
    probability: float  # 0-100
    supporting_evidence: list[str]
    invalidation: str
    expected_path: str


def build_scenarios(
    ctx: NarrativeContext, evidence: dict, confluence: dict
) -> list[dict]:
    evidence_score = evidence["evidence_score"]
    direction = (
        ctx.leg.direction
        if ctx.leg is not None
        else ("up" if ctx.stage == 2 else "down")
    )

    primary_prob = max(15.0, min(85.0, 50 + (evidence_score - 50) * 0.6))
    primary_name = "Continuation" if direction == "up" else "Continued decline"
    primary = Scenario(
        name=primary_name,
        probability=round(primary_prob, 1),
        supporting_evidence=list(
            evidence["bullish" if direction == "up" else "bearish"]
        ),
        invalidation=(
            "A close back below the 150-day MA on rising volume"
            if direction == "up"
            else "A close back above the 150-day MA on rising volume"
        ),
        expected_path=(
            f"{direction.capitalize()} leg extends, tracking the "
            f"{confluence.get('dominant_timeframe', 'daily')}-timeframe trend."
        ),
    )

    alt_direction = "down" if direction == "up" else "up"
    alt_prob = 100.0 - primary_prob
    scenarios = [primary]

    if 40 <= evidence_score <= 60:
        # mixed enough evidence to warrant a third, range-bound scenario
        range_prob = round(alt_prob * 0.35, 1)
        alt_prob = round(alt_prob - range_prob, 1)
        scenarios.append(
            Scenario(
                name="Range-bound / no clear resolution",
                probability=range_prob,
                supporting_evidence=["evidence is mixed across bullish/bearish checks"],
                invalidation="A decisive break of the recent trading range in either direction",
                expected_path="Price chops between the recent swing high/low without a confirmed leg.",
            )
        )

    alt_name = "Reversal risk" if direction == "up" else "Reversal / recovery"
    scenarios.append(
        Scenario(
            name=alt_name,
            probability=round(alt_prob, 1),
            supporting_evidence=list(
                evidence["bearish" if direction == "up" else "bullish"]
            ),
            invalidation=primary.invalidation,
            expected_path=(
                f"{alt_direction.capitalize()} reversal takes hold, invalidating the primary read."
            ),
        )
    )

    return [asdict(s) for s in scenarios]
