"""Narrative composition — template composition, same philosophy as
stage.py's STAGE_PLAYBOOK: canned, deterministic sentence templates filled
from structured fields. No network/LLM call — must stay unit-testable and
reproducible.

Institutional-behavior language is deliberately grounded only in
volume/OBV/relative-strength fields confirmed populated in this codebase
(see plans/06 Phase 0) — not FII/DII flows or institutional-ownership data,
which are declared in FEATURE_REQUIREMENTS but not confirmed populated.
"""

from __future__ import annotations


def _institutional_read(snapshot: dict) -> str:
    rel_volume = snapshot.get("rel_volume") or 1.0
    obv_rising = bool(snapshot.get("obv_rising"))
    if rel_volume > 1.2 and obv_rising:
        return "Volume expansion alongside rising On-Balance Volume suggests accumulation — buyers stepping in with size."
    if rel_volume < 0.8 and not obv_rising:
        return "Below-average volume with falling On-Balance Volume suggests distribution or simple disinterest — sellers or a lack of buyers."
    return "Volume and On-Balance Volume are unremarkable — no strong signal of institutional accumulation or distribution."


def _control_read(evidence: dict) -> str:
    if len(evidence["bullish"]) > len(evidence["bearish"]):
        return "Buyers currently have control."
    if len(evidence["bearish"]) > len(evidence["bullish"]):
        return "Sellers currently have control."
    return "Control is contested — evidence is split between buyers and sellers."


def compose_narrative(
    symbol: str,
    stage_label: str,
    sub_stage: str | None,
    maturity_label: str | None,
    trend: dict,
    wave: dict,
    history: dict,
    evidence: dict,
    correction: dict | None,
    scenarios: list[dict],
    rating: dict,
    action: dict,
    snapshot: dict,
) -> str:
    """Decision-first: three-horizon trend line up top (so a strong long-term
    structure and a falling short-term sit in ONE coherent sentence, never as
    two unreconciled headline claims), action line last, always carrying the
    'heuristic · not backtested' qualifier."""
    maturity_bit = f" ({sub_stage} — {maturity_label})" if sub_stage else ""
    top_scenario = max(scenarios, key=lambda s: s["probability"])

    trend_line = (
        f"Long-term {trend['long_term']}, intermediate {trend['intermediate']}, "
        f"short-term {trend['short_term']}."
    )
    if trend.get("conflict_note"):
        trend_line += f" {trend['conflict_note']}."

    primary = wave.get("primary", {})
    wave_line = (
        f"{primary.get('label', '')} ({primary.get('confidence_pct', 0)}% confidence)."
    )
    alts = wave.get("alternates") or []
    if alts:
        wave_line += f" {alts[0]['label']} ({alts[0]['confidence_pct']}%)."

    parts = [
        trend_line,
        f"{symbol} is in {stage_label}{maturity_bit}.",
        wave_line,
    ]
    if correction:
        parts.append(
            f"The pullback reads as {correction['classification']} — {correction['why']}."
        )
    parts += [
        _institutional_read(snapshot),
        _control_read(evidence),
        history["trend_quality_note"],
        "Supporting evidence: " + ("; ".join(evidence["bullish"]) or "none") + ".",
        "Contradicting evidence: " + ("; ".join(evidence["bearish"]) or "none") + ".",
        f"Most likely next: {top_scenario['name']} ({top_scenario['probability']:.0f}% probability) — "
        f"{top_scenario['expected_path']}",
        f"This thesis would be invalidated by: {rating['invalidation']}.",
    ]
    conditions = "; ".join(action.get("conditions_to_change", [])) or "n/a"
    parts.append(
        f"Action: {action['action']} (heuristic · not backtested) — "
        f"{action['primary_driver']} This changes if: {conditions}."
    )
    return " ".join(parts)


def build_why_this_stock(evidence: dict) -> list:
    """Top-3 weight-sorted evidence contributions, already in plain
    language (evidence.py::weighted_evidence) — assembly, not new logic."""
    return list(evidence.get("weighted_evidence", []))[:3]


_RISK_PHRASES = {
    "market": "the market backdrop itself ({v:.0f}/100 risk)",
    "volatility": "day-to-day volatility ({v:.0f}/100 risk)",
    "liquidity": "thin traded volume ({v:.0f}/100 risk)",
    "gap": "how far price has stretched above its 150-day average ({v:.0f}/100 risk)",
    "event": "an earnings date inside the risk window ({v:.0f}/100 risk)",
    "structural": "the stage/distribution structure ({v:.0f}/100 risk)",
}


def _biggest_risk(risk: dict) -> str:
    """The dominant risk component as a readable phrase carrying its value —
    the bare component name ('gap') read as jargon and, being one of six
    tokens, was identical across most picks."""
    name = (risk or {}).get("dominant_risk")
    if not name:
        return "not enough risk inputs to name one"
    value = ((risk or {}).get("components") or {}).get(name)
    template = _RISK_PHRASES.get(name, name + " ({v:.0f}/100 risk)")
    return template.format(v=value) if value is not None else name


def build_thesis_summary(
    rating: dict,
    action: dict,
    opportunity: dict,
    risk: dict,
    health: dict,
    wave: dict,
    entry: str,
    narrative_score: float,
    stage: int | None,
) -> dict:
    """Technical Thesis Summary Card (item 10) — eleven keys, each a
    reference to a field already computed elsewhere in analyze_narrative.
    Assembly only; never recomputes anything."""
    return {
        "overall_rating": rating["rating"],
        "recommended_action": action["action"],
        "opportunity_rating": opportunity.get("opportunity_rating"),
        "stage": stage,
        "health": (health or {}).get("stage_health"),
        "wave_context": (wave.get("primary") or {}).get("label"),
        "primary_thesis": rating.get("why"),
        "biggest_risk": _biggest_risk(risk),
        "ideal_entry": entry,
        "invalidation_level": rating.get("invalidation"),
        "overall_confidence": narrative_score,
    }
