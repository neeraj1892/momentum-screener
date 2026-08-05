"""Cross-timeframe agreement check — the spec's 'Multi-Timeframe Confluence'
and 'Structural Consistency' sections. Compares the current leg direction and
Weinstein stage across monthly/weekly/daily; on disagreement, names the
dominant (longer) timeframe and scales the confluence score down.
"""

from __future__ import annotations

_TIMEFRAME_ORDER = [
    "monthly",
    "weekly",
    "daily",
]  # longest first = dominant on disagreement


def check_consistency(views: dict[str, dict], cfg=None) -> dict:
    """views: {timeframe: {"direction": "up"|"down"|None, "stage": int|None}}.
    Returns {consistent, dominant_timeframe, notes, confluence_score,
    score_factors}. `cfg` supplies narrative.confluence_max (the cap that keeps
    a perfect 100 off screen); when omitted the cap defaults to 95."""
    cap = float(cfg.narrative.confluence_max) if cfg is not None else 95.0
    present = [tf for tf in _TIMEFRAME_ORDER if tf in views]
    if not present:
        return {
            "consistent": False,
            "dominant_timeframe": "daily",
            "notes": ["no timeframe views available"],
            "confluence_score": 5.0,  # honesty floor — never a false-certain 0
            "score_factors": ["no timeframe views available (−)"],
        }

    directions = {tf: views[tf].get("direction") for tf in present}
    stages = {tf: views[tf].get("stage") for tf in present}

    known_dirs = [d for d in directions.values() if d is not None]
    dir_consistent = len(set(known_dirs)) <= 1 if known_dirs else True
    known_stages = [s for s in stages.values() if s is not None]
    stage_consistent = len(set(known_stages)) <= 1 if known_stages else True
    consistent = dir_consistent and stage_consistent

    notes: list[str] = []
    score_factors: list[str] = []
    if consistent:
        dominant = "weekly" if "weekly" in present else present[0]
        confluence_score = min(
            cap if len(present) == len(_TIMEFRAME_ORDER) else 80.0, cap
        )
        if len(present) == len(_TIMEFRAME_ORDER):
            score_factors.append("all 3 timeframes present and aligned (+)")
        else:
            score_factors.append(
                f"{len(present)} of 3 timeframes present and aligned (+)"
            )
    else:
        dominant = present[0]  # longest available timeframe
        if not dir_consistent:
            notes.append(
                f"direction disagrees across timeframes ({directions}); "
                f"deferring to {dominant} (longer timeframe)"
            )
            score_factors.append("timeframe directions disagree (−)")
        if not stage_consistent:
            notes.append(
                f"stage disagrees across timeframes ({stages}); "
                f"deferring to {dominant} (longer timeframe)"
            )
            score_factors.append("timeframe stages disagree (−)")
        agree_count = sum(1 for d in known_dirs if d == directions[dominant])
        agree_count += sum(1 for s in known_stages if s == stages[dominant])
        total = len(known_dirs) + len(known_stages)
        confluence_score = min((agree_count / total * 100) if total else 50.0, cap)

    return {
        "consistent": consistent,
        "dominant_timeframe": dominant,
        "notes": notes,
        "confluence_score": round(confluence_score, 1),
        "score_factors": score_factors,
    }
